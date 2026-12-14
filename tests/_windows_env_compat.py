"""Windows test-harness compatibility for empty inherited GIT_CONFIG_VALUE_n vars.

CPython's ``unittest.mock.patch.dict(os.environ, ...)`` restores removed keys
through ``os.environ.__setitem__`` -> ``os.putenv(key, "")``, which on Windows
calls CRT ``_wputenv("KEY=")`` and *deletes* the variable from the native
process environment block instead of preserving an empty string.  When a host
inherits an empty ``GIT_CONFIG_VALUE_<n>`` (valid for Git config overrides),
subsequent ``git`` subprocesses fail with exit code 128.

This test-only helper preserves empty values strictly for numeric
``GIT_CONFIG_VALUE_<n>`` keys that were already present and empty in the native
Windows environment block at startup, and synchronizes explicit ``unsetenv`` via
``SetEnvironmentVariableW(key, None)``, without altering production code, host
Git config, or non-empty/ordinary variables.
"""
from __future__ import annotations

import ctypes
import os
import re
from collections.abc import Iterable

_GIT_CONFIG_VALUE_RE = re.compile(r"^GIT_CONFIG_VALUE_[0-9]+$", re.ASCII)
_INSTALLED = False


def _kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetEnvironmentVariableW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_uint32,
    ]
    k32.GetEnvironmentVariableW.restype = ctypes.c_uint32
    k32.SetEnvironmentVariableW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    k32.SetEnvironmentVariableW.restype = ctypes.c_int
    return k32


def _native_is_present_and_empty(name: str) -> bool:
    if os.name != "nt":
        return False
    k32 = _kernel32()
    buf = ctypes.create_unicode_buffer(2)
    ctypes.set_last_error(0)
    length = k32.GetEnvironmentVariableW(name, buf, len(buf))
    err = ctypes.get_last_error()
    return length == 0 and err == 0


def _native_set(name: str, value: str | None) -> bool:
    if os.name != "nt":
        return False
    return bool(_kernel32().SetEnvironmentVariableW(name, value))


def find_empty_git_config_value_keys(
    environ: dict[str, str] | os._Environ[str] | None = None,
) -> frozenset[str]:
    source = os.environ if environ is None else environ
    found = set()
    for key, value in list(source.items()):
        if value == "" and _GIT_CONFIG_VALUE_RE.fullmatch(key):
            if environ is not None or _native_is_present_and_empty(key):
                found.add(key)
    return frozenset(found)


def wrap_env_hooks(original_putenv, original_unsetenv, tracked_keys: Iterable[str]):
    """Wrap os.putenv / os.unsetenv to preserve empty tracked Git config values."""
    tracked = frozenset(
        k.upper() for k in tracked_keys if _GIT_CONFIG_VALUE_RE.fullmatch(k)
    )

    def _compat_putenv(key: str, value: str) -> None:
        if value == "" and key.upper() in tracked and os.name == "nt":
            if _native_set(key, ""):
                return
        original_putenv(key, value)

    def _compat_unsetenv(key: str) -> None:
        original_unsetenv(key)
        if key.upper() in tracked and os.name == "nt":
            _native_set(key, None)

    return _compat_putenv, _compat_unsetenv


def install() -> frozenset[str]:
    """Install the startup empty-Git-env safeguard once on Windows."""
    global _INSTALLED
    if os.name != "nt" or _INSTALLED:
        return frozenset()
    tracked = find_empty_git_config_value_keys()
    if not tracked:
        _INSTALLED = True
        return frozenset()
    os.putenv, os.unsetenv = wrap_env_hooks(os.putenv, os.unsetenv, tracked)
    _INSTALLED = True
    return tracked
