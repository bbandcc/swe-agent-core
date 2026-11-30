"""Synthetic data contract tests; not material or execution admission."""
import copy
import hashlib
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from agent.evaluation.native_pytest.candidate import PreparedPytestCandidate
from agent.evaluation.native_pytest.result import validate_guest


class GuestDataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.prepared = PreparedPytestCandidate(self.root, self.root/'B', None, None,
            'a'*64, 'b'*64, 'c'*64, 'd'*64)
        self.origins = {}
        for name, path, kind in (
                ('pytest', 'pytest/__init__.py', 'file'),
                ('_pytest', '_pytest/__init__.py', 'file'),
                ('pytest.collect', 'pytest/collect.py', 'compat-proxy-defined-in-source')):
            data = ('# synthetic data for '+name+'\n').encode()
            target = self.prepared.inputs/'candidate/src'/path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self.origins[name] = {'path': '/tmp/work/src/'+path,
                'sha256': hashlib.sha256(data).hexdigest(), 'origin_kind': kind}
        self.guest = {'phase': 'completed', 'candidate_import_verified': True,
            'cleanup_children': True, 'source_unchanged': True, 'remaining_namespace_pids': [],
            'candidate_sha256': 'a'*64, 'environment_sha256': 'b'*64,
            'exit_code': 0, 'native_log': 'synthetic log',
            'origin_before': self.origins, 'origin_after': copy.deepcopy(self.origins)}
        self.deadline = time.monotonic()+30

    def test_complete_origins_and_exact_proxy_data_are_accepted_without_execution(self):
        validate_guest(self.prepared, self.guest, execution_deadline=self.deadline)

    def test_lifecycle_identity_and_namespace_faults_are_rejected(self):
        faults = {'phase': 'test', 'candidate_import_verified': False,
            'cleanup_children': False, 'source_unchanged': False, 'remaining_namespace_pids': [2],
            'candidate_sha256': 'e'*64, 'environment_sha256': 'f'*64,
            'exit_code': False, 'native_log': None}
        for field, value in faults.items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                guest = copy.deepcopy(self.guest)
                guest[field] = value
                validate_guest(self.prepared, guest, execution_deadline=self.deadline)

    def test_missing_origin_foreign_bytes_and_proxy_alias_are_rejected(self):
        for fault in ('missing', 'bytes', 'path', 'proxy', 'backslash'):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                guest = copy.deepcopy(self.guest)
                origins = guest['origin_after']
                if fault == 'missing': del origins['_pytest']
                elif fault == 'bytes': origins['pytest']['sha256'] = '0'*64
                elif fault == 'path': origins['pytest']['path'] = '/testbed/src/pytest/__init__.py'
                elif fault == 'proxy': origins['_pytest']['origin_kind'] = 'compat-proxy-defined-in-source'
                else: origins['pytest']['path'] = '/tmp/work/src/pytest\\__init__.py'
                validate_guest(self.prepared, guest, execution_deadline=self.deadline)

    def test_expired_entry_and_read_consuming_deadline_are_rejected(self):
        with self.assertRaises(ValueError):
            validate_guest(self.prepared, self.guest, execution_deadline=time.monotonic()-1)
        original = Path.read_bytes
        def read(path):
            result = original(path)
            time.sleep(.02)
            return result
        with patch.object(Path, 'read_bytes', read), self.assertRaises(ValueError):
            validate_guest(self.prepared, self.guest, execution_deadline=time.monotonic()+.01)


if __name__ == '__main__': unittest.main()
