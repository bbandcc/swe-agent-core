"""Exact Xarray graph admission binds the original runner, owner and spec."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch


class ForbiddenRPC(BaseException):
    pass


class NativeXarrayGraphTests(unittest.TestCase):
    def test_exact_runner_admitted_foreign_identity_and_subclass_refused(self):
        from agent.evaluation.native_graph import native_graph_factory
        from agent.evaluation.native_runner import NativeAdmission
        from agent.evaluation.native_xarray4493_runner import NativeXarray4493Runner
        from agent.evaluation.native_xarray4493.container import lease_owner
        from agent.evaluation.native_task_spec import prepare_native_task
        from agent.runtime import RunIdentity, WorkspaceIdentity
        project=Path(__file__).resolve().parents[2]
        base=project/'.research-cache/x4493-c2-controls-892e6453b7f9/original/baseline'
        materials=project/'.research-cache/x4a-e9a64ab917/i'
        manifest=project/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not all(p.exists() for p in (base,materials,manifest)):
            self.skipTest('Pinned real Xarray source/materials/task absent; no synthetic admission')
        row=json.loads(manifest.read_bytes())['evaluator_rows']['pydata__xarray-4493']
        task=prepare_native_task(row,expected_row_sha256='955abd4a030be374c2d7232b96889a53aa5d06e6239d852fd3f7c123ec252fa1')
        with tempfile.TemporaryDirectory() as temporary, patch('subprocess.run',side_effect=ForbiddenRPC()), patch('subprocess.Popen',side_effect=ForbiddenRPC()):
            root=Path(temporary).resolve();generation=root/'g';shutil.copytree(base,generation)
            identity=RunIdentity('xarray-admission','xarray-thread',task.instance_id,WorkspaceIdentity.from_root(generation))
            end=time.monotonic()+600
            with lease_owner(root/'o',execution_deadline=end) as lease:
                args=dict(baseline_root=base,generation_root=generation,runtime_root=root/'r',
                    materials_root=materials,material_manifest=(materials/'manifest.json').read_bytes(),
                    test_patch=row['test_patch'].encode(),lease=lease,owner_root=root/'o',execution_deadline=end)
                runner=NativeXarray4493Runner(task,identity,control_root=root/'c',**args)
                admission=NativeAdmission(runner)
                from agent.config import model_settings
                from agent.evaluation.repository_runtime import build_repository_runtimes
                settings=model_settings({'AGENT_MODEL_PROVIDER':'deepseek','AGENT_MODEL':'deepseek-v4-flash',
                    'AGENT_MODEL_BASE_URL':'https://api.deepseek.com','DEEPSEEK_API_KEY':'author-control-only'})
                def forbidden_model(*args,**kwargs):raise ForbiddenRPC()
                runtimes=build_repository_runtimes(settings,generation,policy=runner.policy,model_factory=forbidden_model)
                self.assertTrue(callable(native_graph_factory(runner,identity,None,runtimes)))
                self.assertTrue(admission.permits(runner.spec,runner,generation))
                self.assertFalse(admission.permits(replace(runner.spec,argv=('foreign-command',)),runner,generation))
                self.assertFalse(admission.permits(runner.spec,runner,root/'other'))
                original=runner.run;runner.run=lambda spec:True
                self.assertFalse(admission.permits(runner.spec,runner,generation));runner.run=original
                saved=runner.test_patch;runner.test_patch=b'foreign patch'
                self.assertFalse(admission.permits(runner.spec,runner,generation));runner.test_patch=saved
                class ForeignSubclass(NativeXarray4493Runner):
                    pass
                foreign=ForeignSubclass(task,identity,control_root=root/'foreign',**args)
                with self.assertRaises(ValueError):NativeAdmission(foreign)
                with self.assertRaises(ValueError):native_graph_factory(foreign,identity,None,runtimes)
                self.assertTrue(admission.permits(runner.spec,runner,generation))
            self.assertFalse(admission.permits(runner.spec,runner,generation))


if __name__=='__main__':unittest.main(verbosity=2)
