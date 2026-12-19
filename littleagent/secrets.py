"""Хранилище ключей API.

На Windows — Windows Credential Manager (через ctypes, без внешних пакетов).
На других ОС (разработка/тесты) — только память процесса: на диск ключи не пишутся.
"""
from __future__ import annotations

import logging
import sys
import threading

from .logsetup import register_secret

log = logging.getLogger("littleagent.secrets")
_PREFIX = "LittleAgent/"


class MemoryBackend:
    persistent = False

    def __init__(self) -> None:
        self._d: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self._d.get(name)

    def set(self, name: str, value: str) -> None:
        self._d[name] = value

    def delete(self, name: str) -> None:
        self._d.pop(name, None)


class WindowsCredentialBackend:
    """Credential Manager: CredReadW / CredWriteW / CredDeleteW (тип GENERIC, хранение LOCAL_MACHINE)."""

    persistent = True

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ct = ctypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
            ]

        self._CRED = CREDENTIAL
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
        adv.CredReadW.restype = wintypes.BOOL
        adv.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
        adv.CredWriteW.restype = wintypes.BOOL
        adv.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        adv.CredDeleteW.restype = wintypes.BOOL
        adv.CredFree.argtypes = [ctypes.c_void_p]
        self._adv = adv

    def get(self, name: str) -> str | None:
        ct = self._ct
        p = ct.POINTER(self._CRED)()
        if not self._adv.CredReadW(_PREFIX + name, 1, 0, ct.byref(p)):
            return None
        try:
            cred = p.contents
            raw = ct.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
            return raw.decode("utf-16-le")
        finally:
            self._adv.CredFree(p)

    def set(self, name: str, value: str) -> None:
        ct = self._ct
        blob = value.encode("utf-16-le")
        if len(blob) > 2560:
            raise ValueError("Ключ слишком длинный для хранилища учётных данных Windows (максимум 1280 символов).")
        buf = (ct.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = self._CRED()
        cred.Type = 1
        cred.TargetName = _PREFIX + name
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ct.cast(buf, ct.POINTER(ct.c_ubyte))
        cred.Persist = 2
        cred.UserName = "LittleAgent"
        if not self._adv.CredWriteW(ct.byref(cred), 0):
            raise OSError(f"Не удалось сохранить ключ в Windows Credential Manager (код {ct.get_last_error()}).")

    def delete(self, name: str) -> None:
        self._adv.CredDeleteW(_PREFIX + name, 1, 0)


class SecretStore:
    def __init__(self, backend=None) -> None:
        if backend is None:
            backend = self._default_backend()
        self.backend = backend
        self._lock = threading.Lock()

    @staticmethod
    def _default_backend():
        if sys.platform == "win32":
            try:
                return WindowsCredentialBackend()
            except Exception:  # noqa: BLE001
                log.exception("Credential Manager недоступен, ключи будут храниться только в памяти")
        return MemoryBackend()

    def get(self, name: str) -> str:
        with self._lock:
            value = self.backend.get(name) or ""
        register_secret(value)
        return value

    def set(self, name: str, value: str) -> None:
        with self._lock:
            if value:
                self.backend.set(name, value)
                register_secret(value)
            else:
                self.backend.delete(name)

    def delete(self, name: str) -> None:
        with self._lock:
            self.backend.delete(name)
