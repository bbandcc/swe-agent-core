"""Fixed source export data validation; no Docker command is available here."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from agent.evaluation.native_pytest.export import materialize_export
from agent.evaluation.native_pytest import profile
from agent.evaluation.native_pytest.profile import SOURCE,BASELINE
from agent.evaluation.native_pytest.view import publish_view
from agent.evaluation.repository_observer import tree_fingerprint


class PytestExportTests(unittest.TestCase):
    def test_parent_mkdir_expiry_stops_before_writing_pinned_source(self):
        class ForbiddenWrite(BaseException):pass
        project=Path(__file__).resolve().parents[2]
        payload_path=project/'.research-cache/pytest9359-consumer-8738280db47b/export-2a712d45e7d5/source-payload.json'
        if not payload_path.is_file():self.skipTest('Pinned source payload absent; no synthetic identity substitute')
        payload=json.loads(payload_path.read_bytes())['payload']
        with tempfile.TemporaryDirectory() as temporary:
            destination=Path(temporary)/'source';clock=[100.0];opened=[];mkdir=Path.mkdir;open_file=Path.open
            def delayed(path,*args,**kwargs):
                value=mkdir(path,*args,**kwargs)
                if path.is_relative_to(destination) and kwargs.get('parents'):clock[0]=102.0
                return value
            def guarded(path,*args,**kwargs):
                if path.is_relative_to(destination):opened.append(path);raise ForbiddenWrite()
                return open_file(path,*args,**kwargs)
            with patch.object(profile.time,'monotonic',side_effect=lambda:clock[0]),\
                    patch.object(Path,'mkdir',delayed),patch.object(Path,'open',guarded):
                with self.assertRaisesRegex(ValueError,'pytest_data_deadline'):
                    materialize_export(payload,destination,execution_deadline=101.0)
            self.assertEqual(opened,[]);self.assertFalse(any(p.is_file() for p in destination.rglob('*')))

    def test_foreign_or_expired_payload_never_creates_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination=Path(temporary)/'source'
            for payload in ({},{'tree_sha256':'0'*64,'files':[]},
                    {'tree_sha256':SOURCE,'files':[['../escape',''] for _ in range(623)]}):
                with self.assertRaises(ValueError):
                    materialize_export(payload,destination,execution_deadline=time.monotonic()+30)
            self.assertFalse(destination.exists())
            with self.assertRaisesRegex(ValueError,'pytest_data_deadline'):
                materialize_export({},destination,execution_deadline=time.monotonic()-1)

    def test_pinned_full_source_materializes_then_publishes_exact_460_file_view(self):
        project=Path(__file__).resolve().parents[2]
        payload_path=project/'.research-cache/pytest9359-consumer-8738280db47b/export-2a712d45e7d5/source-payload.json'
        if not payload_path.is_file():self.skipTest('Pinned source payload absent; no network fallback')
        payload=json.loads(payload_path.read_bytes())['payload'];end=time.monotonic()+300
        with tempfile.TemporaryDirectory() as temporary,patch('subprocess.run',side_effect=AssertionError('data only')):
            root=Path(temporary);source=materialize_export(payload,root/'source',execution_deadline=end)
            self.assertEqual(sum(p.is_file() for p in source.rglob('*')),623)
            view=publish_view(source,root/'view',execution_deadline=end)
            self.assertEqual(sum(p.is_file() for p in view.rglob('*')),460)
            self.assertEqual(tree_fingerprint(view),BASELINE)
