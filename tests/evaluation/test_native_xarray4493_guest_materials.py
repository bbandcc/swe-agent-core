"""Guest data checks only; synthetic bytes never grant native execution admission."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent.evaluation.native_xarray4493.runtime import inventory, validate_materials


class XarrayGuestMaterialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name) / 'materials'
        cls.root.mkdir()
        cls.manifest = {}
        # The fixed guest cardinalities, with deliberately synthetic one-byte data.
        data_sha = '2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881'
        for folder, count in (('source', 266), ('deps', 2494), ('binary', 1510)):
            directory = cls.root / folder / 'package' / 'nested'
            directory.mkdir(parents=True)
            cls.manifest[folder] = {}
            for number in range(count):
                name = f'package/nested/{number:04}.data'
                (cls.root / folder / name).write_bytes(b'x')
                cls.manifest[folder][name] = data_sha
        data = json.dumps(cls.manifest, sort_keys=True).encode()
        (cls.root / 'manifest.json').write_bytes(data)
        cls.expected_manifest = hashlib.sha256(data).hexdigest()

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def validate(self):
        return validate_materials(self.root, self.expected_manifest)

    def test_complete_data_manifest_validates(self):
        self.assertEqual(self.validate(), self.manifest)

    def test_modified_bytes_are_refused_in_every_projection(self):
        for folder in self.manifest:
            with self.subTest(folder=folder):
                target = self.root / folder / 'package/nested/0000.data'
                target.write_bytes(b'y')
                try:
                    with self.assertRaisesRegex(ValueError, 'guest_material_bytes'):
                        self.validate()
                finally:
                    target.write_bytes(b'x')

    def test_missing_file_is_refused(self):
        target = self.root / 'source/package/nested/0000.data'
        target.unlink()
        try:
            with self.assertRaisesRegex(ValueError, 'guest_material_bytes'):
                self.validate()
        finally:
            target.write_bytes(b'x')

    def test_extra_file_is_refused(self):
        target = self.root / 'source/package/unlisted.data'
        target.write_bytes(b'x')
        try:
            with self.assertRaisesRegex(ValueError, 'guest_material_bytes'):
                self.validate()
        finally:
            target.unlink()

    def test_extra_empty_directory_is_refused_in_every_projection(self):
        for folder in self.manifest:
            with self.subTest(folder=folder):
                target = self.root / folder / 'package/empty'
                target.mkdir()
                try:
                    with self.assertRaisesRegex(ValueError, 'guest_material_directories'):
                        self.validate()
                finally:
                    target.rmdir()

    def test_hardlinked_file_is_refused(self):
        target = self.root / 'source/package/nested/0000.data'
        alias = Path(self.temporary.name) / 'hardlink.data'
        os.link(target, alias)
        try:
            with self.assertRaisesRegex(ValueError, 'guest_inventory_limit'):
                self.validate()
        finally:
            alias.unlink()

    def test_symlink_is_refused(self):
        alias = self.root / 'source/package/link.data'
        try:
            alias.symlink_to(self.root / 'source/package/nested/0000.data')
        except (NotImplementedError, OSError) as error:
            if isinstance(error, NotImplementedError) or getattr(error, 'winerror', None) == 1314:
                self.skipTest('OS cannot create a real symlink; no junction substituted')
            raise
        try:
            with self.assertRaisesRegex(ValueError, 'guest_inventory_path'):
                self.validate()
        finally:
            alias.unlink()

    def test_manifest_hash_is_checked(self):
        with self.assertRaisesRegex(ValueError, 'guest_material_manifest'):
            validate_materials(self.root, '0' * 64)

    def test_read_permission_failure_is_not_accepted(self):
        target = self.root / 'source/package/nested/0000.data'
        read_bytes = Path.read_bytes
        def denied_read(path):
            if path == target:
                raise PermissionError('simulated material read EACCES')
            return read_bytes(path)
        # Filesystem fault injection, not proof of Linux ACL enforcement.
        with patch.object(Path, 'read_bytes', denied_read):
            with self.assertRaises(PermissionError):
                self.validate()

    def test_public_inventory_preserves_directory_digest_and_size_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'nested').mkdir()
            (root / 'nested/file').write_bytes(b'x')
            # Literal serialized contract includes directories as well as files.
            expected = b'[["nested/file","2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881",1],["nested","directory"]]'
            self.assertEqual(inventory(root), ({'nested/file': b'x'}, hashlib.sha256(expected).hexdigest()))
            with self.assertRaisesRegex(ValueError, 'guest_inventory_limit'):
                inventory(root, max_bytes=0)


if __name__ == '__main__':
    unittest.main()
