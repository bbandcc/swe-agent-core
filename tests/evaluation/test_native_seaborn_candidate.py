"""Fixed Seaborn data seam; no target import, Docker or paid model."""
from dataclasses import replace
import base64
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from agent.evaluation.native_seaborn import candidate, profile, materialize_export, publish_view
from agent.evaluation.repository_candidate import freeze_candidate
from agent.evaluation.repository_observer import tree_fingerprint
from agent.evaluation.native_task_spec import prepare_native_task

class ForbiddenIO(BaseException):pass

class SeabornPublicDataTests(unittest.TestCase):
    def test_foreign_or_unbounded_input_refuses_before_writes(self):
        with patch('pathlib.Path.mkdir',side_effect=ForbiddenIO()):
            with self.assertRaisesRegex(ValueError,'public_frozen_snapshot_required'):
                candidate.prepare_candidate(object(),candidate.fixed_policy(),baseline_root='unused',
                    task=None,test_patch=b'',directory='unused',execution_deadline=time.monotonic()+30)
            for end in (None,True,float('nan'),float('inf')):
                with self.subTest(end=end),self.assertRaisesRegex(ValueError,'finite_seaborn_data_deadline_required'):
                    candidate.prepare_candidate(object(),candidate.fixed_policy(),baseline_root='unused',
                        task=None,test_patch=b'',directory='unused',execution_deadline=end)

    def test_data_package_does_not_grant_execution_or_a_financial_slot(self):
        import agent.evaluation.native_seaborn as package
        for name in ('observe','consume'):
            self.assertFalse(hasattr(package,name),name)

    def test_foreign_export_or_expired_view_never_publishes(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination=Path(temporary)/'out'
            with self.assertRaises(ValueError):
                materialize_export({'files':[],'tree_sha256':'0'*64},destination,
                    execution_deadline=time.monotonic()+30)
            with self.assertRaisesRegex(ValueError,'seaborn_data_deadline'):
                publish_view('unused',destination,execution_deadline=time.monotonic()-1)
            self.assertFalse(destination.exists())

    def test_identity_binds_real_portable_sources_and_shared_view(self):
        identity=candidate.host_identity();root=Path(candidate.__file__).resolve().parents[2]
        self.assertIn('evaluation/native_source_view.py',identity)
        self.assertIn('evaluation/native_seaborn/candidate.py',identity)
        self.assertTrue(all('research' not in n and '..' not in n.split('/') for n in identity))
        for name,digest in identity.items():
            self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),digest)

class SeabornPinnedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root=Path(__file__).resolve().parents[2]
        cls.base=root/'.research-cache/sb-f2ad8d8220b3/b'
        cls.full=root/'.research-cache/seaborn3010-author-e458fe2aff6f/source-82743da54fd043b18f98c3d65c04519f/baseline'
        manifest=root/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not cls.base.is_dir() or not cls.full.is_dir() or not manifest.is_file():
            raise unittest.SkipTest('Pinned source/row absent; no synthetic admission substitute')
        cls.row=json.loads(manifest.read_bytes())['evaluator_rows']['mwaskom__seaborn-3010']
        cls.task=prepare_native_task(cls.row,expected_row_sha256='f3063f8bf4f336c2b7ae5652e9388d1104aa9775e8932ca38cc635e0974f75cd')
        cls.patch=cls.row['test_patch'].encode()

    def prepare(self,root):
        generation=root/'g';shutil.copytree(self.base,generation)
        snapshot=freeze_candidate(self.base,generation,candidate.fixed_policy(),root/'s')
        self.assertTrue(snapshot.ok,snapshot.error_code)
        return candidate.prepare_candidate(snapshot.snapshot,candidate.fixed_policy(),baseline_root=self.base,
            task=self.task,test_patch=self.patch,directory=root/'p',execution_deadline=time.monotonic()+300)

    def test_pinned_export_has_all_286_bytes_and_complete_250_file_view(self):
        files={p.relative_to(self.full).as_posix():p.read_bytes() for p in self.full.rglob('*') if p.is_file()}
        payload={'tree_sha256':profile.SOURCE,'files':[[n,base64.b64encode(data).decode()] for n,data in sorted(files.items())]}
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=ForbiddenIO()):
            root=Path(temporary);end=time.monotonic()+300
            full=materialize_export(payload,root/'f',execution_deadline=end)
            view=publish_view(full,root/'b',execution_deadline=end)
            self.assertEqual(sum(p.is_file() for p in full.rglob('*')),286)
            self.assertEqual(sum(p.is_file() for p in view.rglob('*')),250)
            self.assertEqual(tree_fingerprint(view),profile.BASELINE)

    def test_public_snapshot_preparation_and_validation_are_data_only(self):
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=ForbiddenIO()):
            prepared=self.prepare(Path(temporary));candidate.validate_candidate_inputs(prepared,execution_deadline=time.monotonic()+60)
            self.assertEqual(prepared.task,self.task)
            self.assertEqual({p.name for p in prepared.inputs.iterdir()},
                {'candidate','fixed_profile.py','guest.py','fixed_runtime.py','config.json','test.patch'})
            self.assertFalse(json.loads((prepared.inputs/'config.json').read_bytes())['execution_admitted'])

    def test_redeclared_aggregate_hash_cannot_authorize_support_or_patch_drift(self):
        for name in ('fixed_profile.py','test.patch'):
            with self.subTest(name=name),tempfile.TemporaryDirectory() as temporary:
                prepared=self.prepare(Path(temporary));path=prepared.inputs/name
                path.write_bytes(path.read_bytes()+b'\n# forged\n')
                forged=replace(prepared,inputs_sha256=tree_fingerprint(prepared.inputs))
                with self.assertRaises(ValueError):candidate.validate_candidate_inputs(forged,execution_deadline=time.monotonic()+60)

    def test_expired_prepared_input_and_foreign_spec_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);prepared=self.prepare(root)
            with self.assertRaisesRegex(ValueError,'seaborn_data_deadline'):
                candidate.validate_candidate_inputs(prepared,execution_deadline=time.monotonic()-1)
            foreign=replace(prepared,task=replace(self.task,instance_id='foreign'))
            with self.assertRaisesRegex(ValueError,'fixed_preparation_changed'):
                candidate.validate_candidate_inputs(foreign,execution_deadline=time.monotonic()+60)

if __name__=='__main__':unittest.main()
