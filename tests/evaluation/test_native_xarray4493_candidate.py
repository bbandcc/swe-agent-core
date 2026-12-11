"""Xarray4493 public data boundary; no repository import or execution."""
import time
import unittest
from agent.evaluation.native_xarray4493 import materialize_export

class Xarray4493DataTests(unittest.TestCase):
    def test_expired_export_refuses_before_publishing(self):
        with self.assertRaisesRegex(ValueError, 'xarray4493_data_deadline'):
            materialize_export({}, 'unused', execution_deadline=time.monotonic()-1)

class Xarray4493PinnedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import json
        from pathlib import Path
        from agent.evaluation.native_task_spec import prepare_native_task
        cls.root=Path(__file__).resolve().parents[2]
        cls.full=cls.root/'.research-cache/x4-73073e83/e/source'
        manifest=cls.root/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not cls.full.is_dir() or not manifest.is_file():
            raise unittest.SkipTest('Pinned Xarray4493 data absent; synthetic admission forbidden')
        row=json.loads(manifest.read_bytes())['evaluator_rows']['pydata__xarray-4493']
        cls.task=prepare_native_task(row,expected_row_sha256='955abd4a030be374c2d7232b96889a53aa5d06e6239d852fd3f7c123ec252fa1')
        cls.test_patch=row['test_patch'].encode()
        cls.material=(cls.root/'.research-cache/x4a-e9a64ab917/i/manifest.json').read_bytes()

    def test_complete_export_and_hidden_model_view(self):
        import base64
        from pathlib import Path
        import tempfile
        from agent.evaluation.native_xarray4493 import profile, publish_view
        from agent.evaluation.repository_observer import capture_tree, tree_fingerprint
        files,_=capture_tree(self.full)
        payload={'tree_sha256':profile.SOURCE,'files':[[n,base64.b64encode(d).decode()] for n,d in sorted(files.items())]}
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);end=time.monotonic()+60
            full=materialize_export(payload,root/'full',execution_deadline=end)
            view=publish_view(full,root/'view',execution_deadline=end)
            actual,_=capture_tree(view)
            self.assertEqual(len(actual),208)
            self.assertEqual(tree_fingerprint(view),profile.BASELINE)
            self.assertNotIn('xarray/tests/test_dask.py',actual)
            self.assertNotIn('conftest.py',actual)
            self.assertNotIn('properties/test_pandas_roundtrip.py',actual)
            self.assertIn('xarray/core/dataset.py',actual)

    def prepare(self, root):
        import shutil
        from agent.evaluation.native_xarray4493 import candidate, publish_view
        from agent.evaluation.repository_candidate import freeze_candidate
        end=time.monotonic()+120
        base=publish_view(self.full,root/'base',execution_deadline=end)
        generation=root/'generation';shutil.copytree(base,generation)
        file=generation/'xarray/core/dataset.py'
        file.write_bytes(file.read_bytes()+b'\n# independent candidate data\n')
        frozen=freeze_candidate(base,generation,candidate.fixed_policy(),root/'snapshot')
        self.assertTrue(frozen.ok,frozen.error_code)
        return candidate.prepare_candidate(frozen.snapshot,candidate.fixed_policy(),baseline_root=base,
            task=self.task,test_patch=self.test_patch,material_manifest=self.material,directory=root/'prepared',
            execution_deadline=end)

    def test_public_freeze_prepares_and_revalidates_without_execution(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from agent.evaluation.native_xarray4493 import candidate
        with tempfile.TemporaryDirectory() as t, patch('subprocess.run',side_effect=AssertionError('data must not execute')):
            prepared=self.prepare(Path(t))
            candidate.validate_candidate_inputs(prepared,execution_deadline=time.monotonic()+60)
            config=json.loads((prepared.inputs/'config.json').read_bytes())
            self.assertFalse(config['execution_admitted'])
            self.assertFalse(config['material_projection_execution_admitted'])
            self.assertEqual((prepared.inputs/'material_manifest.json').read_bytes(),self.material)
            self.assertFalse((prepared.inputs/'candidate/xarray/tests').exists())

    def test_extra_missing_modified_and_linked_base_refuse_model_view(self):
        import os
        import shutil
        import tempfile
        from pathlib import Path
        from agent.evaluation.native_xarray4493 import publish_view
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);full=root/'full';shutil.copytree(self.full,full)
            target=full/'xarray/core/dataset.py';original=target.read_bytes()
            for variant in ('extra','missing','modified','hardlink','junction'):
                output=root/variant
                extra=full/'unexpected.py';backup=root/'backup.py';alias=full/'alias'
                if variant=='extra':extra.write_bytes(b'extra')
                elif variant=='missing':target.unlink()
                elif variant=='modified':target.write_bytes(original+b'\n')
                elif variant=='hardlink':os.link(target,backup)
                elif os.name=='nt':
                    import _winapi
                    _winapi.CreateJunction(str(root/'outside'),str(alias)) if (root/'outside').exists() else None
                    if not alias.exists():
                        (root/'outside').mkdir();_winapi.CreateJunction(str(root/'outside'),str(alias))
                else:alias.symlink_to(root,target_is_directory=True)
                try:
                    with self.subTest(variant=variant),self.assertRaises(ValueError):
                        publish_view(full,output,execution_deadline=time.monotonic()+60)
                    self.assertFalse(output.exists())
                finally:
                    if variant=='extra':extra.unlink()
                    elif variant in ('missing','modified'):target.write_bytes(original)
                    elif variant=='hardlink':backup.unlink()
                    else:alias.rmdir() if os.name=='nt' else alias.unlink()

    def test_prepared_identity_refuses_redeclared_patch_material_and_source_drift(self):
        from dataclasses import replace
        import tempfile
        from pathlib import Path
        from agent.evaluation.native_xarray4493 import candidate
        from agent.evaluation.repository_observer import tree_fingerprint
        with tempfile.TemporaryDirectory() as t:
            prepared=self.prepare(Path(t))
            for name in ('test.patch','material_manifest.json','config.json','candidate/xarray/core/dataset.py'):
                file=prepared.inputs/name;original=file.read_bytes();file.write_bytes(original+b'\n')
                forged=replace(prepared,inputs_sha256=tree_fingerprint(prepared.inputs))
                with self.subTest(name=name),self.assertRaises(ValueError):
                    candidate.validate_candidate_inputs(forged,execution_deadline=time.monotonic()+60)
                file.write_bytes(original)
            for forged in (replace(prepared,host_code_sha256='0'*64),
                           replace(prepared,task=replace(prepared.task,instance_id='foreign')),
                           replace(prepared,policy=replace(prepared.policy,max_changed_bytes=999999))):
                with self.assertRaises(ValueError):
                    candidate.validate_candidate_inputs(forged,execution_deadline=time.monotonic()+60)

    def test_original_deadline_expires_during_publication_without_renewal(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from agent.evaluation.native_xarray4493 import publish_view
        original_mkdir=Path.mkdir
        with tempfile.TemporaryDirectory() as t:
            destination=Path(t)/'view'
            with patch('agent.evaluation.native_xarray4493.profile.time.monotonic',return_value=0) as clock:
                def mkdir(path,*args,**kwargs):
                    result=original_mkdir(path,*args,**kwargs)
                    clock.return_value=11
                    return result
                with patch.object(Path,'mkdir',mkdir),self.assertRaisesRegex(ValueError,'xarray4493_data_deadline'):
                    publish_view(self.full,destination,execution_deadline=10)
            self.assertFalse(any(destination.iterdir()))

    def test_model_view_refuses_destination_inside_source_before_writes(self):
        import shutil
        import tempfile
        from pathlib import Path
        from agent.evaluation.native_xarray4493 import publish_view
        with tempfile.TemporaryDirectory() as t:
            full=Path(t)/'full';shutil.copytree(self.full,full)
            destination=full/'nested'
            with self.assertRaisesRegex(ValueError,'fresh_disjoint_view_required'):
                publish_view(full,destination,execution_deadline=time.monotonic()+60)
            self.assertFalse(destination.exists())

    def test_public_policy_and_preparation_reject_protected_and_drifted_candidates(self):
        import shutil
        import tempfile
        from pathlib import Path
        from agent.evaluation.native_xarray4493 import candidate, publish_view
        from agent.evaluation.repository_candidate import freeze_candidate
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);end=time.monotonic()+120
            base=publish_view(self.full,root/'base',execution_deadline=end)
            generation=root/'g';shutil.copytree(base,generation)
            for index,name in enumerate(('xarray/__init__.py','setup.py','requirements.txt','xarray/tests/test_added.py')):
                file=generation/name
                original=file.read_bytes() if file.exists() else None
                file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes((original or b'')+b'\n# forbidden\n')
                frozen=freeze_candidate(base,generation,candidate.fixed_policy(),root/f'rejected{index}')
                self.assertFalse(frozen.ok,name)
                if original is None:file.unlink();file.parent.rmdir()
                else:file.write_bytes(original)
            frozen=freeze_candidate(base,generation,candidate.fixed_policy(),root/'snapshot')
            self.assertTrue(frozen.ok,frozen.error_code)
            file=frozen.snapshot.root/'xarray/core/variable.py';file.write_bytes(file.read_bytes()+b'\n# after freeze\n')
            with self.assertRaisesRegex(ValueError,'candidate_snapshot_changed'):
                candidate.prepare_candidate(frozen.snapshot,candidate.fixed_policy(),baseline_root=base,
                    task=self.task,test_patch=self.test_patch,material_manifest=self.material,directory=root/'p',execution_deadline=end)
            self.assertFalse((root/'p').exists())

    def test_view_dotdot_alias_refuses_before_mutating_base(self):
        import tempfile
        import shutil
        from pathlib import Path
        from agent.evaluation.native_xarray4493 import publish_view
        from agent.evaluation.repository_observer import tree_fingerprint
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);full=root/'full';shutil.copytree(self.full,full)
            (root/'ordinary').mkdir();alias=root/'ordinary'/'..'/'full'
            destination=full/'nested';before=tree_fingerprint(full)
            with self.assertRaisesRegex(ValueError,'fresh_disjoint_view_required'):
                publish_view(alias,destination,execution_deadline=time.monotonic()+60)
            self.assertFalse(destination.exists())
            self.assertEqual(tree_fingerprint(full),before)

    def test_prepare_dotdot_baseline_alias_refuses_before_mutating_base(self):
        import tempfile
        from pathlib import Path
        from agent.evaluation.native_xarray4493 import candidate
        from agent.evaluation.repository_candidate import freeze_candidate
        from agent.evaluation.repository_observer import tree_fingerprint
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);prepared=self.prepare(root);(root/'ordinary').mkdir()
            alias=root/'ordinary'/'..'/'base';destination=prepared.baseline_root/'nested'
            frozen=freeze_candidate(prepared.baseline_root,prepared.inputs/'candidate',candidate.fixed_policy(),root/'again')
            self.assertTrue(frozen.ok,frozen.error_code);before=tree_fingerprint(prepared.baseline_root)
            with self.assertRaisesRegex(ValueError,'fresh_disjoint_preparation_required'):
                candidate.prepare_candidate(frozen.snapshot,candidate.fixed_policy(),baseline_root=alias,
                    task=self.task,test_patch=self.test_patch,material_manifest=self.material,directory=destination,
                    execution_deadline=time.monotonic()+60)
            self.assertFalse(destination.exists())
            self.assertEqual(tree_fingerprint(prepared.baseline_root),before)



    def test_redeclared_candidate_cannot_exceed_fixed_changed_byte_budget(self):
        import json
        import tempfile
        from pathlib import Path
        from dataclasses import replace
        from agent.evaluation.native_xarray4493 import candidate, profile
        from agent.evaluation.repository_observer import tree_fingerprint
        with tempfile.TemporaryDirectory() as t:
            prepared=self.prepare(Path(t))
            target=prepared.inputs/'candidate/xarray/core/dataset.py'
            target.write_bytes(target.read_bytes()+b'\n#'+b'x'*(2*1024*1024)+b'\n')
            candidate_sha=tree_fingerprint(prepared.inputs/'candidate')
            path=prepared.inputs/'config.json';config=json.loads(path.read_bytes())
            config['candidate_sha256']=candidate_sha;path.write_bytes(profile.encoded(config))
            forged=replace(prepared,candidate_sha256=candidate_sha,inputs_sha256=tree_fingerprint(prepared.inputs))
            with self.assertRaisesRegex(ValueError,'changed_byte_limit'):
                candidate.validate_candidate_inputs(forged,execution_deadline=time.monotonic()+60)


class Xarray4493RejectionTests(unittest.TestCase):
    def test_unbounded_or_foreign_exports_refuse_without_writes(self):
        import tempfile
        from pathlib import Path
        from agent.evaluation.native_xarray4493 import profile, materialize_export
        with tempfile.TemporaryDirectory() as t:
            destination=Path(t)/'out'
            for end in (True,None,float('nan'),float('inf'),time.monotonic()-1):
                with self.subTest(deadline=end),self.assertRaises(ValueError):
                    materialize_export({},destination,execution_deadline=end)
            for path in ('../escape','/absolute','xarray\\bad.py','xarray/a.py:stream','xarray/NUL.py','xarray/a.py.'):
                payload={'tree_sha256':profile.SOURCE,'files':[[path,'']]+[['f'+str(i),''] for i in range(265)]}
                with self.subTest(path=path),self.assertRaises(ValueError):
                    materialize_export(payload,destination,execution_deadline=time.monotonic()+30)
            for count in (265,267):
                with self.subTest(count=count),self.assertRaisesRegex(ValueError,'source_identity'):
                    materialize_export({'tree_sha256':profile.SOURCE,'files':[['f','']]*count},
                        destination,execution_deadline=time.monotonic()+30)
            self.assertFalse(destination.exists())

    def test_public_package_has_no_execution_or_lease_entry(self):
        import agent.evaluation.native_xarray4493 as package
        for name in ('observe','consume','lease_owner','recover','run','execute'):
            self.assertFalse(hasattr(package,name),name)
