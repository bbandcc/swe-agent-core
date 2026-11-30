"""Concrete fixed Pytest container gates through public interfaces."""
from pathlib import Path
import tempfile
import time
import unittest
import json
import shutil
import subprocess
from unittest.mock import patch
from agent.evaluation.native_pytest import lease_owner
from agent.evaluation.native_pytest.container import observe


class ForbiddenRPC(BaseException): pass


class PytestContainerGates(unittest.TestCase):
    def test_unknown_create_persists_and_replay_never_overwrites_case(self):
        from agent.evaluation import native_nontls_lease as owner
        from agent.evaluation.native_pytest import candidate, recover_pytest
        from agent.evaluation.native_pytest.profile import IMAGE
        from agent.evaluation.native_task_spec import prepare_native_task
        from agent.evaluation.repository_candidate import freeze_candidate
        project=Path(__file__).resolve().parents[2]
        baseline=project/'.research-cache/pytest9359-consumer-8738280db47b/export-2a712d45e7d5/model-base'
        manifest=project/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not baseline.is_dir() or not manifest.is_file():
            self.skipTest('Pinned real material absent; no synthetic admission substitute')
        row=json.loads(manifest.read_bytes())['evaluator_rows']['pytest-dev__pytest-9359']
        task=prepare_native_task(row,expected_row_sha256='813cadb1e7f7b57eb4a4719f2ca6da3c40af550ce9964d7220cf8c2bca16eb7f')
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve();generation=root/'G';shutil.copytree(baseline,generation)
            frozen=freeze_candidate(baseline,generation,candidate.fixed_policy(),root/'snapshot')
            self.assertTrue(frozen.ok,frozen.error_code)
            with lease_owner(root/'owner',timeout_seconds=300) as lease:
                prepared=candidate.prepare_candidate(frozen.snapshot,candidate.fixed_policy(),baseline_root=baseline,
                    task=task,test_patch=row['test_patch'].encode(),directory=root/'prepared',execution_deadline=lease['deadline'])
                calls=[]
                def rpc(*args,**kwargs):
                    calls.append(args)
                    if args==('image','inspect',IMAGE):
                        data=[{'RepoDigests':[IMAGE],'Os':'linux','Architecture':'amd64','Id':'sha256:'+'a'*64}]
                        return subprocess.CompletedProcess(args,0,json.dumps(data).encode(),b'')
                    if args[0]=='create':raise subprocess.TimeoutExpired(['docker','create'],1)
                    raise ForbiddenRPC()
                with patch.object(owner,'command',side_effect=rpc),patch('subprocess.Popen',side_effect=ForbiddenRPC()):
                    result=observe(prepared,lease,execution_deadline=lease['deadline'])
                    self.assertEqual(result['status'],'ERROR');self.assertTrue(result['creation_unknown'])
                    self.assertFalse(result['cleanup_complete']);self.assertTrue(lease['closed'])
                    before=(prepared.directory/'observation.json').read_bytes()
                    with self.assertRaises(ValueError):observe(prepared,lease,execution_deadline=lease['deadline'])
                    self.assertEqual((prepared.directory/'observation.json').read_bytes(),before)
            with patch.object(owner,'command',side_effect=ForbiddenRPC()):
                recovery=recover_pytest(root/'owner')
            self.assertEqual(recovery['status'],'UNKNOWN');self.assertFalse(recovery['restart_permitted'])
            self.assertEqual([c[0] for c in calls],['image','create'])

    def test_absolute_deadline_is_required_before_import_or_rpc(self):
        from agent.evaluation import native_nontls_container as shared
        from agent.evaluation.native_nontls_profile import PYTEST9359
        with patch.object(shared.importlib, 'import_module', side_effect=ForbiddenRPC()):
            with self.assertRaisesRegex(ValueError, 'pytest_execution_deadline_required'):
                shared.observe(object(), {}, pins=PYTEST9359)

    def test_foreign_material_never_creates_and_empty_owner_is_cleaned(self):
        with tempfile.TemporaryDirectory() as temporary:
            with lease_owner(Path(temporary)/'owner', timeout_seconds=60) as lease:
                with patch('subprocess.run', side_effect=ForbiddenRPC()), patch('subprocess.Popen', side_effect=ForbiddenRPC()):
                    result=observe(object(), lease, execution_deadline=time.monotonic()+30)
                self.assertEqual(result['status'], 'REJECTED')
                self.assertFalse(result['execution_started'])
                self.assertTrue(result['cleanup_complete'])
                self.assertEqual(lease['containers'], [])

    def test_expired_outer_end_refuses_before_material_validation(self):
        from agent.evaluation.native_pytest import candidate
        with tempfile.TemporaryDirectory() as temporary:
            with lease_owner(Path(temporary)/'owner', timeout_seconds=60) as lease:
                original=lease['_deadlines']
                with patch.object(candidate, 'validate_candidate_inputs', side_effect=ForbiddenRPC()), \
                        patch('subprocess.run', side_effect=ForbiddenRPC()):
                    result=observe(object(), lease, execution_deadline=time.monotonic()-1)
                self.assertEqual(result['status'], 'REJECTED')
                self.assertFalse(result['execution_started'])
                self.assertTrue(result['cleanup_complete'])
                self.assertEqual(lease['_deadlines'], original)
