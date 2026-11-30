"""Recovery evidence never becomes replay permission or an extended deadline."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT=Path(__file__).resolve().parents[2]/'research/expansion-20261113/run_native_seaborn_crash_control.py'


def control():
    if not SCRIPT.is_file():raise unittest.SkipTest('Private research controller not in public snapshot')
    spec=importlib.util.spec_from_file_location('seaborn_native_crash_control',SCRIPT)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


class SeabornGraphCrashTests(unittest.TestCase):
    def test_unknown_is_not_retried_or_reopened(self):
        module=control()
        with patch.object(module,'recover_seaborn',return_value={'status':'UNKNOWN','cleanup_complete':False,'restart_permitted':False}):
            result=module.recover_after_parent_exit(Path('unused'),timeout_seconds=1)
        self.assertEqual([x['status'] for x in result['recovery_observations']],['UNKNOWN'])
        self.assertIsNone(result['second_recovery']);self.assertFalse(result['recovery']['restart_permitted'])

    def test_nonfinite_recovery_horizon_and_unqualified_root_refuse_before_rpc(self):
        module=control()
        with patch.object(module,'recover_seaborn',side_effect=AssertionError('no recovery')):
            for timeout in (None,True,float('nan'),float('inf'),0,-1,31):
                with self.subTest(timeout=timeout),self.assertRaises(ValueError):
                    module.recover_after_parent_exit(Path('unused'),timeout_seconds=timeout)
        with tempfile.TemporaryDirectory() as temporary,patch.object(module.ownership,'command',side_effect=AssertionError('no unqualified RPC')):
            self.assertIsNone(module.eligible(Path(temporary)))
