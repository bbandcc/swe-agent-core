"""Xarray C2 fixed projection material boundary, never package installation."""
from pathlib import Path
import tempfile
import time
import unittest
from agent.evaluation.native_xarray4493.materials import validate_materials

class Xarray4493MaterialTests(unittest.TestCase):
    def test_unlisted_entry_is_refused_before_its_content_is_opened(self):
        import json
        from unittest.mock import patch
        manifest=Path(__file__).resolve().parents[2]/'.research-cache/x4a-e9a64ab917/i/manifest.json'
        if not manifest.is_file():self.skipTest('Fixed manifest absent; no synthetic admission')
        data=manifest.read_bytes();first=next(iter(json.loads(data)))
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);(root/'manifest.json').write_bytes(data);(root/first).mkdir()
            foreign=root/first/'not-in-the-fixed-manifest.py';foreign.write_bytes(b'never open this payload')
            read=Path.read_bytes
            def bounded_read(path):
                if path==foreign:raise AssertionError('unlisted content was opened')
                return read(path)
            with patch.object(Path,'read_bytes',bounded_read):
                with self.assertRaisesRegex(ValueError,'complete_material_inventory_identity'):
                    validate_materials(root,execution_deadline=time.monotonic()+30)

    def test_expired_or_foreign_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);(root/'manifest.json').write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError,'xarray4493_data_deadline'):
                validate_materials(root,execution_deadline=time.monotonic()-1)
            with self.assertRaisesRegex(ValueError,'fixed_material_manifest_identity'):
                validate_materials(root,execution_deadline=time.monotonic()+10)

    def test_material_root_inventory_is_exact_for_execution(self):
        root=Path(__file__).resolve().parents[2]/'.research-cache/x4a-e9a64ab917/i'
        if not root.is_dir():self.skipTest('Fixed material absent')
        with self.assertRaisesRegex(ValueError,'material_root_inventory'):
            validate_materials(root,execution_deadline=time.monotonic()+120,strict_layout=True)

    def test_fixed_material_all_files_validate_without_dependency_import(self):
        from unittest.mock import patch
        root=Path(__file__).resolve().parents[2]/'.research-cache/x4a-e9a64ab917/i'
        if not root.is_dir():self.skipTest('Fixed material absent')
        with patch('subprocess.run',side_effect=AssertionError('data only')):
            manifest=validate_materials(root,execution_deadline=time.monotonic()+120)
        self.assertEqual({n:len(v) for n,v in manifest.items()},{'source':266,'deps':2494,'binary':1510})
    def test_private_fixed_projection_copy_and_mutation_refusal(self):
        import os
        from agent.evaluation.native_xarray4493.materials import copy_materials
        root=Path(__file__).resolve().parents[2]/'.research-cache/x4a-e9a64ab917/i'
        if not root.is_dir():self.skipTest('Fixed material absent')
        with tempfile.TemporaryDirectory() as t:
            end=time.monotonic()+300;destination=Path(t)/'materials'
            copy_materials(root,destination,execution_deadline=end)
            self.assertEqual({p.name for p in destination.iterdir()},{'source','deps','binary','manifest.json'})
            self.assertFalse((destination/'build.py').exists())
            target=destination/'deps/dask/__init__.py';original=target.read_bytes()
            for variant in ('extra','missing','modified','hardlink','junction'):
                with self.subTest(variant=variant):
                    extra=destination/'deps/unexpected.py';backup=Path(t)/'backup';alias=destination/'deps/alias'
                    if variant=='extra':extra.write_bytes(b'extra')
                    elif variant=='missing':target.unlink()
                    elif variant=='modified':target.write_bytes(original+b'\n')
                    elif variant=='hardlink':os.link(target,backup)
                    elif os.name=='nt':
                        import _winapi
                        outside=Path(t)/'outside';outside.mkdir(exist_ok=True)
                        _winapi.CreateJunction(str(outside),str(alias))
                    else:alias.symlink_to(Path(t),target_is_directory=True)
                    try:
                        with self.assertRaises(ValueError):validate_materials(destination,execution_deadline=end,strict_layout=True)
                    finally:
                        if variant=='extra':extra.unlink()
                        elif variant in ('missing','modified'):target.write_bytes(original)
                        elif variant=='hardlink':backup.unlink()
                        else:alias.rmdir() if os.name=='nt' else alias.unlink()
            validate_materials(destination,execution_deadline=end,strict_layout=True)
