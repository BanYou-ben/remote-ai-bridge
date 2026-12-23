import subprocess
import sys
from unittest.mock import patch

from app.cli import redact
from app.infrastructure.process_runner import ProcessRunner


def test_run_uses_argument_array_no_shell_and_captures_output():
    completed = subprocess.CompletedProcess(["ssh.exe", "-G", "host"], 0, "hostname host\n", "warning\n")
    with patch("app.infrastructure.process_runner._run_owned", return_value=completed) as run:
        result = ProcessRunner().run(["ssh.exe", "-G", "host"], timeout=4)

    assert result.ok
    assert result.stdout == "hostname host\n"
    assert result.stderr == "warning\n"
    assert run.call_args.kwargs["shell"] is False
    assert run.call_args.kwargs["timeout"] == 4
    assert run.call_args.args[0] == ("ssh.exe", "-G", "host")


def test_timeout_is_normalized():
    with patch(
        "app.infrastructure.process_runner._run_owned",
        side_effect=subprocess.TimeoutExpired(["ssh.exe"], 1, output=b"partial", stderr=b"late"),
    ):
        result = ProcessRunner().run(["ssh.exe"], timeout=1)
    assert result.timed_out
    assert result.error_code == "PROCESS_TIMEOUT"
    assert result.stdout == "partial"
    assert result.stderr == "late"


def test_missing_executable_is_normalized():
    with patch("app.infrastructure.process_runner._run_owned", side_effect=FileNotFoundError("missing")):
        result = ProcessRunner().run(["missing.exe"], timeout=1)
    assert result.error_code == "EXECUTABLE_NOT_FOUND"
    assert result.exit_code is None


def test_console_redaction_covers_common_secret_shapes():
    value = (
        "Authorization: Bearer abc.def api_key=secret http://user:password@proxy\n"
        "Cookie: session=hidden\n-----BEGIN PRIVATE KEY-----\nkey material\n-----END PRIVATE KEY-----"
    )
    output = redact(value)
    assert "abc.def" not in output
    assert "secret" not in output
    assert "password" not in output
    assert "session=hidden" not in output
    assert "key material" not in output
    assert output.count("[REDACTED]") >= 5


def test_managed_process_captures_output_without_pipe_deadlock():
    runner = ProcessRunner()
    process = runner.start_managed(
        [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"]
    )
    result = process.collect_after_exit(timeout=5)
    assert result.exit_code == 0
    assert result.stdout.strip() == "out"
    assert result.stderr.strip() == "err"


def test_process_runner_windows_creation_flags_keep_noninteractive_group():
    import os
    from app.infrastructure.process_runner import _creation_flags
    if os.name == 'nt':
        assert _creation_flags() == subprocess.CREATE_NO_WINDOW
        assert _creation_flags(managed=True) == (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        assert _creation_flags() == _creation_flags(managed=True) == 0


def test_real_windows_console_child_no_window_and_eof():
    import os,json,pytest
    if os.name != 'nt':pytest.skip('Windows-specific native console validation')
    cmd=[sys._base_executable,'-c',"import ctypes,sys,json; k=ctypes.windll.kernel32; k.GetConsoleWindow.restype=ctypes.c_void_p; h=k.GetConsoleWindow(); print(json.dumps({'console':bool(h),'visible':bool(h and ctypes.windll.user32.IsWindowVisible(h)), 'stdin_eof':sys.stdin.read()==''})); print('stderr-fixture',file=sys.stderr)"]
    result=ProcessRunner().run(cmd,timeout=5)
    assert result.ok and json.loads(result.stdout)=={'console':False,'visible':False,'stdin_eof':True}
    assert result.stderr.strip()=='stderr-fixture'


def test_real_windows_managed_console_child_no_window_and_clean_stop():
    import os,json,pytest,time
    if os.name != 'nt':pytest.skip('Windows-specific native console validation')
    cmd=[sys._base_executable,'-u','-c',"import ctypes,sys,json,time,os; k=ctypes.windll.kernel32; k.GetConsoleWindow.restype=ctypes.c_void_p; h=k.GetConsoleWindow(); print(json.dumps({'console':bool(h),'visible':bool(h and ctypes.windll.user32.IsWindowVisible(h)), 'stdin_eof':sys.stdin.read()=='','pid':os.getpid()}),flush=True); time.sleep(30)"]
    p=ProcessRunner().start_managed(cmd)
    try:
        time.sleep(.5)
        assert p.poll() is None
    finally:
        result=p.stop(5)
    assert p.poll() is not None and json.loads(result.stdout)=={'console':False,'visible':False,'stdin_eof':True,'pid':p.pid}

def test_windows_job_releases_owned_listener_on_abrupt_parent_exit(tmp_path):
    import os,json,socket,time,pytest
    from app.infrastructure.process_identity import ProcessInspector
    if os.name!='nt':pytest.skip('Windows Job Object actual lifecycle')
    ready=tmp_path/'owned-listener.json'; release=tmp_path/'parent-exit.signal'
    child_code="import json,os,socket,time,sys; s=socket.socket(); s.bind(('127.0.0.1',0)); s.listen(); open(sys.argv[1],'w').write(json.dumps({'pid':os.getpid(),'port':s.getsockname()[1]})); time.sleep(20)"
    parent_code="""import os,sys,time,json
from pathlib import Path
from app.infrastructure.process_runner import ProcessRunner,ManagedProcess
p=ProcessRunner().start_managed([sys.argv[1],'-c',sys.argv[2],sys.argv[3]])
assert isinstance(p,ManagedProcess)
ready=Path(sys.argv[3]);release=Path(sys.argv[4]);deadline=time.monotonic()+10
while not (ready.exists() and release.exists()) and time.monotonic()<deadline:time.sleep(.02)
assert json.loads(ready.read_text())['pid']==p.pid
os._exit(0) # bypass Python destructors: kernel must close job handle
"""
    parent=subprocess.Popen([sys._base_executable,'-c',parent_code,sys._base_executable,child_code,str(ready),str(release)],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline=time.monotonic()+8;info=None
        while time.monotonic()<deadline:
            if ready.exists():
                try:info=json.loads(ready.read_text());break
                except (ValueError,OSError):pass
            time.sleep(.03)
        assert info is not None and parent.poll() is None
        child_ident=ProcessInspector().get_identity(info['pid']);assert child_ident is not None
        with socket.create_connection(('127.0.0.1',info['port']),timeout=2):pass
        release.write_text('exit',encoding='ascii')
        out,err=parent.communicate(timeout=6);assert parent.returncode==0,err
        deadline=time.monotonic()+5
        while time.monotonic()<deadline and ProcessInspector().get_identity(info['pid'])==child_ident:time.sleep(.05)
        assert ProcessInspector().get_identity(info['pid'])!=child_ident
        with pytest.raises(OSError):socket.create_connection(('127.0.0.1',info['port']),timeout=.3)
    finally:
        if parent.poll() is None:parent.kill();parent.wait(timeout=5)