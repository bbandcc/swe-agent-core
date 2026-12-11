"""Public guest filesystem seam; no native execution or author admission."""
from copy import deepcopy
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from agent.evaluation.native_xarray4493 import runtime


class GuestWorktreeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.source_root = self.root / 'source'
        self.candidate_root = self.root / 'candidate'
        self.parent = self.root / 'private'
        for root in (self.source_root, self.candidate_root, self.parent):
            root.mkdir(mode=0o700)
        self.source = {'pkg/a.py': b'a = 1\n', 'pkg/nested/b.txt': b'fixture\n'}
        self.candidate = {'pkg/a.py': b'a = 2\n'}
        for root, files in ((self.source_root, self.source), (self.candidate_root, self.candidate)):
            for name, data in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        self.destination = self.parent / 'work'

    def materialize(self, source=None, candidate=None, destination=None, roots=None):
        return runtime.materialize_worktree(
            self.source if source is None else source,
            self.candidate if candidate is None else candidate,
            self.destination if destination is None else destination,
            source_roots=(self.source_root, self.candidate_root) if roots is None else roots)

    def test_readonly_inputs_produce_exact_writable_private_tree(self):
        before = deepcopy((self.source, self.candidate))
        source_views = [runtime.inventory(root) for root in (self.source_root, self.candidate_root)]
        readonly = []
        for root in (self.source_root, self.candidate_root):
            paths = [root, *root.rglob('*')]
            for path in paths:
                path.chmod(0o555 if path.is_dir() else 0o444)
                readonly.append((path, stat.S_IMODE(path.stat().st_mode)))
        def restore():
            for path, _ in readonly:
                path.chmod(0o700 if path.is_dir() else 0o600)
        self.addCleanup(restore)
        merged, identity = self.materialize()
        self.assertEqual(merged, {**self.source, **self.candidate})
        self.assertEqual((merged, identity), runtime.inventory(self.destination))
        self.assertEqual((self.source, self.candidate), before)
        self.assertEqual([runtime.inventory(root) for root in (self.source_root, self.candidate_root)], source_views)
        self.assertEqual([(p, stat.S_IMODE(p.stat().st_mode)) for p, _ in readonly], readonly)
        if os.name != 'nt':
            for path in (self.destination, *self.destination.rglob('*')):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if path.is_dir() else 0o600)
        (self.destination / 'pkg/a.py').write_bytes(b'editable\n')
        (self.destination / 'pkg/new.py').write_bytes(b'new\n')
        self.assertEqual((self.source_root / 'pkg/a.py').read_bytes(), self.source['pkg/a.py'])

    def test_noncanonical_or_nonportable_names_are_refused_before_creation(self):
        for name in ('../escape','/absolute','pkg/../a.py','pkg//a.py','pkg/./a.py',
                     'pkg\\a.py','pkg/stream:bad','pkg/NUL/file.py','pkg/trailing./a.py','C:relative',''):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):self.materialize(source={name:b'x'},candidate={})
                self.assertFalse(self.destination.exists())

    def test_candidate_cannot_add_paths_and_file_directory_conflicts_are_refused(self):
        with self.assertRaises(ValueError):self.materialize(candidate={'pkg/added.py':b'x'})
        with self.assertRaises(ValueError):self.materialize(source={'pkg':b'x','pkg/a.py':b'x'},candidate={})
        self.assertFalse(self.destination.exists())

    def test_limits_and_wrong_data_types_are_refused_before_creation(self):
        oversized=b'x'*(24*1024*1024+1)
        large=oversized[:-1]
        for source in ({'a':oversized},{'a':bytearray(b'x')},{i:b'x' for i in range(2)},
                       {f'd{i}/file':b'x' for i in range(4100)},
                       {str(i):large for i in range(7)}):
            with self.subTest(keys=len(source)):
                with self.assertRaises(ValueError):self.materialize(source=source,candidate={})
                self.assertFalse(self.destination.exists())

    def test_existing_target_and_overlapping_roots_are_untouched(self):
        self.destination.mkdir();marker=self.destination/'keep';marker.write_bytes(b'keep')
        with self.assertRaises(ValueError):self.materialize()
        self.assertEqual(marker.read_bytes(),b'keep')
        for target,roots in ((self.source_root/'new',(self.source_root,self.candidate_root)),
                             (self.root/'new',(self.source_root,self.source_root))):
            with self.subTest(target=str(target)):
                with self.assertRaises(ValueError):self.materialize(destination=target,roots=roots)
                self.assertFalse(target.exists())

    def test_symlink_destination_is_refused_without_writing_its_target(self):
        alias=self.parent/'alias';other=self.root/'unrelated';other.mkdir()
        try:alias.symlink_to(other,target_is_directory=True)
        except OSError as error:
            if getattr(error,'winerror',None)==1314:self.skipTest('ordinary symlink privilege unavailable')
            raise
        try:
            with self.assertRaises(ValueError):self.materialize(destination=alias/'new')
            self.assertEqual(list(other.iterdir()),[])
        finally:alias.unlink()

    def test_write_failure_propagates_and_never_changes_inputs(self):
        before=[runtime.inventory(root) for root in (self.source_root,self.candidate_root)]
        original_open=os.open
        def denied(path,*args,**kwargs):
            if Path(path).is_relative_to(self.destination):raise PermissionError('injected write refusal')
            return original_open(path,*args,**kwargs)
        with patch.object(os,'open',denied):
            with self.assertRaises(PermissionError):self.materialize()
        self.assertEqual([runtime.inventory(root) for root in (self.source_root,self.candidate_root)],before)

    def test_post_write_byte_drift_is_refused(self):
        original_read=Path.read_bytes
        def drift(path):
            data=original_read(path)
            return b'?'*len(data) if path.is_relative_to(self.destination) else data
        with patch.object(Path,'read_bytes',drift):
            with self.assertRaisesRegex(ValueError,'guest_worktree_post_audit'):self.materialize()

    def test_binary_and_line_endings_are_preserved(self):
        data=b'\x00\xff\r\nlast\n'
        self.materialize(source={'data.bin':data},candidate={})
        self.assertEqual((self.destination/'data.bin').read_bytes(),data)


if __name__ == '__main__':
    unittest.main(verbosity=2)
