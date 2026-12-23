"""DeepSeek credential storage: Windows user-scoped DPAPI only."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import tempfile
import threading


class CredentialStoreError(RuntimeError):
    pass


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(value: bytes, *, encrypt: bool) -> bytes:
    if os.name != "nt":
        raise CredentialStoreError("Windows credential protection is unavailable")
    if not value:
        raise CredentialStoreError("empty credential payload")
    # CryptProtectData defaults to the logged-in user's context. Never set
    # CRYPTPROTECT_LOCAL_MACHINE; do not prompt or write DPAPI audit entries.
    # See Microsoft Win32 DPAPI documentation for DATA_BLOB and LocalFree.
    try:
        crypt = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        function = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
        function.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_wchar_p if encrypt else ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
            wintypes.DWORD, ctypes.POINTER(_DataBlob),
        ]
        function.restype = wintypes.BOOL
        source = ctypes.create_string_buffer(value, len(value))
        incoming = _DataBlob(len(value), ctypes.cast(source, ctypes.POINTER(ctypes.c_ubyte)))
        outgoing = _DataBlob()
        try:
            if not function(ctypes.byref(incoming), None, None, None, None, 0x1, ctypes.byref(outgoing)):
                raise CredentialStoreError("Windows credential protection failed")
            if not outgoing.cbData or not outgoing.pbData:
                raise CredentialStoreError("Windows credential protection returned no data")
            return ctypes.string_at(outgoing.pbData, outgoing.cbData)
        finally:
            ctypes.memset(source, 0, len(value))
            if outgoing.pbData:
                ctypes.memset(outgoing.pbData, 0, outgoing.cbData)
                kernel.LocalFree(ctypes.cast(outgoing.pbData, ctypes.c_void_p))
    except (OSError, AttributeError, TypeError, ValueError):
        raise CredentialStoreError("Windows credential protection failed") from None


def protect(value: bytes) -> bytes:
    return _dpapi(value, encrypt=True)


def unprotect(value: bytes) -> bytes:
    return _dpapi(value, encrypt=False)


_lock = threading.RLock()
MAX_BLOB_BYTES = 64 * 1024


def valid_api_key(value: str) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 512 and all(
        c.isascii() and c.isprintable() and not c.isspace() for c in value
    )


class DeepSeekKeyStore:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.path = self.root / "deepseek-key.dpapi"

    def _check_path(self):
        if self.path.is_symlink() or self.path.resolve() != self.path:
            raise CredentialStoreError("unsafe credential storage path")

    def save(self, value: str) -> None:
        if not valid_api_key(value):
            raise CredentialStoreError("invalid API key")
        with _lock:
            self._check_path()
            blob = protect(value.encode("utf-8"))
            if not blob or len(blob) > MAX_BLOB_BYTES or blob == value.encode("utf-8"):
                raise CredentialStoreError("invalid protected credential blob")
            temp_name = None
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile("wb", dir=self.root, prefix=".deepseek-key-", delete=False) as handle:
                    temp_name = handle.name
                    handle.write(blob)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_name, self.path)
            except OSError:
                raise CredentialStoreError("credential storage unavailable") from None
            finally:
                if temp_name is not None:
                    try:
                        Path(temp_name).unlink(missing_ok=True)
                    except OSError:
                        pass

    def load(self) -> str | None:
        with _lock:
            self._check_path()
            try:
                with self.path.open("rb") as handle:
                    blob = handle.read(MAX_BLOB_BYTES + 1)
            except FileNotFoundError:
                return None
            except OSError:
                raise CredentialStoreError("credential storage unavailable") from None
            if not blob or len(blob) > MAX_BLOB_BYTES:
                raise CredentialStoreError("invalid protected credential blob")
            try:
                value = unprotect(blob).decode("utf-8")
            except (UnicodeError, OSError):
                raise CredentialStoreError("credential protection unavailable") from None
            if not valid_api_key(value):
                raise CredentialStoreError("invalid protected credential")
            return value

    def configured(self) -> bool:
        try:
            return self.load() is not None
        except CredentialStoreError:
            return False

    def clear(self) -> None:
        with _lock:
            self._check_path()
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                raise CredentialStoreError("credential storage unavailable") from None
