"""Seaborn's fixed lease and container refusals never dispatch Docker."""
from dataclasses import replace
from pathlib import Path
import tempfile
import time
import json
import shutil
import subprocess
import unittest
from unittest.mock import patch
from agent.evaluation.native_nontls_profile import SEABORN3010,canonical_pins
from agent.evaluation.native_seaborn import lease_owner,recover_seaborn
from agent.evaluation.native_seaborn.container import observe


class ForbiddenRPC(BaseException):pass


class SeabornContainerGates(unittest.TestCase):
    def test_only_canonical_fixed_profile_is_accepted(self):
        self.assertIs(canonical_pins(SEABORN3010),SEABORN3010)
        with self.assertRaises(ValueError):canonical_pins(replace(SEABORN3010))

    def test_live_owner_lock_and_independent_cleanup_do_not_execute(self):
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=ForbiddenRPC()):
            path=Path(temporary)/'owner'
            with lease_owner(path) as lease:
                self.assertEqual(lease['task_id'],'mwaskom__seaborn-3010')
                self.assertEqual(recover_seaborn(path)['status'],'OWNER_ACTIVE')
            self.assertEqual(recover_seaborn(path)['status'],'CLEANED')
            self.assertEqual(recover_seaborn(path)['status'],'CLEANED')

    def test_missing_invalid_or_expired_deadline_refuses_without_rpc(self):
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=ForbiddenRPC()):
            with lease_owner(Path(temporary)/'owner') as lease:
                with self.assertRaisesRegex(ValueError,'seaborn_execution_deadline_required'):
                    observe(object(),lease)
                for end in (True,float('nan'),float('inf')):
                    with self.subTest(end=end),self.assertRaisesRegex(ValueError,'finite_execution_deadline_required'):
                        observe(object(),lease,execution_deadline=end)
                result=observe(object(),lease,execution_deadline=time.monotonic()-1)
                self.assertEqual(result['status'],'REJECTED')
                self.assertFalse(result['execution_started']);self.assertEqual(lease['containers'],[])

    def test_unknown_create_persists_and_replay_never_overwrites_case(self):
        from agent.evaluation import native_nontls_lease as owner
        from agent.evaluation.native_seaborn import candidate, recover_seaborn
        from agent.evaluation.native_seaborn.profile import IMAGE
        from agent.evaluation.native_task_spec import prepare_native_task
        from agent.evaluation.repository_candidate import freeze_candidate
        project=Path(__file__).resolve().parents[2]
        baseline=project/'.research-cache/sb-f2ad8d8220b3/b'
        manifest=project/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not baseline.is_dir() or not manifest.is_file():
            self.skipTest('Pinned real material absent; no synthetic admission substitute')
        row=json.loads(manifest.read_bytes())['evaluator_rows']['mwaskom__seaborn-3010']
        task=prepare_native_task(row,expected_row_sha256='f3063f8bf4f336c2b7ae5652e9388d1104aa9775e8932ca38cc635e0974f75cd')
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
                recovery=recover_seaborn(root/'owner')
            self.assertEqual(recovery['status'],'UNKNOWN');self.assertFalse(recovery['restart_permitted'])
            self.assertEqual([c[0] for c in calls],['image','create'])
