"""Verify frozen PyInstaller bytecode is the current source, not stale analysis."""
from pathlib import Path
import hashlib,marshal,sys,types
from PyInstaller.archive.readers import CArchiveReader
root=Path(__file__).resolve().parent
portable=Path(sys.argv[1]).resolve(strict=True)
assert portable.is_relative_to(root) and portable.name=="RemoteAIBridge"
exe=portable/"RemoteAIBridge.exe"
archive=CArchiveReader(str(exe))
pyz=archive.open_embedded_archive(next(k for k in archive.toc if k.endswith(".pyz")))

def normalized(c):
    # PyInstaller may strip/relocate co_filename; compare semantic bytecode,
    # names, nesting, line positions and all other executable constants.
    if not isinstance(c,types.CodeType):return c
    return (c.co_argcount,c.co_posonlyargcount,c.co_kwonlyargcount,c.co_nlocals,
            c.co_stacksize,c.co_flags,c.co_firstlineno,c.co_code,c.co_names,
            c.co_varnames,c.co_freevars,c.co_cellvars,c.co_name,
            tuple(normalized(v) for v in c.co_consts))

modules=(
 "app.desktop","app.api.app","app.api.routes","app.api.schemas","app.api.errors","app.infrastructure.ai.key_store","app.services.ai.settings_service","app.infrastructure.process_runner","app.infrastructure.profile_store","app.infrastructure.windows_job","app.services.runtime_manager","app.services.profile_service",
 "app.services.ai.diagnosis","app.services.agent.langchain_runtime",
 "app.services.agent.web_diagnostics","app.services.agent.general_chat","app.services.agent.agent_contract","app.services.agent.run_control","app.services.agent.agent_runner","app.services.agent.langchain_tool_bridge","app.services.authorized_connect","app.services.authorized_repair","app.services.tunnel_supervisor",
)
for name in modules:
    rel=name.replace(".","/")+".py"
    expected=compile((root/rel).read_text(encoding="utf-8"),rel,"exec",optimize=0)
    actual=pyz.extract(name)
    if normalized(actual)!=normalized(expected):
        raise RuntimeError(f"Frozen stale module: {name}")
    print("Current frozen code verified:",name)
src=root/"web/dist"
dst=portable/"_internal/web/dist"
def hashes(p):
    return {f.relative_to(p).as_posix():hashlib.sha256(f.read_bytes()).hexdigest()
            for f in p.rglob("*") if f.is_file()}
assert hashes(src)==hashes(dst) and hashes(src),"Frozen Vue assets mismatch"
print("Current frozen Vue assets verified:",len(hashes(src)))