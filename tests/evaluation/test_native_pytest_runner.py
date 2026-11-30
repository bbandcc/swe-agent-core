"""Concrete Pytest runner identity and shared original-deadline boundary."""
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch
from agent.evaluation.native_pytest_runner import NativePytestRunner
from agent.evaluation.native_pytest import candidate,lease_owner
from agent.verification.contracts import VerificationAttempt,VerificationCheckStatus,VerificationResult
from types import SimpleNamespace
from agent.runtime import RunIdentity,WorkspaceIdentity
from agent.runtime.revision import detect_workspace_revision


class ForbiddenRPC(BaseException):pass


class NativePytestRunnerTests(unittest.TestCase):
    def test_foreign_task_refuses_before_paths_or_execution(self):
        with patch('subprocess.run',side_effect=ForbiddenRPC()):
            with self.assertRaisesRegex(ValueError,'Fixed Pytest spec'):
                NativePytestRunner(object(),None,baseline_root=None,generation_root=None,
                    control_root=None,runtime_root=None,test_patch=None,lease=None,owner_root=None)

    def test_real_preparation_exhausts_original_end_without_container_or_receipt(self):
        from agent.evaluation.native_task_spec import prepare_native_task
        project=Path(__file__).resolve().parents[2]
        base=project/'.research-cache/pytest9359-consumer-8738280db47b/export-2a712d45e7d5/model-base'
        manifest=project/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not base.is_dir() or not manifest.is_file():self.skipTest('Pinned real source/manifest absent')
        row=json.loads(manifest.read_bytes())['evaluator_rows']['pytest-dev__pytest-9359']
        task=prepare_native_task(row,expected_row_sha256='813cadb1e7f7b57eb4a4719f2ca6da3c40af550ce9964d7220cf8c2bca16eb7f')
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve();generation=root/'G';shutil.copytree(base,generation)
            identity=RunIdentity('pytest-runner-case','pytest-runner-thread',task.instance_id,WorkspaceIdentity.from_root(generation))
            with lease_owner(root/'owner',timeout_seconds=600) as lease:
                runner=NativePytestRunner(task,identity,baseline_root=base,generation_root=generation,
                    control_root=root/'control',runtime_root=root/'runtime',test_patch=row['test_patch'].encode(),
                    lease=lease,owner_root=root/'owner')
                with patch('subprocess.run',side_effect=ForbiddenRPC()):
                    self.assertTrue(runner.permits(runner.spec,generation))
                    self.assertEqual(runner.run(runner.spec).status,VerificationCheckStatus.EXECUTION_ERROR)
                attempt=VerificationAttempt.started(run_id=identity.run_id,task_id=task.instance_id,
                    phase='baseline',repair_attempt=0,spec_index=0,spec=runner.spec,
                    attempt_ordinal=0,workspace_revision=detect_workspace_revision(generation))
                self.assertTrue(runner.bind_attempt(attempt))
                clock=[time.monotonic()];started=clock[0];deadlines=lease['_deadlines'];prepare=candidate.prepare_candidate
                def slow_prepare(*args,**kwargs):
                    value=prepare(*args,**kwargs);clock[0]=started+301;return value
                with patch('agent.evaluation.native_pytest_runner.time.monotonic',side_effect=lambda:clock[0]), \
                        patch.object(candidate,'prepare_candidate',side_effect=slow_prepare), \
                        patch('agent.evaluation.native_pytest_runner.container.observe',side_effect=ForbiddenRPC()), \
                        patch('subprocess.run',side_effect=ForbiddenRPC()):
                    result=runner.run(runner.spec)
                self.assertEqual(result.status,VerificationCheckStatus.EXECUTION_ERROR)
                self.assertEqual(runner.receipts,[]);self.assertEqual(lease['containers'],[])
                self.assertEqual(lease['_deadlines'],deadlines);self.assertFalse(runner.bind_attempt(attempt))
                post=VerificationAttempt.started(run_id=identity.run_id,task_id=task.instance_id,
                    phase='post',repair_attempt=0,spec_index=0,spec=runner.spec,
                    attempt_ordinal=0,workspace_revision=detect_workspace_revision(generation))
                self.assertTrue(runner.bind_attempt(post));clock[0]=time.monotonic();reached=[]
                def observed(prepared,lease,**kwargs):
                    guest={'phase':'completed','candidate_sha256':prepared.candidate_sha256,
                        'environment_sha256':prepared.environment_sha256,'native_log':'','exit_code':0}
                    (prepared.directory/'guest-result.json').write_text(json.dumps(guest),encoding='utf-8')
                    return {'status':'OBSERVED','cleanup_complete':True,'creation_unknown':False,'gate_released':True}
                def late_observer(*args,**kwargs):
                    reached.append('observer');clock[0]+=301
                    return SimpleNamespace(verification=VerificationResult.create(name=runner.spec.name,
                        argv=runner.spec.argv,cwd=runner.spec.cwd,status=VerificationCheckStatus.PASS,exit_code=0))
                with patch('agent.evaluation.native_pytest_runner.time.monotonic',side_effect=lambda:clock[0]), \
                        patch('agent.evaluation.native_pytest_runner.container.observe',side_effect=observed), \
                        patch('agent.evaluation.native_pytest_runner.observe_native_result',side_effect=late_observer), \
                        patch('subprocess.run',side_effect=ForbiddenRPC()):
                    result=runner.run(runner.spec)
                self.assertEqual(reached,['observer']);self.assertEqual(result.status,VerificationCheckStatus.EXECUTION_ERROR)
                self.assertEqual(runner.receipts,[]);self.assertFalse(runner.bind_attempt(post))
