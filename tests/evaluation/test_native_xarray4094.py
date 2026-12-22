import tempfile
import unittest
from pathlib import Path


class Xarray4094MountTests(unittest.TestCase):
    def test_pandas_preflight_rejects_unreviewed_sources_and_other_profiles(self):
        import os
        from agent.evaluation.native_nontls_container import observe as dispatch
        from agent.evaluation.native_nontls_profile import CANONICAL_NOTLS_PROFILES, XARRAY4094
        from agent.evaluation.native_xarray4094 import pandas_bind, verify_projection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data = root / 'projection'
            data.mkdir()
            (data / 'unreviewed.so').write_bytes(b'unreviewed')
            self.assertEqual(pandas_bind(XARRAY4094, data),
                f'type=bind,source={data},target=/trusted-pandas,readonly,bind-propagation=rprivate')
            with self.assertRaisesRegex(ValueError, 'projection_changed'):
                verify_projection(XARRAY4094, data)
            for pins in CANONICAL_NOTLS_PROFILES:
                if pins is not XARRAY4094:
                    with self.subTest(profile=pins.key), self.assertRaisesRegex(ValueError, 'pandas_only'):
                        dispatch(None, {}, pins=pins, pandas_root=data)
            alias = root / 'alias'
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(data), str(alias))
            else:
                alias.symlink_to(data, target_is_directory=True)
            try:
                for path in (alias, alias / 'nested', Path('relative'), data / '..',
                             root / 'a,target=/other', data / 'unreviewed.so'):
                    with self.subTest(path=path), self.assertRaises(ValueError):
                        pandas_bind(XARRAY4094, path)
            finally:
                alias.rmdir() if os.name == 'nt' else alias.unlink()

    def test_pandas_live_mount_must_be_readonly_executable_and_single(self):
        from agent.evaluation.native_xarray4094 import verify_mountinfo

        row = b'47 33 8:1 /pandas /trusted-pandas ro,nosuid,nodev - ext4 /dev/sda rw\n'
        verify_mountinfo(row)
        for changed in (b'', row + row, row.replace(b'ro,', b'rw,'),
                        row.replace(b'ro,', b'ro,noexec,'), row.replace(b' - ', b' shared:7 - '),
                        row + row.replace(b'/trusted-pandas ', b'/trusted-pandas/sub ')):
            with self.subTest(data=changed), self.assertRaises(ValueError):
                verify_mountinfo(changed)
