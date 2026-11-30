"""Public closed-profile container boundaries; Docker responses are offline fixtures."""
import ast
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
from types import ModuleType,SimpleNamespace
import unittest
from unittest.mock import patch


class ForbiddenRPC(BaseException):pass


class SharedContainerTests(unittest.TestCase):
    def test_live_other_profile_owner_cannot_run_flask_or_consume_its_lease(self):
        from agent.evaluation import native_nontls_lease
        from agent.evaluation.native_nontls_profile import PYTEST9359
        from agent.evaluation.native_flask import container
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)/'owner'
            with native_nontls_lease.lease_owner(directory,pins=PYTEST9359,timeout_seconds=60) as lease:
                before=(directory/'lease.json').read_bytes()
                with patch('subprocess.run',side_effect=ForbiddenRPC()),\
                        patch('subprocess.Popen',side_effect=ForbiddenRPC()):
                    with self.assertRaisesRegex(ValueError,'live_unspent_flask_owner_required'):
                        container.observe(object(),lease)
                self.assertEqual((directory/'lease.json').read_bytes(),before)
                self.assertFalse(lease['closed']);self.assertEqual(lease['containers'],[])

    def test_flask_environment_binds_actual_shared_container_bytes(self):
        from agent.evaluation.native_flask import candidate
        path=Path(candidate.__file__).resolve().parent.parent/'native_nontls_container.py'
        key=path.name;identity=candidate.host_identity()
        self.assertIn(key,identity)
        self.assertEqual(identity[key],hashlib.sha256(path.read_bytes()).hexdigest())
        read_bytes=Path.read_bytes
        def changed(value):
            data=read_bytes(value)
            return data+b'\n# changed lifecycle\n' if value==path else data
        with patch.object(Path,'read_bytes',changed):
            changed_identity=candidate.host_identity()
        self.assertNotEqual(changed_identity[key],identity[key])

    def test_flask_limit_and_nonfinite_outer_deadlines_reject_without_materials(self):
        from agent.evaluation.native_flask import ownership
        from agent.evaluation.native_flask import container as flask_container
        with tempfile.TemporaryDirectory() as temporary:
            with ownership.lease_owner(Path(temporary)/'owner',timeout_seconds=60) as lease:
                with patch.object(ownership,'command',side_effect=ForbiddenRPC()):
                    for options in ({'timeout_seconds':151},{'execution_deadline':True},
                            {'execution_deadline':float('nan')},{'execution_deadline':float('inf')}):
                        with self.subTest(options=options),self.assertRaises(ValueError):
                            flask_container.observe(object(),lease,**options)
                self.assertEqual(lease['containers'],[]);self.assertFalse(lease['creation_unknown'])

    def test_fixed_flask_guest_argv_and_cleanup_reserve_do_not_renew(self):
        from agent.evaluation.native_flask import ownership
        from agent.evaluation.native_flask import container as flask_container
        candidate=ModuleType('agent.evaluation.native_flask.candidate')
        candidate.PreparedFlaskCandidate=SimpleNamespace;candidate.validate_candidate_inputs=lambda value:None
        with tempfile.TemporaryDirectory() as temporary,patch.object(flask_container.time,'monotonic',return_value=100.0):
            root=Path(temporary);directory=root/'candidate';(directory/'inputs').mkdir(parents=True)
            (directory/'inputs'/'guest.py').write_text('pass')
            prepared=SimpleNamespace(directory=directory,inputs=directory/'inputs',candidate_sha256='a'*64,environment_sha256='e'*64)
            with ownership.lease_owner(root/'owner',timeout_seconds=60) as lease:
                calls=[];cleanups=[];guest_argv=[];original_cleanup=ownership.cleanup_flask
                def cleanup(value,**kwargs):
                    cleanups.append(kwargs['deadline']);return original_cleanup(value,**kwargs)
                def docker(*args,**kwargs):
                    calls.append((args,kwargs['timeout']))
                    if args[:2]==('image','inspect'):
                        return SimpleNamespace(returncode=0,stderr=b'',stdout=json.dumps([{'Id':'sha256:'+'b'*64,
                            'RepoDigests':[ownership.IMAGE],'Os':'linux','Architecture':'amd64'}]).encode())
                    if args[0]!='create':raise ForbiddenRPC()
                    shim=Path(lease['containers'][-1]['inputs'])/'shim.py'
                    guest_argv.append(ast.literal_eval(ast.parse(shim.read_text()).body[-1].value.args[1]))
                    raise TimeoutError('creation response unknown')
                with patch.dict('sys.modules',{'agent.evaluation.native_flask.candidate':candidate}),\
                        patch.object(ownership,'command',side_effect=docker),\
                        patch.object(ownership,'cleanup_flask',side_effect=cleanup):
                    result=flask_container.observe(prepared,lease,timeout_seconds=20,execution_deadline=105.0)
                self.assertEqual([call[0][0] for call in calls],['image','create'])
                self.assertEqual(guest_argv,[[ownership.PYTHON,'-I','-B','/trusted/guest.py']])
                self.assertTrue(all(0<call[1]<=5 for call in calls));self.assertEqual(cleanups,[120.0])
                self.assertTrue(result['creation_unknown']);self.assertFalse(result['gate_released'])
                self.assertFalse(result['cleanup_complete']);self.assertTrue(lease['closed'])

    def test_expired_outer_deadline_refuses_before_material_or_external_work(self):
        from agent.evaluation.native_flask import ownership
        from agent.evaluation.native_flask import container as flask_container
        candidate=ModuleType('agent.evaluation.native_flask.candidate')
        candidate.PreparedFlaskCandidate=SimpleNamespace
        candidate.validate_candidate_inputs=lambda value:(_ for _ in ()).throw(ForbiddenRPC())
        with tempfile.TemporaryDirectory() as temporary,patch.object(flask_container.time,'monotonic',return_value=100.0):
            with ownership.lease_owner(Path(temporary)/'owner',timeout_seconds=60) as lease:
                with patch.dict('sys.modules',{'agent.evaluation.native_flask.candidate':candidate}),\
                        patch.object(ownership,'command',side_effect=ForbiddenRPC()):
                    result=flask_container.observe(SimpleNamespace(),lease,timeout_seconds=20,execution_deadline=99)
                self.assertEqual(result['error_message'],'flask_case_deadline')
                self.assertTrue(result['cleanup_complete']);self.assertEqual(lease['containers'],[])

    def test_absolute_deadline_only_narrows_and_material_work_consumes_it(self):
        from agent.evaluation.native_flask import ownership
        from agent.evaluation.native_flask import container as flask_container
        candidate=ModuleType('agent.evaluation.native_flask.candidate')
        candidate.PreparedFlaskCandidate=SimpleNamespace
        for absolute,finished in ((105.0,106.0),(99999.0,121.0)):
            with self.subTest(absolute=absolute),tempfile.TemporaryDirectory() as temporary:
                clock=[100.0];seen=[]
                def forbidden(*args,**kwargs):seen.append(args);raise ForbiddenRPC()
                candidate.validate_candidate_inputs=lambda value:clock.__setitem__(0,finished)
                with patch.object(flask_container.time,'monotonic',side_effect=lambda:clock[0]):
                    root=Path(temporary);directory=root/'candidate';(directory/'inputs').mkdir(parents=True)
                    prepared=SimpleNamespace(directory=directory,inputs=directory/'inputs',candidate_sha256='a'*64,environment_sha256='e'*64)
                    with ownership.lease_owner(root/'owner',timeout_seconds=60) as lease:
                        with patch.dict('sys.modules',{'agent.evaluation.native_flask.candidate':candidate}),\
                                patch.object(ownership,'command',side_effect=forbidden):
                            result=flask_container.observe(prepared,lease,timeout_seconds=20,execution_deadline=absolute)
                        self.assertEqual(result['error_message'],'flask_case_deadline')
                        self.assertTrue(result['cleanup_complete']);self.assertFalse(result['gate_released'])
                        self.assertFalse((directory/'consume.started').exists());self.assertEqual(seen,[])

    def test_exact_named_material_module_wins_over_stale_package_attribute(self):
        from agent.evaluation import native_flask
        from agent.evaluation.native_flask import ownership
        from agent.evaluation.native_flask import container as flask_container
        fresh=ModuleType('agent.evaluation.native_flask.candidate');fresh.PreparedFlaskCandidate=SimpleNamespace
        def reject(value):raise ValueError('fresh_named_module_selected')
        fresh.validate_candidate_inputs=reject
        stale=SimpleNamespace(PreparedFlaskCandidate=object,validate_candidate_inputs=lambda value:None)
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            with ownership.lease_owner(root/'owner',timeout_seconds=30) as lease:
                with patch.dict('sys.modules',{'agent.evaluation.native_flask.candidate':fresh}),\
                        patch.object(native_flask,'candidate',stale,create=True),\
                        patch.object(ownership,'command',side_effect=ForbiddenRPC()):
                    result=flask_container.observe(SimpleNamespace(),lease,timeout_seconds=20)
                self.assertEqual(result['error_message'],'fresh_named_module_selected')
                self.assertTrue(result['cleanup_complete'])

    def test_pytest_adapter_and_noncanonical_pins_reject_before_any_rpc(self):
        from agent.evaluation.native_nontls_profile import FLASK4045,PYTEST9359
        from agent.evaluation import native_nontls_container as shared
        seen=[]
        def forbidden(*args,**kwargs):seen.append(args);raise ForbiddenRPC()
        with patch('subprocess.run',side_effect=forbidden),patch('subprocess.Popen',side_effect=forbidden),\
                patch.object(shared.importlib,'import_module',side_effect=forbidden):
            for pins,message in ((PYTEST9359,'nontls_candidate_adapter_unavailable'),
                    (replace(FLASK4045),'canonical_nontls_profile_required'),(None,'canonical_nontls_profile_required')):
                with self.subTest(pins=pins),self.assertRaisesRegex(ValueError,message):
                    shared.observe(object(),{},pins=pins)
        self.assertEqual(seen,[])
