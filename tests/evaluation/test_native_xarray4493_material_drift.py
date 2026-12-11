"""Real private material drift at the public observe seam; Docker is forbidden."""
from pathlib import Path
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch


class ForbiddenRPC(BaseException):
    pass


class XarraySealedMaterialDriftTests(unittest.TestCase):
    def test_real_prepared_material_drift_refuses_before_rpc_and_preserves_originals(self):
        from agent.evaluation.native_task_spec import prepare_native_task
        from agent.evaluation.native_xarray4493 import fixed_policy,publish_view
        from agent.evaluation.native_xarray4493.container import lease_owner,observe
        from agent.evaluation.native_xarray4493.execution import prepare_execution,validate_candidate_inputs
        from agent.evaluation.native_xarray4493.export import capture
        from agent.evaluation.native_xarray4493.materials import validate_materials
        from agent.evaluation.native_xarray4493.profile import sha
        from agent.evaluation.repository_candidate import freeze_candidate
        root=Path(__file__).resolve().parents[2]
        materials=root/'.research-cache/x4a-e9a64ab917/i'
        taskfile=root/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not materials.is_dir() or not taskfile.is_file():
            self.skipTest('Pinned real material absent; synthetic admission forbidden')
        row=json.loads(taskfile.read_bytes())['evaluator_rows']['pydata__xarray-4493']
        task=prepare_native_task(row,expected_row_sha256='955abd4a030be374c2d7232b96889a53aa5d06e6239d852fd3f7c123ec252fa1')
        original_manifest=(materials/'manifest.json').read_bytes()
        original_root_entries=sorted(p.name for p in materials.iterdir())
        original_outer_files={p.name:p.read_bytes() for p in materials.iterdir() if p.is_file()}
        originals={name:(materials/name).read_bytes() for name in
                   ('deps/dask/__init__.py','source/xarray/core/dataset.py')}
        with tempfile.TemporaryDirectory() as t:
            directory=Path(t);end=time.monotonic()+600
            with patch('subprocess.run',side_effect=ForbiddenRPC()),patch('subprocess.Popen',side_effect=ForbiddenRPC()):
                base=publish_view(materials/'source',directory/'baseline',execution_deadline=end)
                generation=directory/'generation';shutil.copytree(base,generation)
                policy=fixed_policy();frozen=freeze_candidate(base,generation,policy,directory/'snapshot')
                self.assertTrue(frozen.ok,frozen.error_code)
                prepared=prepare_execution(frozen.snapshot,policy,baseline_root=base,task=task,
                    test_patch=row['test_patch'].encode(),material_manifest=original_manifest,
                    materials_root=materials,directory=directory/'prepared',execution_deadline=end)
                before=capture(prepared.inputs,execution_deadline=end)[1]
                c1_before=capture(prepared.candidate.inputs,execution_deadline=end)[1]
                print(json.dumps({'phase':'private_prepared','host_code_sha256':prepared.host_code_sha256,
                                  'remaining_seconds':end-time.monotonic()}),flush=True)
                cases=(('manifest.json','fixed_material_manifest_identity'),
                       ('deps/dask/__init__.py','complete_material_inventory_identity'),
                       ('source/xarray/core/dataset.py','complete_material_inventory_identity'),
                       ('root-junction','linked_material_path'))
                for ordinal,(relative,expected_error) in enumerate(cases):
                    target=prepared.materials/relative;original=None;saved=directory/'saved-materials'
                    if relative=='root-junction':
                        # Both directory rename endpoints are verified owned paths.
                        self.assertTrue(prepared.materials.resolve().is_relative_to(directory.resolve()))
                        self.assertTrue(saved.absolute().is_relative_to(directory.resolve()))
                        prepared.materials.rename(saved)
                        if os.name=='nt':
                            import _winapi
                            _winapi.CreateJunction(str(saved),str(prepared.materials))
                        else:prepared.materials.symlink_to(saved,target_is_directory=True)
                    else:
                        original=target.read_bytes();target.write_bytes(original+b'\n# drift\n')
                    try:
                        with self.subTest(material=relative),lease_owner(directory/f'owner-{ordinal}',execution_deadline=end) as lease:
                            remaining_before=end-time.monotonic()
                            self.assertGreater(remaining_before,0,'Original preparation deadline expired before material check')
                            result=observe(prepared,lease,execution_deadline=end)
                            remaining_after=end-time.monotonic()
                            print(json.dumps({'material':relative,'expected_error':expected_error,
                                'remaining_before_seconds':remaining_before,'remaining_after_seconds':remaining_after,
                                'original_end':end,'lease_deadline':lease['deadline'],'result':result}),flush=True)
                            self.assertGreater(remaining_after,0,'Original deadline expired during material check')
                            self.assertEqual(result['status'],'REJECTED')
                            self.assertEqual(result['error_type'],'ValueError')
                            self.assertEqual(result['error_message'],expected_error)
                            self.assertFalse(result['execution_started']);self.assertFalse(result['gate_released'])
                            self.assertTrue(result['cleanup_complete']);self.assertEqual(lease['containers'],[])
                            self.assertEqual(lease['deadline'],end)
                            self.assertFalse((prepared.directory/'consume.started').exists())
                    finally:
                        if relative=='root-junction':
                            prepared.materials.rmdir() if os.name=='nt' else prepared.materials.unlink()
                            saved.rename(prepared.materials)
                        else:target.write_bytes(original)
                validate_candidate_inputs(prepared,execution_deadline=end)
                validate_materials(materials,execution_deadline=end)
                self.assertEqual(capture(prepared.inputs,execution_deadline=end)[1],before)
                self.assertEqual(capture(prepared.candidate.inputs,execution_deadline=end)[1],c1_before)
                self.assertEqual((materials/'manifest.json').read_bytes(),original_manifest)
                self.assertEqual(sorted(p.name for p in materials.iterdir()),original_root_entries)
                for name,original in original_outer_files.items():
                    self.assertEqual((materials/name).read_bytes(),original)
                for relative,original in originals.items():
                    self.assertEqual((materials/relative).read_bytes(),original)
                self.assertGreater(end-time.monotonic(),0)
                print(json.dumps({'phase':'final_audit','execution_inputs_sha256':sha(before),
                    'c1_inputs_sha256':sha(c1_before),'author_fixed_materials_revalidated':True,
                    'author_outer_files_unchanged':True,'remaining_seconds':end-time.monotonic()}),flush=True)
