import os,sys,ipaddress
from pathlib import Path
root=Path(__file__).parent
os.chdir(root);sys.path.insert(0,str(root))
# Deny any externally addressed actual socket or SSH/network tooling. Tests use mocks.
def audit(event,args):
 if event=='socket.getaddrinfo':
  h=args[0]
  if h not in (None,'localhost','127.0.0.1','::1'):
   try:ok=ipaddress.ip_address(h).is_loopback
   except (ValueError,TypeError):ok=False
   if not ok:raise RuntimeError('QA blocked non-loopback DNS')
 if event=='socket.connect':
  addr=args[1]
  if isinstance(addr,tuple):
   h=addr[0]
   if h!='localhost':
    try:ok=ipaddress.ip_address(h).is_loopback
    except ValueError:ok=False
    if not ok:raise RuntimeError('QA blocked non-loopback socket')
 if event=='subprocess.Popen':
  executable=str(args[0]).replace('\\','/').split('/')[-1].lower()
  if executable in ('ssh','ssh.exe','scp','scp.exe','sftp','sftp.exe','curl','curl.exe','wget','wget.exe','plink','plink.exe'):
   raise RuntimeError('QA blocked external network subprocess')
sys.addaudithook(audit)
import pytest
raise SystemExit(pytest.main(['-p','no:cacheprovider','-q','--tb=short','--disable-warnings','-o','addopts=']+(sys.argv[1:] or ['tests'])))
