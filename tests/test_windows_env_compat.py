"""Tests for Windows empty GIT_CONFIG_VALUE_n environment restoration safety."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

from tests._windows_env_compat import find_empty_git_config_value_keys, wrap_env_hooks


class WindowsEnvCompatTests(unittest.TestCase):
    def test_identifies_only_empty_numeric_git_config_value_keys(self):
        sample = {
            "GIT_CONFIG_VALUE_0": "",
            "GIT_CONFIG_VALUE_12": "",
            "GIT_CONFIG_VALUE_1": "non-empty",
            "GIT_CONFIG_VALUE_A": "",
            "GIT_CONFIG_KEY_0": "user.name",
            "OTHER_EMPTY": "",
        }
        self.assertEqual(
            find_empty_git_config_value_keys(sample),
            frozenset({"GIT_CONFIG_VALUE_0", "GIT_CONFIG_VALUE_12"}),
        )

    @unittest.skipUnless(os.name == "nt", "Windows native environment block check")
    def test_patch_dict_preserves_empty_git_config_value_for_subprocesses(self):
        probe = (
            "import ctypes, json, os, subprocess, sys\n"
            "from unittest.mock import patch\n"
            "from tests._windows_env_compat import wrap_env_hooks\n"
            "k32 = ctypes.WinDLL('kernel32', use_last_error=True)\n"
            "k32.SetEnvironmentVariableW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]\n"
            "k32.SetEnvironmentVariableW.restype = ctypes.c_int\n"
            "assert k32.SetEnvironmentVariableW('GIT_CONFIG_VALUE_99', '')\n"
            "os.environ._data['GIT_CONFIG_VALUE_99'] = ''\n"
            "os.putenv, os.unsetenv = wrap_env_hooks(os.putenv, os.unsetenv, ['GIT_CONFIG_VALUE_99'])\n"
            "with patch.dict(os.environ, {'OTHER_VAR': '1'}, clear=True):\n"
            "    pass\n"
            "child = subprocess.run(\n"
            "    [sys.executable, '-c', \"import json, os; print(json.dumps({'present': 'GIT_CONFIG_VALUE_99' in os.environ, 'value': os.environ.get('GIT_CONFIG_VALUE_99')}))\"],\n"
            "    capture_output=True, text=True, check=True,\n"
            ")\n"
            "after_restore = json.loads(child.stdout)\n"
            "os.environ['GIT_CONFIG_VALUE_99'] = 'explicit'\n"
            "child_nonempty = subprocess.run(\n"
            "    [sys.executable, '-c', \"import json, os; print(json.dumps({'value': os.environ.get('GIT_CONFIG_VALUE_99')}))\"],\n"
            "    capture_output=True, text=True, check=True,\n"
            ")\n"
            "after_nonempty = json.loads(child_nonempty.stdout)\n"
            "del os.environ['GIT_CONFIG_VALUE_99']\n"
            "child2 = subprocess.run(\n"
            "    [sys.executable, '-c', \"import json, os; print(json.dumps({'present': 'GIT_CONFIG_VALUE_99' in os.environ}))\"],\n"
            "    capture_output=True, text=True, check=True,\n"
            ")\n"
            "after_delete = json.loads(child2.stdout)\n"
            "print(json.dumps({'after_restore': after_restore, 'after_nonempty': after_nonempty, 'after_delete': after_delete}))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["after_restore"], {"present": True, "value": ""})
        self.assertEqual(payload["after_nonempty"], {"value": "explicit"})
        self.assertEqual(payload["after_delete"], {"present": False})

    def test_wrap_env_hooks_delegates_non_empty_and_ordinary_keys(self):
        put_calls: list[tuple[str, str]] = []
        unset_calls: list[str] = []

        wrapped_put, wrapped_unset = wrap_env_hooks(
            lambda k, v: put_calls.append((k, v)),
            lambda k: unset_calls.append(k),
            ["GIT_CONFIG_VALUE_0"],
        )
        wrapped_put("GIT_CONFIG_VALUE_0", "abc")
        wrapped_put("UNRELATED_KEY", "")
        wrapped_unset("UNRELATED_KEY")
        self.assertEqual(
            put_calls,
            [("GIT_CONFIG_VALUE_0", "abc"), ("UNRELATED_KEY", "")],
        )
        self.assertEqual(unset_calls, ["UNRELATED_KEY"])


if __name__ == "__main__":
    unittest.main()
