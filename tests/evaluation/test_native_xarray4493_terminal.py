"""Deterministic terminal-resource contracts; no Docker or native task execution."""
import json
from pathlib import Path
import tempfile
import time
import subprocess
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation.native_nontls_profile import XARRAY4493, PYTEST9359


class XarrayTerminalOwnerTests(unittest.TestCase):
    def test_original_owner_exception_has_priority_over_changed_seal(self):
        with tempfile.TemporaryDirectory() as t:
            end=time.monotonic()+120
            with self.assertRaisesRegex(RuntimeError,'original owner fault') as raised:
                with ownership.lease_owner(Path(t)/'owner',pins=XARRAY4493,execution_deadline=end) as lease:
                    ownership.seal_xarray4493(lease)
                    lease['creation_unknown']=True
                    raise RuntimeError('original owner fault')
            self.assertIsInstance(raised.exception.__cause__,ValueError)

    def test_changed_sealed_state_cannot_reuse_successful_report(self):
        with tempfile.TemporaryDirectory() as t:
            end=time.monotonic()+120
            with ownership.lease_owner(Path(t)/'owner',pins=XARRAY4493,execution_deadline=end) as lease:
                ownership.seal_xarray4493(lease)
                for key,value in (('closed',False),('creation_unknown',True),
                        ('_deadlines',(end+1,end+16)),('terminal_seal',{})):
                    previous=lease[key];lease[key]=value
                    try:
                        self.assertFalse(ownership.xarray4493_owner_is_sealed(lease))
                        with patch.object(ownership,'command',side_effect=AssertionError('changed seal RPC')),\
                                patch.object(ownership,'save_lease',side_effect=AssertionError('changed seal write')):
                            with self.assertRaises(ValueError):ownership.seal_xarray4493(lease)
                            with self.assertRaises(ValueError):ownership.cleanup(lease,pins=XARRAY4493)
                    finally:lease[key]=previous

    def test_child_hard_exit_before_or_after_seal_recovers_cleanup_only(self):
        for sealed in (False,True):
            with self.subTest(sealed=sealed),tempfile.TemporaryDirectory() as t:
                directory=Path(t)/'owner'
                script="""import os,sys,time
from agent.evaluation.native_nontls_lease import lease_owner,seal_xarray4493
from agent.evaluation.native_nontls_profile import XARRAY4493
with lease_owner(sys.argv[1],pins=XARRAY4493,execution_deadline=time.monotonic()+120) as lease:
 if sys.argv[2]=='seal':seal_xarray4493(lease)
 os._exit(39)
"""
                process=subprocess.run([sys.executable,'-B','-c',script,str(directory),'seal' if sealed else 'before'],
                    cwd=Path(__file__).resolve().parents[2],capture_output=True,timeout=10,shell=False)
                self.assertEqual(process.returncode,39,process.stderr)
                journal=json.loads((directory/'lease.json').read_bytes())
                self.assertEqual('terminal_seal' in journal,sealed)
                self.assertFalse(ownership.xarray4493_owner_is_sealed(journal))
                with patch.object(ownership,'command',side_effect=AssertionError('empty owner RPC')):
                    for _ in range(2):
                        result=ownership.recover(directory,pins=XARRAY4493)
                        self.assertEqual(result['status'],'CLEANED')
                        self.assertFalse(result['restart_permitted'])

    def test_expired_original_cleanup_deadline_cannot_issue_seal(self):
        with tempfile.TemporaryDirectory() as t:
            end=time.monotonic()+120
            with ownership.lease_owner(Path(t)/'owner',pins=XARRAY4493,execution_deadline=end) as lease:
                with patch.object(ownership.time,'monotonic',return_value=end+15):
                    with self.assertRaises(ValueError):ownership.seal_xarray4493(lease)

    def test_forged_terminal_record_is_rejected_by_recovery_without_rpc(self):
        with tempfile.TemporaryDirectory() as t:
            directory=Path(t)/'owner';end=time.monotonic()+120
            with ownership.lease_owner(directory,pins=XARRAY4493,execution_deadline=end) as lease:
                ownership.seal_xarray4493(lease)
            journal=json.loads((directory/'lease.json').read_bytes())
            journal['terminal_seal']['version']=True
            (directory/'lease.json').write_text(json.dumps(journal),encoding='utf-8')
            with patch.object(ownership,'command',side_effect=AssertionError('invalid journal RPC')):
                self.assertEqual(ownership.recover(directory,pins=XARRAY4493)['status'],'UNKNOWN')

    def test_failed_removal_never_issues_terminal_seal(self):
        with tempfile.TemporaryDirectory() as t:
            directory=Path(t)/'owner';end=time.monotonic()+120
            with ownership.lease_owner(directory,pins=XARRAY4493,execution_deadline=end) as lease:
                name=XARRAY4493.name_prefix+'a'*32;cid='c'*64
                ownership.begin_container(lease,name,directory,'sha256:'+'b'*64,pins=XARRAY4493)
                value={'Id':cid,'Name':'/'+name,'Image':'sha256:'+'b'*64,'Created':'now',
                    'Config':{'Image':XARRAY4493.image,'Labels':{'org.opencontainers.image.version':'22.04',XARRAY4493.label:lease['owner']}}}
                ownership.confirm_container(lease,name,value,pins=XARRAY4493)
                calls=[]
                def rpc(*args,**kwargs):
                    calls.append(args)
                    data=json.dumps([value]).encode() if args[0]=='inspect' else cid.encode()
                    return SimpleNamespace(returncode=1 if args[0]=='rm' else 0,stdout=data,stderr=b'')
                with patch.object(ownership,'command',side_effect=rpc):
                    report=ownership.seal_xarray4493(lease)
                    self.assertEqual(report['status'],'UNKNOWN')
                    self.assertFalse(report['cleanup_complete'])
                    self.assertNotIn('terminal_seal',json.loads((directory/'lease.json').read_bytes()))
                    self.assertIn(('rm','--force',cid),calls)
                    # Simulated recovery of the resource can clean it, never renew execution.
                    value['Id']='foreign'
                with patch.object(ownership,'command',return_value=SimpleNamespace(returncode=0,stdout=b'',stderr=b'')):
                    ownership.cleanup(lease,pins=XARRAY4493)
    def test_seal_is_persisted_before_return_and_finally_has_no_new_write_or_rpc(self):
        with tempfile.TemporaryDirectory() as t:
            directory=Path(t)/'owner';end=time.monotonic()+120
            with ownership.lease_owner(directory,pins=XARRAY4493,execution_deadline=end) as lease:
                self.assertFalse(ownership.xarray4493_owner_is_sealed(lease))
                result=ownership.seal_xarray4493(lease)
                self.assertEqual(result['status'],'CLEANED')
                journal=json.loads((directory/'lease.json').read_bytes())
                self.assertEqual(journal['terminal_seal']['owner'],lease['owner'])
                self.assertTrue(journal['closed'])
                self.assertTrue(ownership.xarray4493_owner_is_sealed(lease))
                self.assertFalse(ownership.xarray4493_owner_is_sealed(journal))
                original=(directory/'lease.json').read_bytes()
                # Keep these patches until the owner context has exited.
                guarded=patch.object(ownership,'save_lease',side_effect=AssertionError('post-seal write'))
                guarded.start();self.addCleanup(guarded.stop)
                rpc=patch.object(ownership,'command',side_effect=AssertionError('post-seal RPC'))
                rpc.start();self.addCleanup(rpc.stop)
                self.assertEqual(ownership.seal_xarray4493(lease),result)
                self.assertEqual(ownership.cleanup(lease,pins=XARRAY4493),result)
            self.assertEqual((directory/'lease.json').read_bytes(),original)

    def test_ordinary_cleanup_bool_does_not_skip_terminal_persistence(self):
        with tempfile.TemporaryDirectory() as t:
            directory=Path(t)/'owner';end=time.monotonic()+120
            with ownership.lease_owner(directory,pins=XARRAY4493,execution_deadline=end) as lease:
                self.assertTrue(ownership.cleanup(lease,pins=XARRAY4493)['cleanup_complete'])
                self.assertFalse(ownership.xarray4493_owner_is_sealed(lease))
                self.assertNotIn('terminal_seal',json.loads((directory/'lease.json').read_bytes()))
                self.assertEqual(ownership.seal_xarray4493(lease)['status'],'CLEANED')
                self.assertIn('terminal_seal',json.loads((directory/'lease.json').read_bytes()))

    def test_unknown_creation_cannot_seal_or_restore_execution_authority(self):
        with tempfile.TemporaryDirectory() as t:
            directory=Path(t)/'owner';end=time.monotonic()+120
            with ownership.lease_owner(directory,pins=XARRAY4493,execution_deadline=end) as lease:
                lease['creation_unknown']=True
                report=ownership.seal_xarray4493(lease)
                self.assertEqual(report['status'],'UNKNOWN')
                self.assertNotIn('terminal_seal',json.loads((directory/'lease.json').read_bytes()))
                self.assertTrue(lease['closed'])
                self.assertFalse(report['restart_permitted'])
            self.assertEqual(ownership.recover(directory,pins=XARRAY4493)['status'],'UNKNOWN')

    def test_journal_failure_never_returns_a_successful_seal(self):
        with tempfile.TemporaryDirectory() as t:
            directory=Path(t)/'owner';end=time.monotonic()+120
            with ownership.lease_owner(directory,pins=XARRAY4493,execution_deadline=end) as lease:
                saved=ownership.save_lease
                def controlled(value,*,pins):
                    if 'terminal_seal' in value:raise OSError('terminal journal write fault')
                    return saved(value,pins=pins)
                with patch.object(ownership,'save_lease',side_effect=controlled):
                    with self.assertRaises(OSError):ownership.seal_xarray4493(lease)
                self.assertNotIn('terminal_seal',json.loads((directory/'lease.json').read_bytes()))

    def test_other_profile_cannot_use_xarray_seal(self):
        with tempfile.TemporaryDirectory() as t:
            with ownership.lease_owner(Path(t)/'owner',pins=PYTEST9359) as lease:
                with self.assertRaises(ValueError):ownership.seal_xarray4493(lease)


if __name__=='__main__':unittest.main()
