"""Public TLS replay boundaries with Mock RPCs; never a Docker daemon."""
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.evaluation.native_requests import container,tls,ownership


class ForbiddenRPC(BaseException):
    """A forbidden RPC must escape controller Exception-to-result handlers."""


class RequestsReplayTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name).resolve();self.case=self.root/'case';self.case.mkdir()
        self.inputs=self.case/'inputs';self.inputs.mkdir()
        (self.inputs/'config.json').write_text(json.dumps({'variant':'candidate','profile':'historical-compat-v1',
            'environment_materials_sha256':'e'*64}),encoding='utf-8')
        self.lease={'owner':'a'*32,'image':tls.IMAGE,'volume':'swe-fixed-tls-'+'a'*32,
            'created_at':'2026-11-29T00:00:00Z','volume_attempted':True,'creation_unknown':False,
            'creation_in_flight':False,'containers':[],'container_ids':{},'cleanup_complete':False,
            'deadline':time.monotonic()+60,'cleanup_deadline':time.monotonic()+90,
            'file':str(self.root/'lease.json')}
        Path(self.lease['file']).write_text(json.dumps(self.lease),encoding='utf-8')
        self.spec=SimpleNamespace(parser_id='pytest-options-v2',test_patch_sha256='f'*64,
            fail_to_pass=('tests/test_case.py::fixed',),pass_to_pass=('tests/test_case.py::kept',))

    def files(self):
        return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def volume(self):
        return {'Name':self.lease['volume'],'Driver':'local','Options':None,
            'Labels':{tls.LABEL:self.lease['owner']},'CreatedAt':self.lease['created_at']}

    def test_unknown_case_second_observe_never_dispatches_or_overwrites_first_evidence(self):
        creates=[]
        def rpc(*args,**kwargs):
            if args[:2]==('volume','inspect'):data=json.dumps([self.volume()]).encode()
            elif args[0]=='create':
                creates.append(args)
                if len(creates)>1:raise ForbiddenRPC('A second create was dispatched')
                raise subprocess.TimeoutExpired(['docker','create'],1)
            elif args[0]=='rm' or args[:2]==('container','ls'):data=b''
            else:raise ForbiddenRPC('Unexpected RPC')
            return SimpleNamespace(returncode=0,stdout=data,stderr=b'')
        with patch.object(tls,'command',side_effect=rpc):
            first=container.observe(self.case,self.spec,self.lease)
            self.assertFalse(first['cleanup_complete']);self.assertTrue(self.lease['creation_unknown'])
            before=self.files()
            with self.assertRaises(ValueError):container.observe(self.case,self.spec,self.lease)
        self.assertEqual(len(creates),1);self.assertEqual(self.files(),before)

    def test_unknown_or_inflight_invoke_refuses_before_rpc_and_journal_write(self):
        for flag in ('creation_unknown','creation_in_flight'):
            for argv in (('inspect','old-id'),('create','--name','swe-gated-requests-'+'b'*32)):
                with self.subTest(flag=flag,argv=argv):
                    lease={**self.lease,flag:True};before=Path(lease['file']).read_bytes();seen=[]
                    def forbidden(*args,**kwargs):seen.append(args);raise ForbiddenRPC('No execution RPC')
                    with patch.object(tls,'command',side_effect=forbidden):
                        with self.assertRaises(ValueError):tls.invoke(lease,*argv)
                    self.assertEqual(seen,[]);self.assertEqual(Path(lease['file']).read_bytes(),before)

    def test_cleanup_can_inspect_unknown_resources_but_never_create_or_start(self):
        self.lease['creation_unknown']=True;before=Path(self.lease['file']).read_bytes();seen=[]
        def rpc(*args,**kwargs):seen.append(args);return SimpleNamespace(returncode=0,stdout=b'[]',stderr=b'')
        with patch.object(tls,'command',side_effect=rpc):
            self.assertEqual(tls.invoke(self.lease,'volume','inspect',self.lease['volume'],cleanup=True).stdout,b'[]')
            for argv in (('create','--name','new'),('start','old-id'),('exec','old-id','/bin/sh')):
                with self.subTest(argv=argv),self.assertRaises(ValueError):tls.invoke(self.lease,*argv,cleanup=True)
        self.assertEqual(len(seen),1);self.assertEqual(Path(self.lease['file']).read_bytes(),before)
        self.assertTrue(self.lease['creation_unknown'])

    def test_existing_case_evidence_is_never_overwritten_or_dispatched(self):
        for artifact in ('execution.started','result.json','stdout.log','inspection.json','parent-status.log'):
            with self.subTest(artifact=artifact):
                path=self.case/artifact;path.write_bytes(b'old owner evidence');before=self.files();seen=[]
                def forbidden(*args,**kwargs):seen.append(args);raise ForbiddenRPC('Old case cannot execute')
                with patch.object(tls,'command',side_effect=forbidden):
                    with self.assertRaises(ValueError):container.observe(self.case,self.spec,self.lease)
                self.assertEqual(seen,[]);self.assertEqual(self.files(),before);path.unlink()

    def test_legacy_bootstrap_without_a_result_is_still_a_used_case(self):
        path=self.inputs/'bootstrap.py';path.write_bytes(b'old bootstrap');before=self.files()
        with patch.object(tls,'command',side_effect=ForbiddenRPC('Legacy case cannot restart')):
            with self.assertRaises(ValueError):container.observe(self.case,self.spec,self.lease)
        self.assertEqual(self.files(),before)

    def test_marker_fsync_failure_leaves_a_nonreplayable_case_without_dispatch(self):
        seen=[]
        def forbidden(*args,**kwargs):seen.append(args);raise ForbiddenRPC('Intent must persist first')
        with patch.object(tls,'command',side_effect=forbidden),patch.object(os,'fsync',side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):container.observe(self.case,self.spec,self.lease)
        self.assertEqual(seen,[]);self.assertTrue((self.case/'execution.started').exists())
        self.assertFalse((self.case/'result.json').exists());before=self.files()
        with patch.object(tls,'command',side_effect=forbidden):
            with self.assertRaises(ValueError):container.observe(self.case,self.spec,self.lease)
        self.assertEqual(seen,[]);self.assertEqual(self.files(),before)

    def test_fresh_normal_case_runs_once_after_owned_marker_fsync_and_preserves_result(self):
        seen=[];present=[False];cid='d'*64;name='swe-gated-requests-'+'b'*32
        status='Uid:\t65534 65534 65534 65534\nGid:\t65534 65534 65534 65534\nGroups:\t\nNoNewPrivs:\t1\n'
        status+=''.join(n+':\t0\n' for n in ('CapInh','CapPrm','CapEff','CapBnd','CapAmb'))
        facts={'/proc/1/status':status,'/proc/1/cmdline':tls.PYTHON+'\0-I\0-S\0-B\0/trusted/shim.py\0',
            '/proc/1/net/route':'header\nswe-dummy 01FFFF0A 00000000 0005 0 0 0 FFFFFFFF 0 0 0\n',
            '/proc/1/net/ipv6_route':''}
        inspected={'Id':cid,'Name':'/'+name,'Image':'sha256:'+'1'*64,'Created':'2026-11-29T00:00:00Z',
            'HostConfig':{'NetworkMode':'none','ReadonlyRootfs':True,'Privileged':False,'PidMode':'','IpcMode':'private',
                'PidsLimit':64,'Memory':536870912,'MemorySwap':536870912,'NanoCpus':1000000000,
                'Tmpfs':{'/tmp':'rw,nosuid,nodev,noexec,size=128m'},'LogConfig':{'Type':'none'},
                'SecurityOpt':['no-new-privileges'],'CapDrop':['ALL'],'CapAdd':['NET_ADMIN','SETUID','SETGID','SETPCAP']},
            'Config':{'User':'0:0','Image':tls.IMAGE,'Cmd':['-I','-S','-B','/trusted/bootstrap.py'],
                'Entrypoint':[tls.PYTHON],'WorkingDir':'/','Labels':{**tls.IMAGE_LABELS,tls.LABEL:self.lease['owner']}},
            'Mounts':[{'Type':'bind','Source':str(self.inputs),'Destination':'/trusted','RW':False,'Propagation':'rprivate'},
                {'Type':'volume','Name':self.lease['volume'],'Destination':'/fixed-tls','RW':False,'Driver':'local'}]}
        guest={'phase':'completed','profile':'historical-compat-v1','candidate_import_verified':True,
            'environment_materials_sha256':'e'*64,'cleanup_children':True,'remaining_namespace_pids':[],
            'source_snapshot_sha256':container.SOURCE,'test_patch_sha256':self.spec.test_patch_sha256,
            'candidate_source_sha256':'c'*64,'tests_exit_code':0,
            'native_log':'tests/test_case.py::fixed PASSED\ntests/test_case.py::kept PASSED\n'}
        class Input(io.BytesIO):
            def close(inner):inner.payload=inner.getvalue();super().close()
        writer=Input()
        process=SimpleNamespace(stdin=writer,stdout=io.BytesIO(b'READY:'+b'b'*32+b'\n'+json.dumps(guest).encode()+b'\n'),
            stderr=io.BytesIO(),returncode=0,poll=lambda:0)
        real_fsync=os.fsync
        def synced(fd):seen.append(('fsync',));real_fsync(fd)
        def rpc(*args,**kwargs):
            self.assertIn(('fsync',),seen);seen.append(args)
            if args[:2]==('volume','inspect'):data=json.dumps([self.volume()]).encode()
            elif args[0]=='create':present[0]=True;data=cid.encode()
            elif args[0]=='inspect':data=json.dumps([inspected]).encode()
            elif args[0]=='exec':data=(facts[args[-1]] if args[-2]=='/bin/cat' else 'lo swe-dummy').encode()
            elif args[0]=='rm':present[0]=False;data=b''
            elif args[:2]==('container','ls'):data=cid.encode() if present[0] else b''
            else:raise ForbiddenRPC('Unexpected RPC')
            return SimpleNamespace(returncode=0,stdout=data,stderr=b'')
        with patch.object(tls,'command',side_effect=rpc),patch.object(container.subprocess,'Popen',return_value=process),\
                patch.object(container.uuid,'uuid4',return_value=SimpleNamespace(hex='b'*32)),patch.object(os,'fsync',side_effect=synced):
            result=container.observe(self.case,self.spec,self.lease)
            self.assertTrue(result['gate_released']);self.assertTrue(result['cleanup_complete'],result)
            self.assertTrue(result['strict_passed']);self.assertEqual(result['p2p_passed'],1)
            marker=json.loads((self.case/'execution.started').read_text(encoding='utf-8'))
            self.assertEqual((marker['owner'],marker['volume'],marker['image'],marker['directory']),
                (self.lease['owner'],self.lease['volume'],tls.IMAGE,str(self.case)))
            self.assertFalse((self.inputs/'execution.started').exists());before=self.files();count=len(seen)
            with self.assertRaises(ValueError):container.observe(self.case,self.spec,self.lease)
            self.assertEqual(len(seen),count);self.assertEqual(self.files(),before)
        self.assertEqual(sum(args[0]=='create' for args in seen),1)
        self.assertTrue(writer.payload.startswith(b'GO:'))

    def test_marker_or_old_result_from_another_owner_is_not_overwritten(self):
        old={'state':'STARTED','owner':'f'*32,'volume':'foreign'}
        marker=self.case/'execution.started';marker.write_text(json.dumps(old),encoding='utf-8')
        (self.case/'result.json').write_bytes(b'foreign evidence');before=self.files()
        with patch.object(tls,'command',side_effect=ForbiddenRPC('Foreign case cannot execute')):
            with self.assertRaises(ValueError):container.observe(self.case,self.spec,self.lease)
        self.assertEqual(self.files(),before)

    def test_linked_input_file_cannot_be_followed_or_publish_a_marker(self):
        outside=self.root/'outside';outside.write_bytes(b'unchanged outside fixture')
        try:os.link(outside,self.inputs/'linked.py')
        except OSError as error:self.skipTest(str(error))
        with patch.object(tls,'command',side_effect=ForbiddenRPC('Linked input cannot execute')):
            with self.assertRaises(ValueError):container.observe(self.case,self.spec,self.lease)
        self.assertEqual(outside.read_bytes(),b'unchanged outside fixture')
        self.assertFalse((self.case/'execution.started').exists())

    def test_symlink_case_directory_is_rejected_without_touching_target(self):
        alias=self.root/'alias'
        try:alias.symlink_to(self.case,target_is_directory=True)
        except OSError as error:self.skipTest(str(error))
        with patch.object(tls,'command',side_effect=ForbiddenRPC('Linked case cannot execute')):
            with self.assertRaises(ValueError):container.observe(alias,self.spec,self.lease)
        self.assertFalse((self.case/'execution.started').exists())

    def test_junction_input_and_invalid_marker_owner_reject_before_publication_or_rpc(self):
        real_junction=Path.is_junction
        def junction(path):return path==self.inputs or real_junction(path)
        with patch.object(Path,'is_junction',junction),patch.object(tls,'command',side_effect=ForbiddenRPC('No junction RPC')):
            with self.assertRaises(ValueError):container.observe(self.case,self.spec,self.lease)
        self.assertFalse((self.case/'execution.started').exists())
        for changed in ({'owner':'not-a-valid-owner'},{'volume':'swe-fixed-tls-'+'f'*32},{'image':'other-image'}):
            with self.subTest(changed=changed),patch.object(tls,'command',side_effect=ForbiddenRPC('No foreign owner RPC')):
                before=self.files()
                with self.assertRaises(ValueError):container.observe(self.case,self.spec,{**self.lease,**changed})
                self.assertEqual(self.files(),before)

    def test_already_cleaned_materials_do_not_authorize_execution(self):
        lease={**self.lease,'cleanup_complete':True};before=self.files();seen=[]
        def forbidden(*args,**kwargs):seen.append(args);raise ForbiddenRPC('No cleaned lease RPC')
        with patch.object(tls,'command',side_effect=forbidden):
            with self.assertRaises(ValueError):tls.invoke(lease,'inspect','id')
            with self.assertRaises(ValueError):container.observe(self.case,self.spec,lease)
        self.assertEqual(seen,[]);self.assertEqual(self.files(),before)

    def test_fixed_runner_admission_binds_actual_input_capture_implementation_bytes(self):
        import shutil
        from agent.evaluation.native_runner import NativeRequestsRunner,NativeAdmission
        from agent.evaluation.native_task_spec import prepare_native_task
        from agent.evaluation.benchmark_manifest import model_input
        from agent.evaluation import repository_observer
        from agent.runtime import RunIdentity,WorkspaceIdentity
        project=Path(__file__).resolve().parents[2]
        base=project/'.research-cache/requests-candidate-controls-2e0f8a4b75f84ffd960c3027be2e7750/model-base'
        manifest_path=project/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        wheel_root=project/'.research-cache/requests-compat-20261126';wheel_manifest=wheel_root/'compat-inputs.json'
        if not base.is_dir() or not manifest_path.is_file() or not wheel_manifest.is_file():
            self.skipTest('Fixed Requests source/wheels/manifest unavailable; no fabricated admission substitute')
        manifest=json.loads(manifest_path.read_text(encoding='utf-8'));task_id='psf__requests-3362'
        model_input(manifest,task_id)
        pin=next(t for t in manifest['tasks'] if t['instance_id']==task_id)['row_sha256']
        row=manifest['evaluator_rows'][task_id];task=prepare_native_task(row,expected_row_sha256=pin)
        generation=self.root/'generation';shutil.copytree(base,generation)
        identity=RunIdentity('capture-source-run','capture-source-thread',task_id,WorkspaceIdentity.from_root(generation))
        # Only owner-lock and TLS metadata data are injected here, not a real TLS
        # volume. Candidate execution remains outside this public permits test.
        with patch.object(ownership,'command',side_effect=ForbiddenRPC('Admission may not dispatch Docker')):
            with ownership.lease_owner(self.root/'owner') as owner_root:
                materials=owner_root/'materials';materials.mkdir()
                lease={**self.lease,'file':str(materials/'lease.json'),'author':{
                    'materials':{name:str(i)*64 for i,name in enumerate(tls.FILES,1)}}}
                Path(lease['file']).write_text(json.dumps(lease),encoding='utf-8')
                runner=NativeRequestsRunner(task,identity,baseline_root=base,generation_root=generation,
                    control_root=self.root/'control',runtime_root=self.root/'runtime',
                    wheel_directory=wheel_root,wheel_manifest=wheel_manifest,
                    test_patch=row['test_patch'].encode('utf-8'),lease=lease,owner_root=owner_root)
                admission=NativeAdmission(runner)
                self.assertTrue(admission.permits(runner.spec,runner,generation))
                target=Path(repository_observer.__file__).resolve();real_read=Path.read_bytes
                def changed(path):
                    data=real_read(path)
                    return data+b'\n# observed capture implementation drift\n' if path.resolve()==target else data
                with patch.object(Path,'read_bytes',changed):
                    self.assertFalse(admission.permits(runner.spec,runner,generation))
                self.assertTrue(admission.permits(runner.spec,runner,generation))


if __name__=='__main__':unittest.main()
