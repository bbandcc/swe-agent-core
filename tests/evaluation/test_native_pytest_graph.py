"""Original native graph admission accepts only the concrete fixed runner."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from agent.evaluation.native_runner import NativeAdmission
from agent.evaluation.native_pytest_runner import NativePytestRunner
from agent.evaluation.native_pytest import lease_owner
from agent.evaluation.native_task_spec import prepare_native_task
from agent.runtime import RunIdentity,WorkspaceIdentity


class ForbiddenRPC(BaseException):pass


class NativePytestGraphTests(unittest.TestCase):
    def test_fixed_concrete_runner_admitted_foreign_spec_source_and_subclass_refused(self):
        project=Path(__file__).resolve().parents[2]
        base=project/'.research-cache/pytest9359-consumer-8738280db47b/export-2a712d45e7d5/model-base'
        manifest=project/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not base.is_dir() or not manifest.is_file():self.skipTest('Pinned real source/manifest absent')
        row=json.loads(manifest.read_bytes())['evaluator_rows']['pytest-dev__pytest-9359']
        task=prepare_native_task(row,expected_row_sha256='813cadb1e7f7b57eb4a4719f2ca6da3c40af550ce9964d7220cf8c2bca16eb7f')
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=ForbiddenRPC()):
            root=Path(temporary).resolve();generation=root/'G';shutil.copytree(base,generation)
            identity=RunIdentity('pytest-admission','pytest-admission-thread',task.instance_id,WorkspaceIdentity.from_root(generation))
            with lease_owner(root/'owner',timeout_seconds=600) as lease:
                args=dict(baseline_root=base,generation_root=generation,runtime_root=root/'runtime',
                    test_patch=row['test_patch'].encode(),lease=lease,owner_root=root/'owner')
                runner=NativePytestRunner(task,identity,control_root=root/'control',**args)
                admission=NativeAdmission(runner)
                self.assertTrue(admission.permits(runner.spec,runner,generation))
                self.assertFalse(admission.permits(replace(runner.spec,argv=('foreign-command',)),runner,generation))
                self.assertFalse(admission.permits(runner.spec,runner,root/'other'))
                saved=runner.test_patch;runner.test_patch=b'foreign patch'
                self.assertFalse(admission.permits(runner.spec,runner,generation));runner.test_patch=saved
                original=runner.run;runner.run=lambda spec:True
                self.assertFalse(admission.permits(runner.spec,runner,generation));runner.run=original
                class ForeignSubclass(NativePytestRunner):pass
                foreign=ForeignSubclass(task,identity,control_root=root/'foreign-control',**args)
                with self.assertRaises(ValueError):NativeAdmission(foreign)
                self.assertTrue(admission.permits(runner.spec,runner,generation))
            self.assertFalse(admission.permits(runner.spec,runner,generation))
