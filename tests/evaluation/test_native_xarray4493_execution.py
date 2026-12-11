"""Xarray C2 execution preparation wraps the data-only C1 boundary."""
from pathlib import Path
import time
import unittest
from unittest.mock import patch
from agent.evaluation.native_xarray4493.execution import prepare_execution, validate_candidate_inputs

class Xarray4493ExecutionTests(unittest.TestCase):
    def test_invalid_operation_deadline_refuses_before_writes(self):
        end=time.monotonic()+600
        values=((float('nan'),'finite_xarray4493_data_deadline_required'),
            (float('inf'),'finite_xarray4493_data_deadline_required'),
            (True,'finite_xarray4493_data_deadline_required'),
            (0,'xarray4493_data_deadline'),(time.monotonic()-1,'xarray4493_data_deadline'),
            (end+1,'original_xarray4493_deadline_not_extensible'))
        with patch.object(Path,'mkdir',side_effect=AssertionError('no write')):
            for operation_end,error in values:
                with self.subTest(operation_end=operation_end),self.assertRaisesRegex(ValueError,error):
                    prepare_execution(object(),None,baseline_root='unused',task=None,test_patch=b'',
                        material_manifest=b'',materials_root='unused',directory='unused',
                        execution_deadline=end,operation_deadline=operation_end)

    def test_expired_preparation_and_foreign_execution_refuse_without_writes(self):
        with patch.object(Path,'mkdir',side_effect=AssertionError('no write')):
            with self.assertRaisesRegex(ValueError,'xarray4493_data_deadline'):
                prepare_execution(object(),None,baseline_root='unused',task=None,test_patch=b'',material_manifest=b'',
                    materials_root='unused',directory='unused',execution_deadline=time.monotonic()-1)
            with self.assertRaisesRegex(ValueError,'public_xarray4493_execution_required'):
                validate_candidate_inputs(object(),execution_deadline=time.monotonic()+30)
    def test_fixed_execution_wraps_c1_without_altering_its_data_inputs(self):
        import json
        import shutil
        import tempfile
        from dataclasses import replace
        from agent.evaluation.native_task_spec import prepare_native_task
        from agent.evaluation.repository_candidate import freeze_candidate
        from agent.evaluation.native_xarray4493 import candidate,publish_view
        root=Path(__file__).resolve().parents[2]
        source=root/'.research-cache/x4-73073e83/e/source'
        materials=root/'.research-cache/x4a-e9a64ab917/i'
        manifest=root/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not source.is_dir() or not materials.is_dir() or not manifest.is_file():
            self.skipTest('Pinned source/task/material absent; no synthetic admission')
        row=json.loads(manifest.read_bytes())['evaluator_rows']['pydata__xarray-4493']
        task=prepare_native_task(row,expected_row_sha256='955abd4a030be374c2d7232b96889a53aa5d06e6239d852fd3f7c123ec252fa1')
        for operation in ('default','earlier'):
            with self.subTest(operation=operation),tempfile.TemporaryDirectory() as t,\
                    patch('subprocess.run',side_effect=AssertionError('data only')),\
                    patch('subprocess.Popen',side_effect=AssertionError('No RPC')):
                path=Path(t);start=time.monotonic();end=start+(600 if operation=='default' else 1200)
                operation_end=end if operation=='default' else start+600
                options={} if operation=='default' else {'operation_deadline':operation_end}
                base=publish_view(source,path/'base',execution_deadline=operation_end)
                generation=path/'generation';shutil.copytree(base,generation)
                frozen=freeze_candidate(base,generation,candidate.fixed_policy(),path/'snapshot')
                self.assertTrue(frozen.ok,frozen.error_code)
                inputs=dict(baseline_root=base,task=task,test_patch=row['test_patch'].encode(),
                    material_manifest=(materials/'manifest.json').read_bytes(),materials_root=materials,
                    execution_deadline=end,**options)
                prepared=prepare_execution(frozen.snapshot,candidate.fixed_policy(),directory=path/'prepared',**inputs)
                self.assertFalse(prepared.execution_admitted)
                self.assertEqual(prepared.execution_deadline,end)
                original=json.loads((prepared.candidate.inputs/'config.json').read_bytes())
                execution=json.loads((prepared.inputs/'config.json').read_bytes())
                self.assertEqual(original['entry_kind'],'xarray4493-candidate-data-v1')
                self.assertEqual(execution['entry_kind'],'xarray4493-candidate-v2')
                self.assertEqual(execution['execution_deadline'],end)
                self.assertNotIn('operation_deadline',execution)
                self.assertEqual(execution['candidate_sha256'],prepared.candidate_sha256)
                with self.assertRaisesRegex(ValueError,'original_xarray4493_deadline_not_extensible'):
                    validate_candidate_inputs(prepared,execution_deadline=end+1)
                changed=replace(prepared,host_code_sha256='0'*64)
                with self.assertRaisesRegex(ValueError,'host_implementation_changed'):
                    validate_candidate_inputs(changed,execution_deadline=operation_end)
                if operation=='earlier':
                    # Fault at the public C1 boundary after its real preparation,
                    # before any material copy or execution input publication.
                    original_prepare=candidate.prepare_candidate;clock=[time.monotonic()]
                    def slow_c1(*args,**kwargs):
                        result=original_prepare(*args,**kwargs);clock[0]=operation_end;return result
                    with patch('time.monotonic',side_effect=lambda:clock[0]),\
                            patch.object(candidate,'prepare_candidate',side_effect=slow_c1):
                        with self.assertRaisesRegex(ValueError,'xarray4493_data_deadline'):
                            prepare_execution(frozen.snapshot,candidate.fixed_policy(),directory=path/'slow',**inputs)
                    self.assertTrue((path/'slow/inputs').is_dir())
                    self.assertFalse((path/'slow/materials').exists())
                    self.assertFalse((path/'slow/execution-inputs').exists())
