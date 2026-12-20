"""Start LiteLLM with a Windows-safe os.kill(pid, 0) check."""

from __future__ import annotations

import ctypes
import os
import sys

_REAL_KILL = os.kill
_STILL_ACTIVE = 259


def _pid_alive(pid: int) -> bool:
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == _STILL_ACTIVE
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _kill(pid: int, sig: int) -> None:
    if sys.platform == "win32" and int(sig) == 0:
        if not _pid_alive(int(pid)):
            raise ProcessLookupError(pid)
        return None
    return _REAL_KILL(pid, sig)


if sys.platform == "win32":
    os.kill = _kill  # type: ignore[assignment]

from litellm_cli.main import proxy_server

if __name__ == "__main__":
    proxy_server()
