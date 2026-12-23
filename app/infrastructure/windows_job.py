"""Kill-on-close containment for only processes created by our runner."""
from __future__ import annotations
import ctypes
from ctypes import wintypes
import os


class _BasicLimit(ctypes.Structure):
    _fields_ = [('PerProcessUserTimeLimit',ctypes.c_longlong),('PerJobUserTimeLimit',ctypes.c_longlong),('LimitFlags',wintypes.DWORD),('MinimumWorkingSetSize',ctypes.c_size_t),('MaximumWorkingSetSize',ctypes.c_size_t),('ActiveProcessLimit',wintypes.DWORD),('Affinity',ctypes.c_size_t),('PriorityClass',wintypes.DWORD),('SchedulingClass',wintypes.DWORD)]

class _IOCounters(ctypes.Structure):
    _fields_ = [(name,ctypes.c_ulonglong) for name in ('ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]

class _ExtendedLimit(ctypes.Structure):
    _fields_ = [('BasicLimitInformation',_BasicLimit),('IoInfo',_IOCounters),('ProcessMemoryLimit',ctypes.c_size_t),('JobMemoryLimit',ctypes.c_size_t),('PeakProcessMemoryUsed',ctypes.c_size_t),('PeakJobMemoryUsed',ctypes.c_size_t)]

class WindowsChildJob:
    def __init__(self, process):
        self.handle=None
        if os.name!='nt':return
        k=ctypes.WinDLL('kernel32',use_last_error=True)
        k.CreateJobObjectW.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR];k.CreateJobObjectW.restype=wintypes.HANDLE
        k.SetInformationJobObject.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD];k.SetInformationJobObject.restype=wintypes.BOOL
        k.AssignProcessToJobObject.argtypes=[wintypes.HANDLE,wintypes.HANDLE];k.AssignProcessToJobObject.restype=wintypes.BOOL
        k.CloseHandle.argtypes=[wintypes.HANDLE];k.CloseHandle.restype=wintypes.BOOL
        self._kernel=k
        h=k.CreateJobObjectW(None,None) # unnamed, non-inheritable; no other process owns this handle
        if not h:raise ctypes.WinError(ctypes.get_last_error())
        self.handle=h
        try:
            info=_ExtendedLimit();info.BasicLimitInformation.LimitFlags=0x2000 # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k.SetInformationJobObject(h,9,ctypes.byref(info),ctypes.sizeof(info)):
                raise ctypes.WinError(ctypes.get_last_error())
            # The handle is obtained from our freshly-created Popen, never from an external PID.
            if not k.AssignProcessToJobObject(h,wintypes.HANDLE(int(process._handle))):
                if process.poll() is None:raise ctypes.WinError(ctypes.get_last_error())
                self.close() # A short-lived command may exit before assignment; nothing active to own.
        except BaseException:
            self.close();raise
    def close(self):
        handle=self.handle;self.handle=None
        if handle:self._kernel.CloseHandle(handle)
    def __del__(self):
        try:self.close()
        except Exception:pass