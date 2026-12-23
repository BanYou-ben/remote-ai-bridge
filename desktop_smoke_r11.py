"""Actual pywebview/WebView2 + production SPA + FastAPI, only isolated synthetic services."""
from __future__ import annotations
import ipaddress,json,os,sys,threading,time,socket,uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from dataclasses import replace

root=Path(__file__).resolve().parent
qa=Path(os.environ["RAB_SYNTHETIC_QA_DIR"]).resolve()
assert qa.is_relative_to(root) and qa.name.startswith("desktop-smoke-")
assert qa.is_dir() and not (qa/"state").exists()

def audit(event,args):
    if event=="socket.connect":
        addr=args[1]
        if isinstance(addr,tuple) and not ipaddress.ip_address(addr[0]).is_loopback:
            raise RuntimeError("Non-loopback network blocked")
    if event=="socket.getaddrinfo" and args[0] not in (None,"127.0.0.1","::1","localhost"):
        raise RuntimeError("Non-loopback DNS blocked")
    if event=="subprocess.Popen" and str(args[0]).replace("\\","/").split("/")[-1].lower() in (
        "ssh","ssh.exe","scp","scp.exe","sftp","sftp.exe","curl","curl.exe","wget","wget.exe","plink","plink.exe"
    ):
        raise RuntimeError("External SSH/network subprocess blocked")
sys.addaudithook(audit)
import webview
import httpx
from app.desktop import DesktopServer,_run_shell,default_dist
from app.domain.errors import RABError
from app.domain.health import CheckResult,CheckStatus
from app.services.doctor import DoctorReport
from app.domain.profile import Profile
from app.domain.ssh_bootstrap import HostPreparation
from app.domain.supervisor import SupervisorSnapshot,SupervisorState,utc_now
from app.services.profile_service import ProfileService
from app.infrastructure.profile_store import ProfileStore
from app.services.runtime_manager import RuntimeManager
from app.services.local_proxy import LocalProxyCandidate,LocalProxyDiscovery,LocalProxyReport,LocalProxyService
from tests.phase24_helpers import runtime_state
from tests.test_api_phase252 import managed_profile,doctor_report
from tests.test_runtime_manager import FakeSupervisor
from app.services.agent.agent_contract import ToolCallDecision, FinalDiagnosisDecision
from app.services.agent.tool_contract import ProfileNameArguments, Tool, ToolResult, profile_tool_definition
from app.services.agent.tool_registry import ToolRegistry
from app.services.ai.diagnosis import StructuredDiagnosis
import app.api.routes as api_routes

failure_profiles=set()
class DemoWorker(FakeSupervisor):
    def run(self,stop_event):
        self.run_calls+=1
        if self.name in failure_profiles:
            self._set(SupervisorState.FAILED,"Synthetic failure: no tunnel acquired")
            self.started.set();return self.snapshot()
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
            if hasattr(socket,"SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            listener.bind(("127.0.0.1",0));listener.listen()
            self.listener_port=listener.getsockname()[1]
            self.synthetic_runtime=replace(runtime_state(profile_name=self.name),tunnel_id=str(uuid.uuid4()),
                remote_port=profiles.get(self.name).remote_port,last_successful_probe_at=utc_now(),supervisor_pid=os.getpid())
            store.save_runtime(self.synthetic_runtime)
            with self._lock:
                self._snapshot=SupervisorSnapshot(self.name,SupervisorState.READY,utc_now(),
                    message="Synthetic QA tunnel and endpoint fixture ready",pid=self.synthetic_runtime.pid,
                    tunnel_id=self.synthetic_runtime.tunnel_id,remote_port=self.synthetic_runtime.remote_port,
                    last_successful_probe_at=self.synthetic_runtime.last_successful_probe_at,runtime_present=True,process_alive=True)
            self.started.set()
            stop_event.wait(120)
        store.clear_runtime(self.name)
        self._set(SupervisorState.STOPPED,"Synthetic QA tunnel stopped")
        return self.snapshot()

store=ProfileStore(qa/"state")
tunnel,proxy,doctor,setup=MagicMock(),MagicMock(),MagicMock(),MagicMock()
profiles=ProfileService(store,tunnel)
workers=[]
def supervisor(name):
    w=DemoWorker(name);workers.append(w);return w
manager=RuntimeManager(profiles,store,proxy,tunnel,supervisor_factory=supervisor)
fingerprint="SHA256:"+"A"*43
def prepare(host,user,port):
    assert (host,user,port)==("example.test","qa-user",22)
    raise RABError("HOST_KEY_CONFIRMATION_REQUIRED","Synthetic host confirmation",details={"host":host,"port":port,"fingerprint":fingerprint,"key_type":"ssh-ed25519"})
setup.prepare.side_effect=prepare
setup.confirm_host_key.return_value=HostPreparation("example.test",22,"ssh-ed25519",fingerprint,"READY_TO_AUTH")
candidate=LocalProxyCandidate("127.0.0.1",7897,True,True,True)
proxy.discover.return_value=LocalProxyDiscovery(candidate,(candidate,))
def create(name,host,user,password,**kw):
    assert (name,host,user,password)==("lab-demo","example.test","qa-user","synthetic-only")
    assert kw["confirmed_fingerprint"]==fingerprint
    p=replace(managed_profile(name),host=host,username=user,ssh_target=user+"@"+host,ssh_port=22)
    return profiles.create(p)
setup.setup_managed_profile.side_effect=create
# Repair-only local proxy fixture. TCP and CONNECT are real loopback socket
# observations. No forwarding/DNS/TLS/external requests: endpoint/SSH checks
# explicitly simulated so the user QA does not access remote systems.
proxy_bad=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
proxy_bad.bind(("127.0.0.1",0)) # reserved but intentionally not listening
bad_port=proxy_bad.getsockname()[1]
proxy_bad_candidate=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
proxy_bad_candidate.bind(("127.0.0.1",0))
bad_candidate_port=proxy_bad_candidate.getsockname()[1]
proxy_good=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
proxy_good.bind(("127.0.0.1",0));proxy_good.listen(20);proxy_good.settimeout(.25)
good_port=proxy_good.getsockname()[1]
proxy_stop=threading.Event();proxy_connect_count=[]
def serve_proxy():
    while not proxy_stop.is_set():
        try:conn,_=proxy_good.accept()
        except (OSError,TimeoutError):continue
        with conn:
            conn.settimeout(.3)
            try:
                data=conn.recv(4096)
                if data.startswith(b"CONNECT "):
                    proxy_connect_count.append(1)
                    conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            except OSError:pass
proxy_thread=threading.Thread(target=serve_proxy,daemon=True);proxy_thread.start()
real_local=LocalProxyService(timeout=.4)
def passed(name):return CheckResult(name,CheckStatus.PASS,"Synthetic fixture verified")
def skipped(name):return CheckResult(name,CheckStatus.SKIP,"Prior stage failed or offline fixture")
def local_inspect(p):
    if not p.name.startswith("repair-"):return LocalProxyReport(passed("TCP"),passed("CONNECT"),passed("Endpoint"))
    assert p.local_proxy_port in (bad_port,bad_candidate_port,good_port)
    tcp=real_local.check_tcp("127.0.0.1",p.local_proxy_port)
    if not tcp.passed:return LocalProxyReport(tcp,skipped("CONNECT"),skipped("Endpoint"))
    handshake=real_local.check_http_proxy("127.0.0.1",p.local_proxy_port,"fixture.example",443)
    return LocalProxyReport(tcp,handshake,passed("Endpoint simulated") if handshake.passed else skipped("Endpoint"))
proxy.inspect.side_effect=local_inspect
def doctor_fixture(p):
    if not p.name.startswith("repair-"):return doctor_report()
    snap=manager.status(p.name);local=local_inspect(p)
    if snap.state is SupervisorState.READY and snap.process_alive is True:
        return DoctorReport(local,passed("SSH synthetic"),passed("Tunnel synthetic"),passed("Listener synthetic"),passed("Endpoint synthetic"))
    return DoctorReport(local,passed("SSH config synthetic"),CheckResult("Tunnel",CheckStatus.FAIL,"No owned runtime","NO_RUNTIME_STATE"),skipped("Remote listener"),skipped("Remote endpoint"))
doctor.run.side_effect=doctor_fixture
tunnel.inspector.matches.side_effect=lambda runtime: any(getattr(w,"synthetic_runtime",None)==runtime and w.snapshot().state is SupervisorState.READY for w in workers)
# Explicit test-only synthetic model passed through the production consent gate,
# profile scope, agent runner, evidence validator and public result serializer.
# The real DeepSeek factory is not called, no paid credentials or network.
model_calls=[]
partial_mode=threading.Event()
partial_http_calls=[]
tool_profiles=[]
tool_delay=threading.Event()
registry=ToolRegistry()
def fixture_doctor(arguments):
    tool_profiles.append(arguments.profile_name)
    if tool_delay.is_set():
        time.sleep(2.5)
    evidence={"id":"connection.ssh.config","category":"connection","name":"SSH config","status":"FAIL","detail":"Synthetic verification fixture","error_code":"SSH_CONFIG_INVALID","http_status":None}
    return ToolResult("run_doctor",True,{"evidence":[evidence]})
registry.register(Tool(profile_tool_definition("run_doctor","Synthetic doctor fixture"),ProfileNameArguments,fixture_doctor))
class FixtureModel:
    def __init__(self):
        self.calls=0
    def decide(self,request,state,tools):
        self.calls+=1
        if self.calls==1:return ToolCallDecision("run_doctor",{"profile_name":"selected_profile"})
        return FinalDiagnosisDecision(StructuredDiagnosis(
            "\u6a21\u62df\u9a8c\u6536\uff1aSSH \u914d\u7f6e\u68c0\u67e5\u5931\u8d25",
            "connection.ssh",("connection.ssh.config",),
            ("\u6a21\u62df\u914d\u7f6e\u95ee\u9898",),("\u68c0\u67e5SSH\u914d\u7f6e",),"medium","fault"
        ))
def create_fixture_model(secret):
    assert secret=="synthetic-fixture-key"
    model_calls.append("created")
    if partial_mode.is_set():
        import httpx2
        from app.services.agent.web_diagnostics import create_deepseek_model
        model=create_deepseek_model(secret)
        def reply(request):
            partial_http_calls.append(1)
            first=len(partial_http_calls)==1
            if not first and len(partial_http_calls)!=2:raise AssertionError("unexpected extra synthetic model call")
            msg={"role":"assistant","content":None,"tool_calls":[{"id":"fixture_tool","type":"function","function":{"name":"run_doctor","arguments":json.dumps({"profile_name":"selected_profile"})}}]} if first else {"role":"assistant","content":"RAW_UNVALIDATED_MODEL_TEXT_MUST_NOT_RENDER"}
            return httpx2.Response(200,json={"id":"partial-fixture","object":"chat.completion","created":1,"model":"deepseek-flash","choices":[{"index":0,"finish_reason":"tool_calls" if first else "stop","message":msg}]},request=request)
        model.root_client._client._mounts={}
        model.root_client._client._transport=httpx2.MockTransport(reply)
        return model
    return FixtureModel()
api_routes.create_deepseek_model=create_fixture_model
# Ordinary chat: exercise actual production ChatDeepSeek SDK request protocol,
# replacing its HTTP transport in this synthetic QA only. No tools or paid calls.
chat_http=[]
chat_delay=threading.Event()
chat_failure=threading.Event()
def create_chat_fixture_model(secret):
    assert secret=="synthetic-fixture-key"
    import httpx2
    from app.services.agent.web_diagnostics import create_deepseek_model
    model=create_deepseek_model(secret)
    def reply(request):
        body=json.loads(request.content)
        assert request.url.host=="api.deepseek.com" and request.url.path.endswith("/chat/completions")
        assert not body.get("tools") and not body.get("tool_choice")
        messages=body["messages"]
        assert messages[0]["role"]=="system" and messages[-1]["role"]=="user"
        assert all(m["role"] in ("system","user","assistant") for m in messages)
        serial=json.dumps(messages,ensure_ascii=False)
        assert not any(x in serial for x in ("lab-demo","other-demo","example.test","synthetic-fixture-key","connection.ssh.config"))
        chat_http.append(messages)
        if chat_delay.is_set():time.sleep(2.5)
        if chat_failure.is_set():raise httpx2.ReadTimeout("synthetic protocol timeout",request=request)
        question=messages[-1]["content"]
        if question=="\u4f60\u597d":content="\u4f60\u597d\uff01\u6211\u53ef\u4ee5\u548c\u4f60\u804a\u6280\u672f\u6982\u5ff5\uff0c\u4e5f\u53ef\u4ee5\u534f\u52a9\u670d\u52a1\u5668\u8bca\u65ad\u3002\uff08\u6a21\u62df\u9a8c\u6536\u56de\u590d\uff09"
        elif "SSH" in question:content="SSH \u662f\u4e00\u79cd\u52a0\u5bc6\u7684\u8fdc\u7a0b\u8fde\u63a5\u534f\u8bae\uff0c\u53ef\u7528\u4e8e\u5b89\u5168\u767b\u5f55\u548c\u8f6c\u53d1\u6d41\u91cf\u3002\uff08\u6a21\u62df\u9a8c\u6536\u56de\u590d\uff09"
        elif "\u5b57\u5178" in question:content="Python \u5b57\u5178\u662f\u7528\u952e\u503c\u5bf9\u5b58\u50a8\u6570\u636e\u7684\u5bb9\u5668\u3002\uff08\u6a21\u62df\u9a8c\u6536\u56de\u590d\uff09"
        else:content="\u6a21\u62df\u666e\u901a\u804a\u5929\u56de\u590d "+str(len(chat_http))
        return httpx2.Response(200,json={"id":"chat-fixture","object":"chat.completion","created":1,"model":"deepseek-flash","choices":[{"index":0,"finish_reason":"stop","message":{"role":"assistant","content":content}}]},request=request)
    model.root_client._client._mounts={}
    model.root_client._client._transport=httpx2.MockTransport(reply)
    return model
api_routes.create_chat_model=create_chat_fixture_model
services=SimpleNamespace(store=store,profiles=profiles,runtime_manager=manager,setup=setup,local_proxy=proxy,doctor=doctor,agent_tool_registry=registry)
server=DesktopServer(default_dist(),state_dir=qa/"state",services=services)
server.start()
results={"port":server.port,"steps":[],"screenshots":[],"synthetic":True}
def mark(step):
    results["steps"].append(step);print("PASS",step,flush=True)

with httpx.Client(trust_env=False,timeout=3) as h:
    assert h.get(server.origin+"/api/profiles").status_code==403
mark("external process without session denied")
orig_create=webview.create_window
seen=False
finished=threading.Event()
def smoke(w):
    try:
        def js(s):
            return w.evaluate_js(s)
        def until(s,timeout=12):
            end=time.monotonic()+timeout
            while time.monotonic()<end:
                try:
                    x=js(s)
                    if x:return x
                except Exception:
                    pass
                time.sleep(.2)
            raise AssertionError("DOM wait timed out: "+s[:120])
        def sel(t):return "[data-test="+json.dumps(t)+"]"
        def exists(t):return until("!!document.querySelector("+json.dumps(sel(t))+")")
        def click(t):
            exists(t);assert js("(()=>{const x=document.querySelector("+json.dumps(sel(t))+");if(x.disabled)return false;x.click();return true})()")
        def fill(t,v):
            exists(t);assert js("(()=>{const x=document.querySelector("+json.dumps(sel(t))+");x.value="+json.dumps(v)+";x.dispatchEvent(new Event('input',{bubbles:true}));x.dispatchEvent(new Event('change',{bubbles:true}));return true})()")
        def text(t):return js("document.querySelector("+json.dumps(sel(t))+").innerText")

        def visible(t):
            return until("(()=>{const e=document.querySelector("+json.dumps(sel(t))+");if(!e)return false;const b=e.getBoundingClientRect();return b.width>0&&b.height>0&&getComputedStyle(e).visibility!=='hidden'})()")
        def user_click(t):
            visible(t)
            js("document.querySelector("+json.dumps(sel(t))+").scrollIntoView({block:'nearest',inline:'nearest'})")
            until("(()=>{const e=document.querySelector("+json.dumps(sel(t))+");const b=e.getBoundingClientRect();const hit=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);return !e.disabled&&!!hit&&(hit===e||e.contains(hit))})()")
            click(t)
        def cdp(method,params):
            # Dispatch actual input into the owned WebView2 only, never the user's pointer.
            import System
            operations=[]
            def begin():
                operations.append(w.native.webview.CoreWebView2.CallDevToolsProtocolMethodAsync(method,json.dumps(params)))
            w.native.Invoke(System.Action(begin))
            assert operations and operations[0].Wait(10000), 'WebView input timeout'
            return operations[0].Result
        def right_click(t):
            visible(t)
            js("document.querySelector("+json.dumps(sel(t))+").scrollIntoView({block:'nearest'})")
            point=until("(()=>{const e=document.querySelector("+json.dumps(sel(t))+");const b=e.getBoundingClientRect();const x=b.left+b.width*.4,y=b.top+b.height/2;const hit=document.elementFromPoint(x,y);return hit&&(hit===e||e.contains(hit))?[x,y]:false})()")
            x,y=point
            cdp('Input.dispatchMouseEvent',{'type':'mousePressed','button':'right','buttons':2,'x':x,'y':y,'clickCount':1})
            cdp('Input.dispatchMouseEvent',{'type':'mouseReleased','button':'right','buttons':0,'x':x,'y':y,'clickCount':1})
        def scroll_and_click(t):
            visible(t)
            js("document.querySelector("+json.dumps(sel(t))+").scrollIntoView({block:'nearest',inline:'nearest'})")
            user_click(t)
        def wait_drawer(open=True):
            val='false' if open else 'true'
            until("document.querySelector('[data-test=desktop-ai-drawer]')?.getAttribute('aria-hidden')==="+json.dumps(val))
            if open: visible("drawer-context")
        def send_chat(q):
            visible("drawer-input")
            fill("drawer-input",q)
            user_click("drawer-send")

        def verify_open_geometry():
            check="""(()=>{const b=(s)=>document.querySelector(s).getBoundingClientRect(); const l=b('.desktop-sidebar'),m=b('.desktop-main'),d=b('#desktop-ai-drawer'),W=document.documentElement.clientWidth;return Math.abs(l.left)<3&&Math.abs(l.width-240)<3&&Math.abs(m.left-l.right)<3&&Math.abs(d.left-m.right)<3&&Math.abs(d.width-360)<3&&Math.abs(W-d.right)<3&&Math.abs(m.width-(W-600))<3})()"""
            until(check)
            rects=js("""(()=>['.desktop-sidebar','.desktop-main','#desktop-ai-drawer'].map(s=>{const r=document.querySelector(s).getBoundingClientRect();return [r.left,r.width,r.right]}))()""")
            print("ACTUAL_LAYOUT",json.dumps(rects),flush=True)
        def shot(name):
            time.sleep(.35) # let the 200ms drawer toggle transition settle before capture
            # Capture only the owned WebView2 control, not the desktop or other windows.
            try:
                import System
                from System.IO import FileStream,FileMode,FileAccess
                from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
                p=qa/name
                stream=FileStream(str(p),FileMode.CreateNew,FileAccess.Write)
                holder=[]
                def begin():
                    holder.append(w.native.webview.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,stream))
                w.native.Invoke(System.Action(begin))
                if not holder or not holder[0].Wait(10000):raise RuntimeError("capture timeout")
                stream.Dispose()
                assert p.stat().st_size>5000
                results["screenshots"].append(name)
                print("CAPTURE",name,flush=True)
            except Exception as e:
                print("CAPTURE_FAILED",type(e).__name__,flush=True)
        # Trace only this owned WebView window's button events, never input contents.
        js("window.qaEvents=[];for(const kind of ['click','contextmenu'])document.addEventListener(kind,e=>{if(window.qaEvents.length<150)window.qaEvents.push([kind,e.isTrusted,e.target.closest('[data-test]')?.getAttribute('data-test')||e.target.className?.baseVal||String(e.target.className||'').slice(0,80),!!document.querySelector('.desk-modal')])},true)")
        exists("desktop-empty")
        assert "Remote AI Bridge" in js("document.body.innerText")
        assert js("window.pywebview.platform")=="edgechromium"
        mark("native Edge WebView2 and authorized Vue empty state")
        results["native_visual"] = js("(()=>{const s=getComputedStyle(document.querySelector('.desktop-shell'));const b=getComputedStyle(document.querySelector('.desktop-main'));return {devicePixelRatio:window.devicePixelRatio,viewportScale:window.visualViewport?.scale,fontFamily:s.fontFamily,fontSize:b.fontSize,lineHeight:b.lineHeight,transform:s.transform}})()")
        assert results["native_visual"]["transform"]=="none" and results["native_visual"]["viewportScale"]==1
        try:
            import ctypes
            results["native_visual"]["windowDpi"]=ctypes.windll.user32.GetDpiForWindow(int(w.native.Handle.ToInt64()))
        except Exception:pass
        print("VISUAL",json.dumps(results["native_visual"],ensure_ascii=True),flush=True)
        shot("01-empty.png")
        user_click("desktop-ai-settings")
        visible("model-settings-dialog")
        until("document.querySelector('[data-test=model-settings-status]')?.textContent.includes('未配置')")
        assert not model_calls
        user_click("model-settings-close")
        mark("model settings accessible without any server; no model request")
        assert js("document.querySelector('[data-test=desktop-ai-drawer]').getAttribute('aria-hidden')")=="true"
        main_before=js("document.querySelector('.desktop-main').getBoundingClientRect().width")
        user_click("desktop-ai-toggle");wait_drawer()
        until("Math.abs(document.querySelector('[data-test=desktop-ai-drawer]').getBoundingClientRect().width-360)<3")
        verify_open_geometry()
        assert js("document.querySelector('.desktop-main').getBoundingClientRect().width")<main_before-330
        user_click("drawer-suggest")
        assert js("document.querySelector('[data-test=drawer-input]').value.length")>0 and not model_calls
        user_click("drawer-send")
        until("document.querySelectorAll('.desktop-ai-reply').length>=2")
        assert not model_calls and not tool_profiles
        mark("empty-state AI drawer 240/360 layout, shrink, local guidance no model")
        shot("01-empty-drawer.png")
        # Even without a server, normal conversation uses the configured model.
        send_chat("\u4f60\u597d")
        visible("drawer-ai-settings")
        assert not chat_http and not model_calls and not tool_profiles
        user_click("drawer-ai-settings");visible("model-settings-dialog")
        fill("model-settings-key","synthetic-fixture-key");user_click("model-settings-save")
        until("document.querySelector('[data-test=model-settings-status]')?.textContent.includes('\u5df2\u914d\u7f6e')")
        user_click("model-settings-close")
        send_chat("\u4f60\u597d");visible("drawer-chat-answer")
        assert len(chat_http)==1 and [m['role'] for m in chat_http[-1]]==['system','user']
        assert not model_calls and not tool_profiles and not profiles.list()
        shot("11-chat-empty.png")
        send_chat("Python\u5b57\u5178\u662f\u4ec0\u4e48")
        until("document.querySelectorAll('[data-test=drawer-chat-answer]').length===2")
        assert len(chat_http)==2 and [m['role'] for m in chat_http[-1]]==['system','user','assistant','user']
        assert chat_http[-1][1]['content']=="\u4f60\u597d"
        mark("no-server general greeting and follow-up ordinary context over actual SDK protocol, one request each, no tools")
        user_click("desktop-ai-settings");visible("model-settings-dialog")
        user_click("model-settings-delete")
        until("document.querySelector('[data-test=model-settings-status]')?.textContent.includes('\u672a\u914d\u7f6e')")
        user_click("model-settings-close")
        user_click("drawer-close");wait_drawer(False)
        user_click("desktop-add")
        fill("desk-name","lab-demo");fill("desk-host","example.test");fill("desk-user","qa-user");fill("desk-port",22)
        user_click("desktop-ai-toggle");wait_drawer()
        until("(()=>{const m=document.querySelector('.desk-modal').getBoundingClientRect();const d=document.querySelector('[data-test=desktop-ai-drawer]').getBoundingClientRect();return m.right<=d.left+2})()")
        assert "1 / 4" in text("drawer-context")
        send_chat("默认端口是多少？")
        until("document.querySelectorAll('.desktop-ai-reply').length>=2")
        assert not model_calls
        mark("setup modal and AI drawer simultaneously operable, step-specific local help")
        shot("02-add-server-drawer.png")
        # Narrow native window: both primary setup and drawer must remain operable.
        w.resize(960,640)
        until("window.innerWidth < 1050")
        visible("desk-name");visible("drawer-input")
        assert js("document.documentElement.scrollWidth<=window.innerWidth+2")
        verify_open_geometry()
        mark("minimum-size modal and drawer remain usable without page horizontal overflow")
        w.resize(1200,800)
        until("window.innerWidth > 1100")
        user_click("drawer-close");wait_drawer(False)
        shot("02-add-server.png")
        user_click("desk-prepare")
        exists("desk-confirm");user_click("desk-fingerprint-details");shot("03-host-confirm.png")
        user_click("desk-confirm");exists("desk-discover")
        click("desk-discover");exists("desk-proxy-7897");click("desk-proxy-next")
        fill("desk-password","synthetic-only")
        click("desk-create")
        exists("desktop-select-lab-demo");exists("desktop-connection")
        assert len(profiles.list())==1 and setup.setup_managed_profile.call_count==1
        mark("host confirmation, proxy discovery and synthetic profile creation via live API")
        click("desktop-select-lab-demo")
        user_click("desktop-main-action")
        until("document.querySelector('[data-test=desktop-status]')?.textContent.includes('\u5df2\u8fde\u63a5')||document.querySelector('[data-test=desktop-status]')?.textContent.includes('\u5df2\u6838\u9a8c')")
        assert manager.status("lab-demo").state is SupervisorState.READY
        with socket.create_connection(("127.0.0.1",workers[-1].listener_port),timeout=2):pass
        mark("one-click synthetic connect with real temporary loopback listener")
        assert js("(()=>{const b=document.querySelector('.desktop-float-ai').getBoundingClientRect(),l=document.querySelector('.desktop-float-ai span').getBoundingClientRect(),a=document.querySelector('[data-test=desktop-advanced-settings] span').getBoundingClientRect();return l.bottom<=innerHeight&&l.top>=0&&(a.right<=b.left||a.left>=b.right||a.bottom<=b.top||a.top>=b.bottom)})()")
        results["native_visual"]["scrollbarColor"]=js("getComputedStyle(document.documentElement).scrollbarColor")
        shot("04-connected.png")
        user_click("desktop-ai-toggle");wait_drawer()
        assert "lab-demo" in text("drawer-context")
        verify_open_geometry()
        shot("04-connected-drawer.png")
        user_click("drawer-close");wait_drawer(False)
        mark("selected connected server context bound to AI drawer")
        user_click("desktop-settings");visible("desktop-profile-dialog")
        visible("desktop-profile-remote-port")
        until("document.querySelector('[data-test=desktop-profile-remote-port]').disabled")
        assert js("location.hash==='#/desktop'")
        user_click("desktop-profile-close")
        mark("connected profile white settings open, editing safely disabled, same desktop route")
        user_click("desktop-doctor")
        until("!!document.querySelector('.doctor-check')")
        mark("live Doctor UI with synthetic health report")
        shot("05-doctor.png")
        assert js("(()=>{document.querySelector('.doctor-header .close-button').click();return true})()")
        user_click("desktop-main-action")
        until("document.querySelector('[data-test=desktop-main-action]')?.textContent.includes('\u8fde\u63a5\u670d\u52a1\u5668')")
        assert manager.status("lab-demo").state is SupervisorState.STOPPED
        mark("one-click synthetic disconnect")
        # Regular configuration flow stays on the white native desktop.
        if not js("document.querySelector('.desktop-details').open"):
            user_click("desktop-advanced-settings")
        user_click("desktop-profile-details");visible("desktop-profile-dialog")
        until("!document.querySelector('[data-test=desktop-profile-remote-port]').disabled")
        fill("desktop-profile-remote-port",17891)
        scroll_and_click("desktop-profile-save")
        end=time.monotonic()+12
        while time.monotonic()<end and profiles.get("lab-demo").remote_port!=17891:time.sleep(.2)
        assert profiles.get("lab-demo").remote_port==17891 and js("location.hash==='#/desktop'")
        shot("05-white-profile-settings.png")
        mark("white desktop profile edit persists through real API, no route change")
        assert profiles.get("lab-demo").name=="lab-demo"
        scroll_and_click("desktop-profile-delete");visible("desktop-delete-dialog")
        assert "lab-demo" in text("desktop-delete-target")
        user_click("desktop-delete-cancel")
        assert profiles.get("lab-demo").name=="lab-demo"
        if js("!!document.querySelector('[data-test=desktop-profile-dialog]')"):user_click("desktop-profile-close")
        mark("managed configuration offers local-only removal; cancelling never changes it")
        profiles.create(Profile(1,"legacy-demo","legacy-fixture"))
        managed=managed_profile("managed-delete-demo")
        profiles.create(managed)
        # Sentinel outside profile/runtime JSON represents retained managed artifacts.
        sentinel=qa/"retained-credential-sentinel.txt"
        sentinel.write_text("synthetic; never access actual credentials",encoding="utf-8")
        click("desktop-refresh");exists("desktop-select-legacy-demo");exists("desktop-select-managed-delete-demo")
        # Right click the non-selected target via trusted, window-scoped WebView2 input.
        right_click("desktop-select-legacy-demo");visible("desktop-profile-context-menu")
        shot("11-server-context-menu.png")
        assert js("document.querySelector('[data-test=desktop-select-lab-demo]').getAttribute('aria-current')==='true'")
        user_click("desktop-context-delete");visible("desktop-delete-dialog")
        assert "legacy-demo" in text("desktop-delete-target")
        user_click("desktop-delete-cancel")
        assert profiles.get("legacy-demo").name=="legacy-demo" and profiles.get("lab-demo").name=="lab-demo"
        # Keyboard-accessible sibling button is a real focusable control.
        visible("desktop-more-legacy-demo")
        assert js("(()=>{const e=document.querySelector('[data-test=desktop-more-legacy-demo]');e.focus();return document.activeElement===e})()")
        js("window.qaKeyboard=[];document.addEventListener('keydown',e=>window.qaKeyboard.push([e.key,e.isTrusted]),true)")
        cdp('Input.dispatchKeyEvent',{'type':'rawKeyDown','key':'ArrowDown','code':'ArrowDown','windowsVirtualKeyCode':40,'nativeVirtualKeyCode':40})
        cdp('Input.dispatchKeyEvent',{'type':'keyUp','key':'ArrowDown','code':'ArrowDown','windowsVirtualKeyCode':40,'nativeVirtualKeyCode':40})
        print('WEBVIEW_KEYBOARD',js('({events:window.qaKeyboard,focused:document.hasFocus(),target:document.activeElement?.getAttribute("data-test")})'),flush=True)
        visible("desktop-profile-context-menu")
        user_click("desktop-context-delete");visible("desktop-delete-dialog")
        assert "legacy-demo" in text("desktop-delete-target")
        user_click("desktop-delete-confirm")
        until("!document.querySelector('[data-test=desktop-select-legacy-demo]')")
        assert {p.name for p in profiles.list()}=={"lab-demo","managed-delete-demo"}
        mark("real WebView2 right-click on nonselected profile, cancel, keyboard menu and confirmed legacy removal")
        # Actively connected managed profile cannot be removed; explicit disconnect required.
        manager.start("managed-delete-demo")
        end=time.monotonic()+12
        while time.monotonic()<end and manager.status("managed-delete-demo").state is not SupervisorState.READY:time.sleep(.1)
        assert manager.status("managed-delete-demo").state is SupervisorState.READY
        click("desktop-refresh")
        right_click("desktop-select-managed-delete-demo");visible("desktop-profile-context-menu")
        user_click("desktop-context-delete");visible("desktop-delete-dialog");visible("desktop-delete-locked")
        assert js("document.querySelector('[data-test=desktop-delete-confirm]').disabled")
        user_click("desktop-delete-cancel")
        assert profiles.get("managed-delete-demo")==managed and manager.status("managed-delete-demo").state is SupervisorState.READY
        user_click("desktop-select-managed-delete-demo");user_click("desktop-main-action")
        end=time.monotonic()+12
        while time.monotonic()<end and manager.status("managed-delete-demo").state is not SupervisorState.STOPPED:time.sleep(.1)
        assert manager.status("managed-delete-demo").state is SupervisorState.STOPPED
        mark("active managed removal blocked; user separately disconnects owned fixture")
        right_click("desktop-select-managed-delete-demo");visible("desktop-profile-context-menu")
        user_click("desktop-context-delete");visible("desktop-delete-dialog")
        until("!document.querySelector('[data-test=desktop-delete-confirm]').disabled")
        shot("12-confirm-managed-delete.png")
        user_click("desktop-delete-confirm")
        until("!document.querySelector('[data-test=desktop-select-managed-delete-demo]')")
        assert [p.name for p in profiles.list()]==["lab-demo"]
        assert sentinel.read_text(encoding="utf-8")=="synthetic; never access actual credentials"
        assert store.load_runtime("managed-delete-demo") is None and not tunnel.disconnect.called and not tunnel.inspector.terminate_owned.called and not tunnel.remote_probe.check_listener.called
        # Same name can be created normally again without inheriting old worker state.
        profiles.create(replace(managed,key_id="b"*32))
        assert manager.status("managed-delete-demo").state is SupervisorState.UNSUPERVISED
        profiles.delete("managed-delete-demo", local_only=True)
        mark("confirmed managed local-only deletion retains artifacts and same name recreation has no ghost runtime")
        mark("all removal operations remain on white desktop")
        assert js("location.hash==='#/desktop' && !document.querySelector('.desktop-shell a[href^=\"#/profiles\"]') && !document.querySelector('.desktop-shell a[href=\"#/dashboard\"]')")
        exists("desktop-connection")
        mark("ordinary desktop flows never navigate to legacy black console; hidden legacy routes remain API compatible")
        user_click("desktop-ai-toggle");wait_drawer()
        assert "lab-demo" in text("drawer-context")
        send_chat("connect lab-demo")
        visible("drawer-connect-confirm")
        user_click("drawer-connect-cancel")
        until("!document.querySelector('[data-test=drawer-connect-confirm]')")
        assert manager.status("lab-demo").state is SupervisorState.STOPPED
        mark("AI drawer natural connect cancellation no runtime action")
        send_chat("connect lab-demo")
        visible("drawer-connect-confirm")
        user_click("drawer-connect-confirm")
        until("document.querySelector('[data-test=desktop-status]')?.textContent.includes('\u5df2\u8fde\u63a5')||document.querySelector('[data-test=desktop-status]')?.textContent.includes('\u5df2\u6838\u9a8c')")
        assert manager.status("lab-demo").state is SupervisorState.READY
        mark("exact-profile natural connect confirmed using existing one-use token")
        # No saved key: direct question must explain settings, not call model.
        send_chat("查看系统负载")
        visible("drawer-ai-settings")
        assert not model_calls and not tool_profiles
        user_click("drawer-ai-settings");visible("model-settings-dialog")
        fill("model-settings-key","synthetic-fixture-key")
        user_click("model-settings-save")
        until("document.querySelector('[data-test=model-settings-status]')?.textContent.includes('已配置')")
        assert js("document.querySelector('[data-test=model-settings-key]').value")==''
        assert not model_calls and 'synthetic-fixture-key' not in js("document.body.innerText")
        shot("06-model-settings.png")
        user_click("model-settings-close")
        mark("missing config no provider call; DPAPI settings save hides key, clear input and no model request")
        # Reproduce the reported user symptom while a managed profile is selected.
        user_click("drawer-new")
        before=len(chat_http)
        send_chat("\u4f60\u597d");visible("drawer-chat-answer")
        assert len(chat_http)==before+1 and len(chat_http[-1])==2 and not model_calls and not tool_profiles
        send_chat("SSH\u662f\u4ec0\u4e48\uff1f")
        until("document.querySelectorAll('[data-test=drawer-chat-answer]').length===2")
        assert len(chat_http)==before+2 and len(chat_http[-1])==4
        assert not js("!!document.querySelector('[data-test=drawer-result]')")
        shot("12-chat-profile.png")
        mark("selected-server greeting and unrelated SSH explanation remain ordinary one-request chat, no diagnosis or server details")
        # Explicitly asking current connection status must not invent state from a model.
        n=len(chat_http);send_chat("\u5f53\u524d\u8fde\u63a5\u72b6\u6001")
        until("!document.querySelector('[data-test=drawer-pending]')")
        assert len(chat_http)==n and not model_calls and manager.status("lab-demo").state is SupervisorState.READY
        until("document.querySelector('.desktop-ai-body')?.innerText.includes('\u6700\u8fd1\u6838\u9a8c\u901a\u8fc7')")
        fill("drawer-mode","chat");send_chat("\u5f53\u524d\u8fde\u63a5\u72b6\u6001")
        until("!document.querySelector('[data-test=drawer-pending]')")
        assert len(chat_http)==n and not model_calls
        fill("drawer-mode","auto")
        mark("actual connection status question stays in local evidence path, no model request, even in explicit chat mode")
        user_click("drawer-new");chat_failure.set();before=len(chat_http)
        send_chat("\u89e3\u91caPython\u5f02\u5e38")
        visible("drawer-chat-error")
        assert len(chat_http)==before+1 and not js("!!document.querySelector('[data-test=drawer-chat-answer]')")
        chat_failure.clear()
        mark("ordinary model transport timeout is clear and never auto-retries")
        user_click("drawer-new");chat_delay.set();before=len(chat_http)
        send_chat("\u89e3\u91caPython\u5217\u8868")
        visible("drawer-chat-stop")
        end=time.monotonic()+5
        while len(chat_http)==before and time.monotonic()<end:time.sleep(.05)
        assert len(chat_http)==before+1
        user_click("drawer-chat-stop")
        until("!document.querySelector('[data-test=drawer-pending]')")
        assert len(chat_http)==before+1 and not js("!!document.querySelector('[data-test=drawer-chat-answer]')")
        chat_delay.clear()
        mark("ordinary chat cancellation discards late text, no extra provider request")
        user_click("drawer-new")
        send_chat("查看系统负载")
        visible("drawer-result")
        assert len(model_calls)==1 and tool_profiles==["lab-demo"]
        assert "connection.ssh.config" in text("drawer-result")
        assert not js("!!document.querySelector('[data-test=drawer-ai-key]')")
        mark("configured diagnosis direct through real FastAPI without key or fee popup; scoped evidence")
        shot("06-ai-result-drawer.png")
        # Create a second test-only profile then switch while first profile model is in flight.
        profiles.create(Profile(1,"other-demo","other-fixture"))
        user_click("desktop-refresh")
        visible("desktop-select-other-demo")
        user_click("desktop-select-lab-demo")
        if js("document.querySelector('[data-test=desktop-ai-drawer]').getAttribute('aria-hidden')")=="true":
            user_click("desktop-ai-toggle");wait_drawer()
        user_click("drawer-new")
        chat_delay.set();before=len(chat_http)
        send_chat("\u89e3\u91caPython\u96c6\u5408")
        visible("drawer-pending")
        end=time.monotonic()+5
        while len(chat_http)==before and time.monotonic()<end:time.sleep(.05)
        assert len(chat_http)==before+1
        user_click("desktop-select-other-demo")
        until("document.querySelector('[data-test=drawer-context]').textContent.includes('other-demo')")
        until("!document.querySelector('[data-test=drawer-pending]')")
        assert not js("!!document.querySelector('[data-test=drawer-chat-answer]')")
        chat_delay.clear()
        send_chat("\u4f60\u597d");visible("drawer-chat-answer")
        assert len(chat_http)==before+2 and [m['role'] for m in chat_http[-1]]==['system','user']
        user_click("desktop-select-lab-demo");assert not js("!!document.querySelector('[data-test=drawer-chat-answer]')")
        user_click("drawer-new")
        mark("ordinary in-flight response and history cannot cross a profile switch; fresh chat on second profile")
        tool_delay.set()
        send_chat("排查连接卡顿")
        visible("drawer-pending")
        user_click("desktop-select-other-demo")
        until("document.querySelector('[data-test=drawer-context]').textContent.includes('other-demo')")
        assert js("!document.querySelector('[data-test=drawer-result]')")
        assert js("document.querySelector('[data-test=drawer-send]').disabled")
        until("!document.querySelector('[data-test=drawer-pending]')")
        assert js("!document.querySelector('[data-test=drawer-result]')") and len(model_calls)==2 and tool_profiles==["lab-demo","lab-demo"]
        tool_delay.clear()
        mark("in-flight model response never crosses profile switch; repeat costs gated")
        user_click("drawer-close");wait_drawer(False)
        user_click("desktop-select-lab-demo")
        user_click("desktop-ai-toggle");wait_drawer()
        assert not js("!!document.querySelector('[data-test=drawer-result]')")
        mark("close and reopen isolates conversation state while settings credential persists")
        user_click("desktop-select-lab-demo")
        assert "lab-demo" in text("drawer-context")
        partial_mode.set()
        send_chat("检查SSH连接")
        visible("drawer-result")
        assert len(partial_http_calls)==2 and tool_profiles[-1]=="lab-demo"
        rendered=text("drawer-result")
        assert "基础诊断" in rendered and "AI报告未完成" in rendered.replace(' ','')
        assert "connection.ssh.config" in rendered and "RAW_UNVALIDATED_MODEL_TEXT" not in rendered
        mark("real ChatDeepSeek SDK MockTransport plain-stop fallback, two calls, basic evidence only, direct settings-based diagnosis")
        shot("07-partial-basic-diagnosis.png")
        partial_mode.clear()
        # Stop a diagnosis at a real SDK fixture tool boundary; no second request.
        user_click("drawer-new")
        partial_http_calls.clear();partial_mode.set();tool_delay.set()
        send_chat("检查SSH连接")
        visible("drawer-pending");visible("drawer-ai-stop")
        deadline=time.monotonic()+5
        while len(partial_http_calls)<1 and time.monotonic()<deadline:time.sleep(.05)
        assert len(partial_http_calls)==1
        user_click("drawer-ai-stop")
        until("!document.querySelector('[data-test=drawer-pending]')")
        assert len(partial_http_calls)==1 and not js("!!document.querySelector('[data-test=drawer-result]')")
        partial_mode.clear();tool_delay.clear()
        mark("stop current diagnosis at tool boundary prevents further SDK invocation")
        user_click("desktop-ai-settings");visible("model-settings-dialog")
        until("document.querySelector('[data-test=model-settings-status]')?.textContent.includes('已配置')")
        assert js("document.querySelector('[data-test=model-settings-key]').value")==''
        user_click("model-settings-delete")
        until("document.querySelector('[data-test=model-settings-status]')?.textContent.includes('未配置')")
        user_click("model-settings-close")
        n=len(model_calls);send_chat("查看系统负载")
        visible("drawer-ai-settings");assert len(model_calls)==n
        mark("saved secret removal via settings; no additional model call")
        # New user-facing repair: genuinely refused local socket, explicit candidate,
        # cancel, then approved limited config write, independent readback, different
        # profile failed repair. No model invocation or actual SSH used.
        profiles.create(Profile(1,"repair-a","qa-repair-a",local_proxy_port=bad_port,auto_reconnect=False))
        profiles.create(Profile(1,"repair-b","qa-repair-b",local_proxy_port=good_port,auto_reconnect=False))
        user_click("desktop-refresh");visible("desktop-select-repair-a");user_click("desktop-select-repair-a")
        user_click("desktop-doctor");visible("doctor-panel")
        until("document.querySelectorAll('.doctor-check').length>=7")
        assert "LOCAL_PROXY_REFUSED" in text("doctor-panel") or "拒绝" in text("doctor-panel") or "异常" in text("doctor-panel")
        assert not real_local.check_tcp("127.0.0.1",bad_port).passed
        user_click("doctor-repair");visible("desktop-repair-dialog")
        user_click("repair-detect")
        until("!document.querySelector('[data-test=repair-action]').disabled")
        fill("repair-action","replace_local_proxy_port");fill("repair-port",bad_candidate_port)
        user_click("repair-prepare")
        until("!!document.querySelector('[data-test=repair-error]')")
        assert profiles.get("repair-a").local_proxy_port==bad_port
        assert not js("!!document.querySelector('[data-test=repair-confirm]')")
        fill("repair-port",good_port);user_click("repair-prepare");visible("repair-confirm")
        assert js("(()=>{const b=document.querySelector('[data-test=repair-confirm]'),c=document.querySelector('[data-test=repair-cancel]');return [b,c].every(e=>{const r=e.getBoundingClientRect();return !!e.closest('footer')&&r.top>=0&&r.bottom<=innerHeight&&r.height>0})})()")
        shot("08-repair-confirm.png")
        user_click("repair-cancel");until("!document.querySelector('[data-test=repair-confirm]')")
        until("document.querySelector('[data-test=repair-status]')?.textContent.includes('已取消')")
        assert profiles.get("repair-a").local_proxy_port==bad_port and manager.status("repair-a").state is SupervisorState.UNSUPERVISED
        mark("actual local TCP refusal, failed candidate no mutation, valid loopback candidate verified, repair cancellation no writes")
        fill("repair-port",good_port);user_click("repair-prepare");visible("repair-confirm")
        user_click("repair-confirm");visible("repair-status")
        end=time.monotonic()+10
        while manager.status("repair-a").state is not SupervisorState.READY and time.monotonic()<end:time.sleep(.1)
        assert manager.status("repair-a").state is SupervisorState.READY and profiles.get("repair-a").local_proxy_port==good_port
        user_click("repair-verify")
        until("document.querySelector('[data-test=repair-status]')?.textContent.includes('已核验')||document.querySelector('[data-test=repair-status]')?.textContent.includes('修复成功')")
        assert len(proxy_connect_count)>0
        assert "已连接" in text("repair-runtime-state") and "STARTING" not in text("repair-runtime-state")
        shot("09-repair-verified.png")
        mark("confirmed repair updates only allowed local port, separate seven-stage readback verifies synthetic success")
        user_click("repair-close")
        user_click("desktop-select-repair-b");user_click("desktop-repair");visible("desktop-repair-dialog")
        user_click("repair-detect");until("!document.querySelector('[data-test=repair-action]').disabled");fill("repair-action","retry_connection")
        user_click("repair-prepare");visible("repair-confirm")
        failure_profiles.add("repair-b");user_click("repair-confirm");visible("repair-status")
        end=time.monotonic()+10
        while manager.status("repair-b").state is not SupervisorState.FAILED and time.monotonic()<end:time.sleep(.1)
        assert manager.status("repair-b").state is SupervisorState.FAILED
        if js("!!document.querySelector('[data-test=repair-verify]')"):user_click("repair-verify")
        until("document.querySelector('[data-test=repair-status]')?.textContent.includes('失败')")
        assert manager.status("repair-a").state is SupervisorState.READY
        assert profiles.get("repair-a").local_proxy_port==good_port
        shot("10-repair-failed.png")
        mark("separate profile repair execution fails honestly; first profile stays verified and unchanged")
        user_click("repair-close");assert len(model_calls)==n
    except Exception as e:
        results["failure"]=type(e).__name__+": "+str(e)
        try:results["owned_window_button_trace"]=js('window.qaEvents || []')
        except Exception:pass
        import traceback
        traceback.print_exc()
        print("FAIL",results["failure"],flush=True)
        try:shot("failure.png")
        except Exception:pass
    finally:
        finished.set()
        w.destroy()

def create_window(*args,**kwargs):
    # Test-only bypass of modal close confirmation, never part of the production launcher.
    kwargs["confirm_close"]=False
    args=("Remote AI Bridge - synthetic QA",)+args[1:]
    w=orig_create(*args,**kwargs)
    def loaded():
        global seen
        if seen:return
        seen=True
        threading.Thread(target=lambda:smoke(w),daemon=True).start()
    w.events.loaded+=loaded
    return w
webview.create_window=create_window
try:
    _run_shell(server,webview)
    assert finished.is_set() and seen, "WebView never loaded or manually closed before completion"
except Exception as e:
    results["failure"]=results.get("failure",type(e).__name__+": "+str(e))
finally:
    ok=server.stop()
    results["shutdown_completed"]=ok
    results["worker_stopped"]=all(w.snapshot().state in (SupervisorState.STOPPED,SupervisorState.FAILED) for w in workers)
    proxy_stop.set();proxy_good.close();proxy_bad.close();proxy_bad_candidate.close();proxy_thread.join(timeout=2)
    results["local_proxy_fixture_ports"]=[bad_port,bad_candidate_port,good_port]
    results["local_proxy_connector_count"]=len(proxy_connect_count)
    results["synthetic_listener_ports"]=[w.listener_port for w in workers if hasattr(w,"listener_port")]
    results["synthetic_listener_ports_closed"]=bool(results["synthetic_listener_ports"])
    for port in results["synthetic_listener_ports"]:
        try:
            with socket.create_connection(("127.0.0.1",port),timeout=.2):
                results["synthetic_listener_ports_closed"]=False
        except OSError:pass
    results["port_closed"]=False
    try:
        with httpx.Client(trust_env=False,timeout=2) as h:h.get(server.origin+"/api/health")
    except httpx.TransportError:
        results["port_closed"]=True
    (qa/"result.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    print("RESULT",json.dumps(results,ensure_ascii=True),flush=True)
raise SystemExit(1 if "failure" in results or not all(results[k] for k in ("shutdown_completed","worker_stopped","port_closed","synthetic_listener_ports_closed")) else 0)