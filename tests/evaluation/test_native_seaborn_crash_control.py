"""Independent recovery waits for lock release, never UNKNOWN replay."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


class SeabornCrashControllerTests(unittest.TestCase):
    def control(self):
        path=Path(__file__).resolve().parents[2]/'research/expansion-20261113/run_core_seaborn_crash_control.py'
        if not path.is_file():self.skipTest('Private research controller absent from code-only snapshot')
        spec=importlib.util.spec_from_file_location('seaborn_crash',path)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

    def test_unknown_is_not_retried_or_reopened(self):
        module=self.control()
        with patch.object(module,'recover_seaborn',return_value={'status':'UNKNOWN','restart_permitted':False}):
            result=module.recover_after_parent_exit(Path('unused'),timeout_seconds=1)
        self.assertEqual(len(result['recovery_observations']),1)
        self.assertIsNone(result['second_recovery'])

    def test_lock_release_wait_and_idempotence_share_one_horizon(self):
        module=self.control();clock=[100.0];calls=[]
        def recover(path,*,timeout_seconds):
            calls.append(timeout_seconds)
            return {'status':'OWNER_ACTIVE' if len(calls)==1 else 'CLEANED','restart_permitted':False}
        with patch.object(module,'recover_seaborn',side_effect=recover),\
                patch.object(module.time,'monotonic',side_effect=lambda:clock[0]),\
                patch.object(module.time,'sleep',side_effect=lambda seconds:clock.__setitem__(0,clock[0]+seconds)):
            result=module.recover_after_parent_exit(Path('unused'),timeout_seconds=1)
        self.assertEqual([x['status'] for x in result['recovery_observations']],['OWNER_ACTIVE','CLEANED'])
        self.assertEqual(result['second_recovery']['status'],'CLEANED')
        self.assertTrue(all(0<x<=1 for x in calls));self.assertLess(calls[-1],calls[0])

    def test_unbounded_horizon_is_rejected(self):
        module=self.control()
        with patch.object(module,'recover_seaborn',side_effect=AssertionError('must refuse before recovery')):
            for value in (None,True,float('inf'),float('nan'),0,31):
                with self.subTest(value=value),self.assertRaises(ValueError):
                    module.recover_after_parent_exit(Path('unused'),timeout_seconds=value)

    def test_public_child_requests_actual_interpreter_hard_exit_before_go(self):
        module=self.control()
        if not (module.ROOT/'.research-cache/sb-f2ad8d8220b3/b').is_dir():
            self.skipTest('Pinned source absent; simulated entry cannot replace actual controls')
        class ExpectedHardExit(BaseException):pass
        cid='a'*64
        facts='Uid: 65534 65534 65534 65534\nGid: 65534 65534 65534 65534\nGroups: 65534\nNoNewPrivs: 1\n'
        facts+=''.join(name+': 0\n' for name in ('CapInh','CapPrm','CapEff','CapBnd','CapAmb'))
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve()
            (root/'hard-exit.request.json').write_text(json.dumps({'cid':cid,'host_pid':os.getpid()}))
            def observe(*args,**kwargs):
                module.owner.command('exec',cid,'/bin/cat','/proc/1/status',timeout=1)
                raise AssertionError('must hard-exit before GO')
            with patch.object(module.owner,'command',return_value=subprocess.CompletedProcess([],0,facts.encode(),b'')),\
                    patch.object(module.container,'observe',side_effect=observe),\
                    patch.object(module.os,'_exit',side_effect=ExpectedHardExit()):
                with self.assertRaises(ExpectedHardExit):module.child(root)
            paused=json.loads((root/'pause.json').read_bytes())
            self.assertEqual(paused['host_pid'],os.getpid());self.assertEqual(paused['cid'],cid)
            self.assertFalse((root/'child-result.json').exists())
