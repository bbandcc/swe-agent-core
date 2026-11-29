"""Public closed-profile owner boundaries; no Docker daemon is used."""
from copy import copy
from dataclasses import FrozenInstanceError,replace
import json
import subprocess
import sys
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class UnexpectedExternalRPC(BaseException):
    """Escapes fail-closed Exception handlers so a forbidden RPC cannot look green."""


class NoTlsLeaseTests(unittest.TestCase):
    def test_unknown_cleanup_seals_live_owner_even_after_resource_identity_recovers(self):
        from agent.evaluation import native_nontls_lease as owner
        from agent.evaluation.native_nontls_profile import PYTEST9359
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)/'owner';present=[True];removed=[]
            with owner.lease_owner(root,pins=PYTEST9359) as lease:
                name=PYTEST9359.name_prefix+'a'*32;cid='c'*64
                owner.begin_container(lease,name,root,'sha256:'+'b'*64,pins=PYTEST9359)
                value={'Id':cid,'Name':'/'+name,'Image':'sha256:'+'b'*64,'Created':'now',
                    'Config':{'Image':PYTEST9359.image,'Labels':{'org.opencontainers.image.version':'22.04',PYTEST9359.label:lease['owner']}}}
                owner.confirm_container(lease,name,value,pins=PYTEST9359)
                def rpc(*args,**kwargs):
                    if args[0]=='inspect':data=json.dumps([value]).encode()
                    elif args[0]=='rm':removed.append(args[-1]);present[0]=False;data=b''
                    else:data=cid.encode() if present[0] else b''
                    return SimpleNamespace(returncode=0,stdout=data,stderr=b'')
                with patch.object(owner,'command',side_effect=rpc):
                    value['Config']['Labels'][PYTEST9359.label]='foreign-owner'
                    first=owner.cleanup(lease,pins=PYTEST9359)
                    self.assertEqual(first['status'],'UNKNOWN');self.assertTrue(lease['closed'])
                    self.assertEqual(removed,[])
                    value['Config']['Labels'][PYTEST9359.label]=lease['owner']
                    second=owner.cleanup(lease,pins=PYTEST9359)
                    self.assertTrue(second['cleanup_complete']);self.assertTrue(lease['closed'])
                    self.assertEqual(removed,[cid])
                    with self.assertRaises(ValueError):
                        owner.begin_container(lease,PYTEST9359.name_prefix+'d'*32,root,'sha256:'+'b'*64,pins=PYTEST9359)
            persisted=json.loads((root/'lease.json').read_text());self.assertTrue(persisted['closed'])
            recovered=owner.recover(root,pins=PYTEST9359)
            self.assertTrue(recovered['cleanup_complete']);self.assertFalse(recovered['restart_permitted'])
            self.assertTrue(json.loads((root/'lease.json').read_text())['closed'])

    def test_flask_save_patch_after_enter_is_not_captured_early(self):
        from agent.evaluation.native_flask import ownership as flask
        seen=[]
        def forbidden(*args,**kwargs):seen.append(args);raise UnexpectedExternalRPC()
        with tempfile.TemporaryDirectory() as temporary,patch.object(flask,'command',side_effect=forbidden):
            root=Path(temporary)/'owner'
            with flask.lease_owner(root,timeout_seconds=30) as lease:
                before=(root/'lease.json').read_bytes()
                with patch.object(flask,'save_lease',side_effect=OSError('simulated write failure')):
                    with self.assertRaises(OSError):
                        flask.begin_container(lease,'swe-flask-candidate-'+'a'*32,root,'sha256:'+'b'*64)
                self.assertEqual((root/'lease.json').read_bytes(),before)
            self.assertTrue(lease['creation_unknown']);self.assertFalse(lease['cleanup_complete'])
        self.assertEqual(seen,[])

    def test_frozen_limits_and_flask_default_timeout_are_preserved(self):
        from agent.evaluation import native_nontls_lease as owner
        from agent.evaluation.native_nontls_profile import FLASK4045,PYTEST9359
        from agent.evaluation.native_flask import ownership as flask
        self.assertEqual((FLASK4045.case_limit_seconds,PYTEST9359.case_limit_seconds),(150,300))
        self.assertEqual((FLASK4045.lease_limit_seconds,PYTEST9359.lease_limit_seconds),(600,600))
        with self.assertRaises(FrozenInstanceError):PYTEST9359.task_id='another-task'
        seen=[]
        def forbidden(*args,**kwargs):seen.append(args);raise UnexpectedExternalRPC()
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=forbidden),\
                patch.object(flask.time,'monotonic',return_value=100):
            root=Path(temporary)
            with flask.lease_owner(root/'flask') as lease:
                self.assertEqual((lease['deadline'],lease['cleanup_deadline']),(385,400))
            for seconds in (19,601,True,float('inf'),float('nan')):
                directory=root/('invalid-'+str(seconds))
                with self.subTest(seconds=seconds),self.assertRaises(ValueError):
                    with owner.lease_owner(directory,pins=PYTEST9359,timeout_seconds=seconds):self.fail('invalid lease entered')
                self.assertFalse(directory.exists())
        self.assertEqual(seen,[])

    def test_flask_host_identity_binds_both_actual_shared_modules(self):
        from agent.evaluation.native_flask.candidate import host_identity
        from agent.evaluation import native_nontls_lease,native_nontls_profile
        before=host_identity();self.assertIn('native_nontls_lease.py',before);self.assertIn('native_nontls_profile.py',before)
        real_read=Path.read_bytes
        for module in (native_nontls_lease,native_nontls_profile):
            target=Path(module.__file__).resolve()
            def changed(path):
                data=real_read(path)
                return data+b'\n# observed dependency drift\n' if path.resolve()==target else data
            with patch.object(Path,'read_bytes',changed):after=host_identity()
            self.assertEqual({name for name in before if before[name]!=after[name]},{target.name})

    def test_deadline_cannot_be_renewed_by_late_case_or_cleanup_request(self):
        from agent.evaluation import native_nontls_lease as owner
        from agent.evaluation.native_nontls_profile import PYTEST9359
        clock=[100.0];timeouts=[];present=[True]
        with tempfile.TemporaryDirectory() as temporary,patch.object(owner.time,'monotonic',side_effect=lambda:clock[0]):
            root=Path(temporary)/'owner'
            with owner.lease_owner(root,pins=PYTEST9359,timeout_seconds=30) as lease:
                original=(lease['deadline'],lease['cleanup_deadline']);self.assertEqual(original,(115,130))
                name=PYTEST9359.name_prefix+'a'*32;cid='c'*64
                owner.begin_container(lease,name,root,'sha256:'+'b'*64,pins=PYTEST9359)
                value={'Id':cid,'Name':'/'+name,'Image':'sha256:'+'b'*64,'Created':'now',
                    'Config':{'Image':PYTEST9359.image,'Labels':{'org.opencontainers.image.version':'22.04',PYTEST9359.label:lease['owner']}}}
                owner.confirm_container(lease,name,value,pins=PYTEST9359)
                clock[0]=116
                with self.assertRaises(ValueError):
                    owner.begin_container(lease,PYTEST9359.name_prefix+'d'*32,root,'sha256:'+'b'*64,pins=PYTEST9359)
                self.assertEqual(len(lease['containers']),1)
                clock[0]=125
                def rpc(*args,**kwargs):
                    timeouts.append(kwargs['timeout'])
                    if args[0]=='inspect':data=json.dumps([value]).encode()
                    elif args[0]=='rm':present[0]=False;data=b''
                    else:data=cid.encode() if present[0] else b''
                    return SimpleNamespace(returncode=0,stdout=data,stderr=b'')
                with patch.object(owner,'command',side_effect=rpc):
                    report=owner.cleanup(lease,pins=PYTEST9359,deadline=99999)
                self.assertTrue(report['cleanup_complete']);self.assertTrue(timeouts)
                self.assertTrue(all(0<value<=5 for value in timeouts))
                self.assertEqual((lease['deadline'],lease['cleanup_deadline']),original)
            persisted=json.loads((root/'lease.json').read_text())
            self.assertEqual((persisted['deadline'],persisted['cleanup_deadline']),original)
            recovered=owner.recover(root,pins=PYTEST9359)
            self.assertTrue(recovered['cleanup_complete']);self.assertFalse(recovered['restart_permitted'])
            self.assertEqual(json.loads((root/'lease.json').read_text())['deadline'],115)

    def test_pytest_unconfirmed_creation_remains_unknown_without_name_lookup(self):
        from agent.evaluation import native_nontls_lease as owner
        from agent.evaluation.native_nontls_profile import FLASK4045,PYTEST9359
        seen=[]
        def forbidden(*args,**kwargs):seen.append(args);raise UnexpectedExternalRPC()
        with tempfile.TemporaryDirectory() as temporary,patch.object(owner,'command',side_effect=forbidden):
            root=Path(temporary)/'owner'
            with owner.lease_owner(root,pins=PYTEST9359) as lease:
                name=PYTEST9359.name_prefix+'a'*32
                owner.begin_container(lease,name,root,'sha256:'+'b'*64,pins=PYTEST9359)
                value={'Id':'c'*64,'Name':'/'+name,'Image':'sha256:'+'b'*64,'Created':'now',
                    'Config':{'Image':FLASK4045.image,'Labels':{'org.opencontainers.image.version':'22.04',FLASK4045.label:lease['owner']}}}
                with self.assertRaises(ValueError):owner.confirm_container(lease,name,value,pins=PYTEST9359)
                saved=json.loads((root/'lease.json').read_text())
                self.assertTrue(saved['creation_in_flight']);self.assertIsNone(saved['containers'][0]['id'])
            for _ in range(2):
                report=owner.recover(root,pins=PYTEST9359)
                self.assertEqual(report['status'],'UNKNOWN');self.assertFalse(report['cleanup_complete'])
                self.assertFalse(report['restart_permitted'])
            self.assertTrue(json.loads((root/'lease.json').read_text())['creation_unknown'])
        self.assertEqual(seen,[])

    def test_copied_or_unknown_pins_are_rejected_before_directory_or_rpc(self):
        from agent.evaluation.native_nontls_profile import FLASK4045,PYTEST9359
        from agent.evaluation.native_nontls_lease import lease_owner,recover
        seen=[]
        def forbidden(*args,**kwargs):seen.append(args);raise UnexpectedExternalRPC()
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=forbidden):
            for index,pins in enumerate((copy(FLASK4045),replace(FLASK4045),copy(PYTEST9359),replace(PYTEST9359),None,'FLASK4045',object())):
                directory=Path(temporary)/str(index)
                with self.subTest(pins=type(pins).__name__),self.assertRaises(ValueError):
                    with lease_owner(directory,pins=pins):self.fail('foreign profile entered owner context')
                with self.assertRaises(ValueError):recover(directory,pins=pins)
                self.assertFalse(directory.exists())
        self.assertEqual(seen,[])

    def test_canonical_pytest_owner_is_independent_and_cross_profile_recovery_is_read_only(self):
        from agent.evaluation import native_nontls_lease as owner
        from agent.evaluation.native_nontls_profile import FLASK4045,PYTEST9359
        seen=[]
        def forbidden(*args,**kwargs):seen.append(args);raise UnexpectedExternalRPC()
        with tempfile.TemporaryDirectory() as temporary,patch.object(owner,'command',side_effect=forbidden):
            root=Path(temporary)/'owner'
            with owner.lease_owner(root,pins=PYTEST9359) as lease:
                self.assertEqual(owner.recover(root,pins=PYTEST9359)['status'],'OWNER_ACTIVE')
                saved=json.loads((root/'lease.json').read_text())
                self.assertEqual((saved['task_id'],saved['image']),(PYTEST9359.task_id,PYTEST9359.image))
                self.assertEqual(set(saved),{'directory','task_id','image','owner','deadline','cleanup_deadline',
                    'containers','closed','creation_unknown','creation_in_flight','cleanup_complete'})
                with self.assertRaises(ValueError):owner.begin_container(lease,FLASK4045.name_prefix+'a'*32,root,'sha256:'+'b'*64,pins=FLASK4045)
                self.assertEqual(lease['containers'],[])
            original=(root/'lease.json').read_bytes()
            foreign=owner.recover(root,pins=FLASK4045)
            self.assertEqual(foreign['status'],'UNKNOWN');self.assertFalse(foreign['cleanup_complete'])
            self.assertEqual((root/'lease.json').read_bytes(),original)
            report=owner.recover(root,pins=PYTEST9359)
            self.assertEqual(report['status'],'CLEANED');self.assertFalse(report['restart_permitted'])
        self.assertEqual(seen,[])

    def test_pytest_parent_hard_exit_releases_lock_for_exact_independent_cleanup(self):
        from agent.evaluation import native_nontls_lease as owner
        from agent.evaluation.native_nontls_profile import PYTEST9359
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)/'owner'
            script="""import os,sys
from agent.evaluation.native_nontls_profile import PYTEST9359
from agent.evaluation.native_nontls_lease import lease_owner,begin_container,confirm_container
with lease_owner(sys.argv[1],pins=PYTEST9359,timeout_seconds=30) as lease:
 name=PYTEST9359.name_prefix+'a'*32
 begin_container(lease,name,sys.argv[1],'sha256:'+'b'*64,pins=PYTEST9359)
 value={'Id':'c'*64,'Name':'/'+name,'Image':'sha256:'+'b'*64,'Created':'2026-11-29T00:00:00Z','Config':{'Image':PYTEST9359.image,'Labels':{'org.opencontainers.image.version':'22.04',PYTEST9359.label:lease['owner']}}}
 confirm_container(lease,name,value,pins=PYTEST9359)
 os._exit(7)
"""
            child=subprocess.run([sys.executable,'-c',script,str(root)],capture_output=True,shell=False,timeout=15)
            self.assertEqual(child.returncode,7,child.stderr.decode(errors='replace'))
            saved=json.loads((root/'lease.json').read_text());row=saved['containers'][0]
            # A pre-recovery, still-open old journal cannot manufacture a live owner.
            replay={**saved,'_active':True,'_deadlines':(saved['deadline'],saved['cleanup_deadline'])}
            before=(root/'lease.json').read_bytes()
            with self.assertRaises(ValueError):
                owner.begin_container(replay,PYTEST9359.name_prefix+'e'*32,root,'sha256:'+'b'*64,pins=PYTEST9359)
            self.assertEqual((root/'lease.json').read_bytes(),before)
            value={'Id':row['id'],'Name':'/'+row['name'],'Image':row['image_id'],'Created':row['created_at'],
                'Config':{'Image':PYTEST9359.image,'Labels':{'org.opencontainers.image.version':'22.04',PYTEST9359.label:saved['owner']}}}
            present=[True];removed=[]
            def rpc(*args,**kwargs):
                if args[0]=='inspect':data=json.dumps([value]).encode()
                elif args[0]=='rm':removed.append(args[-1]);present[0]=False;data=b''
                else:data=row['id'].encode() if present[0] else b''
                return SimpleNamespace(returncode=0,stdout=data,stderr=b'')
            with patch.object(owner,'command',side_effect=rpc):
                report=owner.recover(root,pins=PYTEST9359);again=owner.recover(root,pins=PYTEST9359)
            self.assertTrue(report['cleanup_complete']);self.assertTrue(again['cleanup_complete'])
            self.assertEqual(removed,[row['id']]);self.assertFalse(report['restart_permitted'])
            self.assertTrue(json.loads((root/'lease.json').read_text())['closed'])
