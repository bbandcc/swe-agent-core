"""Fixed Pytest material data; never execute the target or paid models."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

from agent.evaluation.native_pytest import candidate, lease_owner, recover_pytest
from agent.evaluation.repository_candidate import freeze_candidate
from agent.evaluation.repository_observer import tree_fingerprint
from agent.evaluation.native_task_spec import prepare_native_task


class ForbiddenIO(BaseException):pass


class PytestPublicDataTests(unittest.TestCase):
    def test_foreign_snapshot_and_unbounded_deadline_refuse_before_publication(self):
        with patch('pathlib.Path.mkdir',side_effect=ForbiddenIO()):
            with self.assertRaisesRegex(ValueError,'public_frozen_snapshot_required'):
                candidate.prepare_candidate(object(),candidate.fixed_policy(),baseline_root='unused',
                    task=None,test_patch=b'',directory='unused',execution_deadline=time.monotonic()+30)
            for end in (None,True,float('nan'),float('inf')):
                with self.subTest(end=end),self.assertRaisesRegex(ValueError,'finite_pytest_data_deadline_required'):
                    candidate.prepare_candidate(object(),candidate.fixed_policy(),baseline_root='unused',
                        task=None,test_patch=b'',directory='unused',execution_deadline=end)

    def test_closed_material_package_and_existing_fixed_lease_are_not_execution_admission(self):
        import agent.evaluation.native_pytest as package
        self.assertFalse(hasattr(package,'consume'));self.assertFalse(hasattr(package,'observe'))
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=ForbiddenIO()):
            directory=Path(temporary)/'owner'
            with lease_owner(directory) as lease:
                self.assertEqual(lease['task_id'],'pytest-dev__pytest-9359')
                self.assertEqual(recover_pytest(directory)['status'],'OWNER_ACTIVE')
            self.assertEqual(recover_pytest(directory)['status'],'CLEANED')

    def test_host_identity_uses_actual_installation_relative_files_and_changes_with_bytes(self):
        identity=candidate.host_identity()
        self.assertIn('evaluation/native_pytest/candidate.py',identity)
        self.assertIn('evaluation/native_nontls_container.py',identity)
        self.assertIn('workspace/paths.py',identity)
        self.assertTrue(all(not key.startswith('/') and '..' not in key.split('/')
            and 'research' not in key and '.research-cache' not in key for key in identity))
        agent_root=Path(candidate.__file__).resolve().parents[2]
        for name,sha in identity.items():
            self.assertEqual(hashlib.sha256((agent_root/name).read_bytes()).hexdigest(),sha)
        with tempfile.TemporaryDirectory() as temporary:
            relocated=Path(temporary)/'installed-agent'
            for name in identity:
                destination=relocated/name;destination.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(agent_root/name,destination)
            with patch.object(candidate,'__file__',str(relocated/'evaluation/native_pytest/candidate.py')):
                self.assertEqual(candidate.host_identity(),identity)
                path=relocated/'evaluation/native_nontls_container.py';path.write_bytes(path.read_bytes()+b'\n# changed\n')
                self.assertNotEqual(candidate.host_identity()['evaluation/native_nontls_container.py'],
                    identity['evaluation/native_nontls_container.py'])


class PytestPinnedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project=Path(__file__).resolve().parents[2]
        cls.base=project/'.research-cache/pytest9359-consumer-8738280db47b/export-2a712d45e7d5/model-base'
        manifest=project/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not cls.base.is_dir() or not manifest.is_file():
            raise unittest.SkipTest('Pinned material unavailable; no synthetic admission substitute')
        row=json.loads(manifest.read_bytes())['evaluator_rows']['pytest-dev__pytest-9359']
        cls.task=prepare_native_task(row,expected_row_sha256='813cadb1e7f7b57eb4a4719f2ca6da3c40af550ce9964d7220cf8c2bca16eb7f')
        cls.test_patch=row['test_patch'].encode()

    def prepare(self,root):
        generation=root/'G';shutil.copytree(self.base,generation)
        (generation/'README.rst').write_bytes((generation/'README.rst').read_bytes()+b'\nUnrelated documentation.\n')
        frozen=freeze_candidate(self.base,generation,candidate.fixed_policy(),root/'snapshot')
        self.assertTrue(frozen.ok,frozen.error_code)
        return candidate.prepare_candidate(frozen.snapshot,candidate.fixed_policy(),baseline_root=self.base,
            task=self.task,test_patch=self.test_patch,directory=root/'prepared',execution_deadline=time.monotonic()+300)

    def test_full_tree_publication_and_input_drift_are_data_only(self):
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.Popen',side_effect=ForbiddenIO()):
            prepared=self.prepare(Path(temporary))
            candidate.validate_candidate_inputs(prepared,execution_deadline=time.monotonic()+300)
            self.assertEqual({p.name for p in prepared.inputs.iterdir()},
                {'guest.py','fixed_profile.py','fixed_runtime.py','config.json','candidate','test.patch'})
            self.assertTrue((prepared.inputs/'candidate/src/_pytest/_version.py').is_file())
            self.assertTrue((prepared.inputs/'candidate/README.rst').read_bytes().endswith(b'Unrelated documentation.\n'))
            config=json.loads((prepared.inputs/'config.json').read_bytes())
            self.assertEqual(config['argv'],['pytest','-rA','testing/code/test_source.py'])
            self.assertNotIn('deadline',config);self.assertNotIn('gold',config)
            path=prepared.inputs/'gold.patch';path.write_bytes(b'not allowed')
            with self.assertRaisesRegex(ValueError,'prepared_inputs_changed'):
                candidate.validate_candidate_inputs(prepared,execution_deadline=time.monotonic()+300)
            self.assertFalse((prepared.directory/'consume.started').exists())

    def test_fixed_material_mutation_cannot_be_admitted_by_redeclaring_aggregate(self):
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=ForbiddenIO()):
            prepared=self.prepare(Path(temporary))
            for name in ('guest.py','fixed_profile.py','fixed_runtime.py','test.patch'):
                with self.subTest(name=name):
                    path=prepared.inputs/name;saved=path.read_bytes()
                    try:
                        path.write_bytes(saved+b'\n# changed material\n')
                        redeclared=replace(prepared,inputs_sha256=tree_fingerprint(prepared.inputs))
                        with self.assertRaisesRegex(ValueError,'fixed_support_identity|fixed_test_patch_identity'):
                            candidate.validate_candidate_inputs(redeclared,execution_deadline=time.monotonic()+300)
                    finally:path.write_bytes(saved)
            candidate.validate_candidate_inputs(prepared,execution_deadline=time.monotonic()+300)

    def test_preparation_deadline_is_not_renewed_after_real_seal(self):
        from agent.evaluation.native_pytest import profile
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);generation=root/'G';shutil.copytree(self.base,generation)
            frozen=freeze_candidate(self.base,generation,candidate.fixed_policy(),root/'snapshot')
            self.assertTrue(frozen.ok,frozen.error_code);clock=[100.0];sealed=[]
            original=candidate.freeze_candidate
            def delayed(*args,**kwargs):
                value=original(*args,**kwargs);sealed.append(value);clock[0]=102.0;return value
            with patch.object(profile.time,'monotonic',side_effect=lambda:clock[0]),\
                    patch.object(candidate,'freeze_candidate',side_effect=delayed),\
                    patch('subprocess.run',side_effect=ForbiddenIO()):
                with self.assertRaisesRegex(ValueError,'pytest_data_deadline'):
                    candidate.prepare_candidate(frozen.snapshot,candidate.fixed_policy(),baseline_root=self.base,
                        task=self.task,test_patch=self.test_patch,directory=root/'prepared',execution_deadline=101.0)
            self.assertEqual(len(sealed),1);self.assertFalse((root/'prepared/inputs').exists())

    def test_expiry_after_directory_creation_stops_before_the_next_host_operation(self):
        from agent.evaluation.native_pytest import profile
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);generation=root/'G';shutil.copytree(self.base,generation)
            frozen=freeze_candidate(self.base,generation,candidate.fixed_policy(),root/'snapshot')
            self.assertTrue(frozen.ok,frozen.error_code)
            mkdir=Path.mkdir;copytree=shutil.copytree;seal=candidate.freeze_candidate
            for phase in ('publication','inputs'):
                with self.subTest(phase=phase):
                    directory=root/phase;clock=[100.0];continuations=[]
                    target=directory if phase=='publication' else directory/'inputs'
                    def delayed(path,*args,**kwargs):
                        result=mkdir(path,*args,**kwargs)
                        if path==target:clock[0]=102.0
                        return result
                    def next_seal(*args,**kwargs):
                        if phase=='publication':continuations.append('seal');raise ForbiddenIO()
                        return seal(*args,**kwargs)
                    def next_copy(source,destination,*args,**kwargs):
                        if Path(destination)==directory/'inputs/candidate':
                            continuations.append('copy');raise ForbiddenIO()
                        return copytree(source,destination,*args,**kwargs)
                    with patch.object(profile.time,'monotonic',side_effect=lambda:clock[0]),\
                            patch.object(Path,'mkdir',delayed),patch.object(candidate,'freeze_candidate',side_effect=next_seal),\
                            patch.object(shutil,'copytree',side_effect=next_copy):
                        with self.assertRaisesRegex(ValueError,'pytest_data_deadline'):
                            candidate.prepare_candidate(frozen.snapshot,candidate.fixed_policy(),baseline_root=self.base,
                                task=self.task,test_patch=self.test_patch,directory=directory,execution_deadline=101.0)
                    self.assertEqual(continuations,[])

    def test_immutable_version_and_nested_test_configuration_refuse_before_publication(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            for index,name in enumerate(('src/_pytest/_version.py','doc/conftest.py')):
                generation=root/str(index);shutil.copytree(self.base,generation)
                path=generation/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'forbidden')
                frozen=freeze_candidate(self.base,generation,candidate.fixed_policy(),root/('s'+str(index)))
                if name.endswith('_version.py'):
                    self.assertFalse(frozen.ok);self.assertEqual(frozen.error_code,'immutable_path');continue
                self.assertTrue(frozen.ok,frozen.error_code)
                with self.assertRaisesRegex(ValueError,'additional_test_or_configuration'):
                    candidate.prepare_candidate(frozen.snapshot,candidate.fixed_policy(),baseline_root=self.base,
                        task=self.task,test_patch=self.test_patch,directory=root/('p'+str(index)),execution_deadline=time.monotonic()+300)
