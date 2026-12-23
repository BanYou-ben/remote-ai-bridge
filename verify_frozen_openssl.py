"""Post-build fix for Windows packaging: match Python's actually loaded OpenSSL DLL pair.

PyInstaller collected libssl from the conda Python environment but libcrypto
from another runtime directory. Only operates on this project's output.
"""
from pathlib import Path
import ctypes
import hashlib
import shutil
import ssl
import _ssl
import sys
import pefile

root=Path(__file__).resolve().parent
portable=Path(sys.argv[1]).resolve(strict=True)
assert portable.is_relative_to(root) and portable.name=="RemoteAIBridge"
target=portable/"_internal"
assert target.is_dir() and (portable/"RemoteAIBridge.exe").is_file()

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def loaded_library(name):
    k=ctypes.windll.kernel32
    k.GetModuleHandleW.argtypes=[ctypes.c_wchar_p]
    k.GetModuleHandleW.restype=ctypes.c_void_p
    k.GetModuleFileNameW.argtypes=[ctypes.c_void_p,ctypes.c_wchar_p,ctypes.c_uint32]
    k.GetModuleFileNameW.restype=ctypes.c_uint32
    handle=k.GetModuleHandleW(name)
    if not handle:
        raise RuntimeError(f"Python OpenSSL library not loaded: {name}")
    buf=ctypes.create_unicode_buffer(4096)
    length=k.GetModuleFileNameW(handle,buf,len(buf))
    if not length or length>=len(buf):
        raise RuntimeError("Cannot resolve loaded OpenSSL library")
    source=Path(buf.value).resolve(strict=True)
    assert source.name.lower()==name.lower() and source.is_relative_to(Path(sys.base_prefix).resolve())
    return source

def check_symbols(binary, dependency, library):
    required={imp.name for item in pefile.PE(str(binary)).DIRECTORY_ENTRY_IMPORT
              if item.dll.lower()==dependency.encode().lower()
              for imp in item.imports if imp.name}
    exports={entry.name for entry in pefile.PE(str(library)).DIRECTORY_ENTRY_EXPORT.symbols if entry.name}
    missing=required-exports
    if missing:
        raise RuntimeError(f"OpenSSL symbols missing: {sorted(x.decode() for x in missing)}")
    print(binary.name,dependency,"required",len(required),"all found")

assert sha(target/"_ssl.pyd")==sha(Path(_ssl.__file__)), "Packaged Python ssl extension differs from build interpreter"
names=("libssl-3-x64.dll","libcrypto-3-x64.dll")
sources={name:loaded_library(name) for name in names}
assert len({source.parent for source in sources.values()})==1, "Mixed OpenSSL directories in build interpreter"
print("Build interpreter OpenSSL:",ssl.OPENSSL_VERSION)
for name,source in sources.items():
    dest=target/name
    assert dest.is_file(),name
    if sha(dest)!=sha(source):
        print("Replace mismatched packaged DLL",name,sha(dest),"->",sha(source))
        shutil.copy2(source,dest)
    assert sha(dest)==sha(source),name
for name in names:
    check_symbols(target/"_ssl.pyd",name,target/name)
check_symbols(target/names[0],names[1],target/names[1])
print("Coherent OpenSSL DLL pair verified.")