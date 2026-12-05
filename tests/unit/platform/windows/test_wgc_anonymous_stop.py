#!/usr/bin/env python3
"""Compile the complete production anonymous server handshake with native waits mocked.

The clock/waits are accelerated 100x. Checks preserve healthy handoff and framed
fallback, and cancel between every nested native operation without I/O retries.
Native CancelIoEx completion and D3D driver behavior are outside this fixture.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

root = Path(sys.argv[1]).resolve()
compiler = sys.argv[2] if len(sys.argv) > 2 else 'c++'
before = Path(sys.argv[3]) if len(sys.argv) > 3 else None

def read(relative):
    original = before / Path(relative).name if before else root / relative
    return (original if original.exists() else root / relative).read_text()

source = read('src/platform/windows/ipc/pipes.cpp')
header = read('src/platform/windows/ipc/pipes.h')
interface = header[header.index('  class INamedPipe {'):header.index('  class FramedPipe:')]
message = re.search(r'  struct AnonConnectMsg \{[\s\S]*?^  };', header, re.M).group()
helpers = source[source.index('    constexpr uint32_t kMaxHandshakeFrameLen'):source.index('  std::unique_ptr<INamedPipe> AnonymousPipeFactory::create_server')]
factory = source[source.index('  std::unique_ptr<INamedPipe> AnonymousPipeFactory::create_server'):source.index('  std::unique_ptr<INamedPipe> AnonymousPipeFactory::create_client')]
classes = source[source.index('  class PrefetchedPipe:'):source.index('  std::unique_ptr<INamedPipe> AnonymousPipeFactory::handshake_server')]
classes = classes.replace('std::chrono::steady_clock', 'TestClock')
classes = classes.replace('std::this_thread::sleep_for', 'TestClock::sleep_for')
def handler_body(signature):
    start = source.index('{', source.index(signature))
    depth, end = 1, start + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start + 1:end - 1]

read_handler = handler_body('  PipeResult WinPipe::handle_pending_receive_operation(')
receive_start = source.index('  PipeResult WinPipe::receive(')
receive_body = source.index('{', receive_start) + 1
receive_reset = source[receive_body:source.index('    if (!_connected', receive_body)]
connection_handler = handler_body('  void WinPipe::handle_pending_connection(')
factory_decl = '\n'.join(re.findall(r'^    std::unique_ptr<INamedPipe> create_server\([^\n]+', header[header.index('  class AnonymousPipeFactory:'):], re.M)).replace(' override;', ';')
create = 'factory.create_server("control", [&] { return stop.load(); })' if 'stop_requested' in factory else 'factory.create_server("control")'
code = r'''
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <cwchar>
#include <functional>
#include <future>
#include <iostream>
#include <memory>
#include <span>
#include <sstream>
#include <string>
#include <thread>
#include <vector>
using namespace std::literals;
using DWORD = std::uint32_t;
constexpr DWORD WAIT_OBJECT_0=0, WAIT_TIMEOUT=258;
constexpr DWORD ERROR_BROKEN_PIPE=109, ERROR_PIPE_NOT_CONNECTED=233, ERROR_NO_DATA=232, ERROR_OPERATION_ABORTED=995;
DWORD GetLastError(){return ERROR_OPERATION_ABORTED;}
#define BOOST_LOG(level) std::ostringstream{}
#ifndef _WIN32
constexpr int _TRUNCATE=0;
template<size_t N> void wcsncpy_s(wchar_t (&out)[N], const wchar_t* in, int){std::wcsncpy(out,in,N-1);out[N-1]=0;}
#endif
struct TestClock {
 using time_point=std::chrono::steady_clock::time_point;
 using duration=std::chrono::steady_clock::duration;
 static inline std::atomic<duration::rep> elapsed_sleeps{0};
 static time_point now(){
  return time_point(duration(elapsed_sleeps.load()));
 }
 static void sleep_for(duration delay){elapsed_sleeps.fetch_add(delay.count());}
};
namespace platf::dxgi {
constexpr uint8_t ACK_MSG=2;
enum class PipeResult{Success,Timeout,Disconnected,BrokenPipe,Error};
// INTERFACE
// MESSAGE
std::wstring utf8_to_wide(const std::string& s){return std::wstring(s.begin(),s.end());}
std::string generate_guid(){return "data";}
struct State {
 int phase=-1;bool entered_once=false,framed=false,send_fail=false;std::atomic_int calls{0};
 bool immediate_connect_failure=false,expect_peek=false;
 std::vector<TestClock::time_point> attempts;
 int connect_after=1,data_connect_after=1,largest_data_wait=0,largest_ack_wait=0,control_send_budget=0,largest_control_wait=0,largest_peek_wait=0;
 int connections=0,sends=0,data_sends=0,acks=0,peeks=0,data_connections=0,disconnects=0;
 std::promise<void> entered;std::shared_future<void> resume;
 void operation(int here,int timeout){
  ++calls;
  if(here==phase&&!entered_once){entered_once=true;entered.set_value();resume.wait();}
  if(timeout>0){
   if(phase>=0)std::this_thread::sleep_for(std::chrono::microseconds(timeout*10));
   TestClock::sleep_for(std::chrono::milliseconds(timeout));
  }
 }
};
class NativePipe:public INamedPipe {
 std::shared_ptr<State> state;bool data, connected=false;
 public:
 NativePipe(std::shared_ptr<State> s,bool d):state(std::move(s)),data(d){}
 bool send(std::span<const uint8_t>,int timeout) override {
  if(!connected)return false;
  ++state->sends;if(data)++state->data_sends;else state->control_send_budget=timeout;state->operation(data?6:1,timeout);return !state->send_fail;
 }
 PipeResult receive(std::span<uint8_t> dst,size_t& bytes,int timeout) override {
  if(state->expect_peek){state->expect_peek=false;state->largest_peek_wait=std::max(state->largest_peek_wait,timeout);++state->peeks;state->operation(3,timeout);bytes=0;return PipeResult::Timeout;}
  state->largest_ack_wait=std::max(state->largest_ack_wait,timeout);
  ++state->acks;state->operation(2,timeout);
  if(state->framed){uint32_t length=4096;std::memcpy(dst.data(),&length,4);bytes=4;return PipeResult::Success;}
  state->expect_peek=true;dst[0]=ACK_MSG;bytes=1;return PipeResult::Success;
 }
 PipeResult receive_latest(std::span<uint8_t> dst,size_t& bytes,int timeout) override {return receive(dst,bytes,timeout);}
 void wait_for_client_connection(int timeout) override {
  if(data){
   const int wait=timeout>0?timeout:5000;
   state->largest_data_wait=std::max(state->largest_data_wait,wait);
   ++state->data_connections;
   state->operation(4,wait);
   connected=state->data_connections>=state->data_connect_after;
  }
  else{
   state->largest_control_wait=std::max(state->largest_control_wait,timeout);
   ++state->connections;
   if(state->immediate_connect_failure){
    if(state->attempts.size()==8){
     std::cerr<<"FAIL: immediate connection errors did not back off before retrying\n";
     std::exit(EXIT_FAILURE);
    }
    state->attempts.push_back(TestClock::now());
    return;
   }
   state->operation(0,timeout);connected=state->connections>=state->connect_after;
  }
 }
 void disconnect() override {++state->disconnects;connected=false;}
 bool is_connected() override {return connected;}
};
class NamedPipeFactory {
 public:std::shared_ptr<State> state;
 std::unique_ptr<INamedPipe> create_server(const std::string& name){return std::make_unique<NativePipe>(state,name=="data");}
};
class AnonymousPipeFactory {
 public:
 enum class HandshakeAckResult{Acked,Fallback,Failed};
 NamedPipeFactory _pipe_factory;
// FACTORY_DECL
};
namespace {
// HELPERS
// FACTORY
// CLASSES
}
using namespace platf::dxgi;
int failures=0;
void check(bool ok,const char* name){if(!ok){++failures;std::cerr<<"FAIL: "<<name<<"\n";}}
struct DrainCheck { bool &done; ~DrainCheck(){check(done,"native timeout dispatch drains pending I/O before releasing its context");} };
PipeResult drain_timed_out_read(bool completed, size_t &bytesRead){
// RECEIVE_RESET
 auto _pipe=std::make_unique<int>(0), storage=std::make_unique<int>(0);
 struct Context { int *value; int event_value=0; int *get(){return value;} int *event(){return &event_value;} } ctx{storage.get()};
 check(ctx.event()!=ctx.get(),"wait event and overlapped operation are distinct");
 std::atomic_bool _connected{true};
 constexpr int timeout_ms=50;
 int waits=0;
 auto WaitForSingleObject=[&](int *event,int timeout){++waits;check(event==ctx.event()&&timeout==50,"read timeout uses the original wait");return WAIT_TIMEOUT;};
 bool drained=false;DrainCheck guard{drained};
 int *cancelled_pipe=nullptr,*cancelled_context=nullptr;
 auto CancelIoEx=[&](int *pipe,int *context) {check(waits==1,"exactly one native wait precedes cancellation");check(pipe==_pipe.get() && context==ctx.get(),"cancellation targets the original native operation");cancelled_pipe=pipe;cancelled_context=context;};
 constexpr int wait_for_completion = 1;
 auto GetOverlappedResult=[&](int *pipe,int *context,DWORD *transferred,int wait){
  drained=wait==wait_for_completion;
  check(pipe==_pipe.get() && context==ctx.get(),"read completion drains the original native operation");
  check(cancelled_pipe==pipe && cancelled_context==context,"read completion follows cancellation of the matching operation");
  check(wait == wait_for_completion,"timeout cleanup waits for completed or cancelled I/O");
  *transferred=completed?1:0;
  return completed;
 };
// READ_HANDLER
}
bool finish_timed_out_connection(bool completed) {
 bool _connected = false;
 auto _pipe=std::make_unique<int>(0), storage=std::make_unique<int>(0);
 struct Context { int *value; int event_value=0; int *get(){return value;} int *event(){return &event_value;} } ctx{storage.get()};
 check(ctx.event()!=ctx.get(),"wait event and overlapped operation are distinct");
 constexpr int milliseconds=50;
 int waits=0;
 auto WaitForSingleObject=[&](int *event,int timeout){++waits;check(event==ctx.event()&&timeout==50,"connection timeout uses the original wait");return WAIT_TIMEOUT;};
 bool drained=false;DrainCheck guard{drained};
 int *cancelled_pipe=nullptr,*cancelled_context=nullptr;
 auto CancelIoEx=[&](int *pipe,int *context) {check(waits==1,"exactly one native wait precedes cancellation");check(pipe==_pipe.get() && context==ctx.get(),"cancellation targets the original native operation");cancelled_pipe=pipe;cancelled_context=context;};
 constexpr int wait_for_completion=1;
 auto GetOverlappedResult=[&](int *pipe,int *context,DWORD*,int wait) {
  drained=wait==wait_for_completion;
  check(pipe==_pipe.get() && context==ctx.get(),"connection completion drains the original native operation");
  check(cancelled_pipe==pipe && cancelled_context==context,"connection completion follows cancellation of the matching operation");
  check(wait == wait_for_completion,"connection cancellation drains native completion");
  return completed;
 };
// CONNECTION_HANDLER
 return _connected;
}
std::unique_ptr<INamedPipe> make_pipe(std::shared_ptr<State> state,std::atomic_bool& stop){
 AnonymousPipeFactory factory;factory._pipe_factory.state=std::move(state);
 return CREATE;
}
void cancel(int phase){
 auto state=std::make_shared<State>();state->phase=phase;std::atomic_bool stop{false};
 std::promise<void> resume;state->resume=resume.get_future().share();auto entered=state->entered.get_future();
 auto pipe=make_pipe(state,stop);
 auto worker=std::async(std::launch::async,[&]{pipe->wait_for_client_connection(5000);});
 check(entered.wait_for(1s)==std::future_status::ready,"entered actual nested handshake stage");
 stop=true;int at_stop=state->calls;resume.set_value();
 // The subprocess timeout catches hangs without a scheduler-sensitive wall-clock bound.
 // Control-offer writes still have an independent native timeout.
 worker.get();check(state->calls==at_stop,"stop prevents another nested native wait");
 if(phase==0)check(state->largest_control_wait>0&&state->largest_control_wait<=50,"control connection uses the unscaled polling budget");
 if(phase==1)check(state->control_send_budget==5000,"record the unscaled native control-offer budget");
 if(phase==3)check(state->largest_peek_wait>0&&state->largest_peek_wait<=10,"ACK peek uses its unscaled native budget");
 if(phase==2)check(state->largest_ack_wait>0&&state->largest_ack_wait<=50,"ACK wait uses the cancellation polling budget");
 if(phase==4)check(state->largest_data_wait>0&&state->largest_data_wait<=50,"data connect uses the cancellation polling budget");
 check(state->disconnects==0,"stop prevents data handoff of cancelled generation");
 int completed=state->calls;std::array<uint8_t,8> buffer{};size_t bytes=9;
 check(!pipe->send(buffer,5000),"cancelled config send is rejected");
 check(pipe->receive(buffer,bytes,250)==PipeResult::Disconnected&&bytes==0,"cancelled receive is rejected");
 check(pipe->receive_latest(buffer,bytes,250)==PipeResult::Disconnected&&bytes==0,"cancelled latest receive is rejected");
 check(completed==state->calls,"cancelled generation issues no native I/O");
}
int main(){
 for(int phase=0;phase<5;++phase)cancel(phase);
 std::atomic_bool stopped{true};auto retired=std::make_shared<State>();auto old=make_pipe(retired,stopped);
 old->wait_for_client_connection(5000);check(retired->calls==0,"early cancellation prevents handshake entirely");
 std::atomic_bool live{false};auto healthy=std::make_shared<State>();auto pipe=make_pipe(healthy,live);
 pipe->wait_for_client_connection(5000);std::array<uint8_t,4> config{};
 check(pipe->send(config,5000),"healthy generation sends config after data handoff");
 check(healthy->connections==1&&healthy->sends==2&&healthy->acks==1&&healthy->peeks==1&&healthy->data_connections==1&&healthy->disconnects==1,"healthy protocol has one handshake/config write and correct handoff");
 auto slow=std::make_shared<State>();slow->connect_after=3;auto delayed=make_pipe(slow,live);
 delayed->wait_for_client_connection(5000);
 check(slow->connections==3&&delayed->is_connected(),"slow connection survives bounded polling");
 auto unavailable=std::make_shared<State>();unavailable->immediate_connect_failure=true;
 auto missing=make_pipe(unavailable,live);
 TestClock::elapsed_sleeps=0;
 missing->wait_for_client_connection(200);
 const std::vector expected{TestClock::time_point{},TestClock::time_point{50ms},
                            TestClock::time_point{100ms},TestClock::time_point{150ms}};
 check(!missing->is_connected()&&unavailable->attempts==expected&&TestClock::now()==TestClock::time_point{200ms},
       "immediate errors are retried every 50 ms and stop at the deadline");
 auto slow_data=std::make_shared<State>();slow_data->data_connect_after=3;auto delayed_data=make_pipe(slow_data,live);
 delayed_data->wait_for_client_connection(5000);
 check(slow_data->data_connections==3&&slow_data->largest_data_wait<=50&&slow_data->disconnects==1,
       "slow data connection survives bounded polling and completes handoff");
 std::array<uint8_t,8> configuration{};
 check(delayed_data->send(configuration,50)&&slow_data->data_sends==1,
       "configuration reaches the data pipe after delayed connection");
 check(!live&&retired->calls==0,"new generation and independent session remain isolated");
 auto fallback=std::make_shared<State>();fallback->framed=true;auto framed=make_pipe(fallback,live);
 framed->wait_for_client_connection(5000);size_t bytes=0;std::array<uint8_t,8> buffer{};
 check(framed->receive(buffer,bytes,250)==PipeResult::Success&&bytes==4,"framed fallback preserves prefetched bytes");
 check(fallback->data_connections==0&&fallback->disconnects==0,"framed fallback keeps control connection");
 check(finish_timed_out_connection(true),"completed connection survives the polling timeout race");
 check(!finish_timed_out_connection(false),"cancelled connection remains disconnected");
 size_t transferred=0;
 check(drain_timed_out_read(true,transferred)==PipeResult::Success&&transferred==1,"a completed ACK survives the timeout race");
 check(drain_timed_out_read(false,transferred)==PipeResult::Timeout&&transferred==0,"a cancelled read remains a timeout");
 std::cout<<"10 complete production anonymous handshake cancellation/handoff/fallback/isolation scenarios, failures="<<failures<<"\n";
 return failures?1:0;
}
'''
for name,value in [('INTERFACE',interface),('MESSAGE',message),('HELPERS',helpers),('FACTORY',factory),('FACTORY_DECL',factory_decl),('CLASSES',classes),('READ_HANDLER',read_handler.replace('TRUE', 'wait_for_completion').replace('FALSE','0')),('RECEIVE_RESET',receive_reset),('CONNECTION_HANDLER',connection_handler.replace('TRUE','wait_for_completion').replace('FALSE','0'))]:
    code = code.replace('// '+name+'\n',value+'\n')
code=code.replace('CREATE',create)
with tempfile.TemporaryDirectory(prefix='wgc-anonymous-replay-') as temp:
    cpp=Path(temp)/'test.cpp';exe=Path(temp)/'test';cpp.write_text(code)
    subprocess.run([compiler,'-std=c++23','-O2','-pthread','-Wall','-Wextra',str(cpp),'-o',str(exe)],check=True)
    subprocess.run([str(exe)],check=True,timeout=8)
