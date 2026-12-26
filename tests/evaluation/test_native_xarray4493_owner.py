"""Closed Xarray lease authority: original execution deadline never renews."""
import math
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from agent.evaluation.native_nontls_profile import XARRAY4493, FLASK4045, PYTEST9359, SEABORN3010, canonical_pins
from agent.evaluation import native_nontls_lease

class Xarray4493OwnerTests(unittest.TestCase):
    def test_only_new_xarray_owner_accepts_the_fixed_1800_second_horizon(self):
        now=900.046  # Subtracting this tick from now+1800 rounds above 1800.
        with tempfile.TemporaryDirectory() as t,patch('time.monotonic',return_value=now),patch.object(
                native_nontls_lease,'command',side_effect=AssertionError('No RPC for an empty owner')):
            end=now+1800
            with native_nontls_lease.lease_owner(Path(t)/'owner',pins=XARRAY4493,
                    timeout_seconds=1800,execution_deadline=end) as lease:
                self.assertEqual(lease['deadline'],end)
                self.assertEqual(lease['_deadlines'],(end,end+15))
            self.assertEqual(XARRAY4493.lease_limit_seconds,1800)
        with patch.object(Path,'mkdir',side_effect=AssertionError('no write')):
            for pins in (FLASK4045,PYTEST9359,SEABORN3010):
                self.assertEqual(pins.lease_limit_seconds,600)
                with self.subTest(profile=pins.key),self.assertRaises(ValueError):
                    with native_nontls_lease.lease_owner('unused',pins=pins,timeout_seconds=601):pass
            with self.assertRaisesRegex(ValueError,'original_xarray4493_deadline_required'):
                with native_nontls_lease.lease_owner('unused',pins=XARRAY4493,execution_deadline=time.monotonic()+1801):pass

    def test_existing_600_second_owner_cannot_extend_or_reopen(self):
        with tempfile.TemporaryDirectory() as t,patch.object(native_nontls_lease,'command',
                side_effect=AssertionError('No RPC after deadline tampering')):
            directory=Path(t)/'owner';end=time.monotonic()+600
            with native_nontls_lease.lease_owner(directory,pins=XARRAY4493,execution_deadline=end) as lease:
                original=(directory/'lease.json').read_bytes()
                lease['deadline']=end+600
                try:
                    with self.assertRaisesRegex(ValueError,'xarray4493_creation_not_permitted'):
                        native_nontls_lease.begin_container(lease,XARRAY4493.name_prefix+'a'*32,
                            directory/'inputs','sha256:'+'b'*64,pins=XARRAY4493)
                    self.assertEqual(lease['_deadlines'],(end,end+15))
                    self.assertEqual((directory/'lease.json').read_bytes(),original)
                finally:lease['deadline']=end
                with self.assertRaises(FileExistsError):
                    with native_nontls_lease.lease_owner(directory,pins=XARRAY4493,
                            timeout_seconds=1800,execution_deadline=end+600):pass
                self.assertEqual((directory/'lease.json').read_bytes(),original)

    def test_original_absolute_end_is_kept_and_recovery_never_grants_restart(self):
        with tempfile.TemporaryDirectory() as t:
            end=time.monotonic()+120
            with native_nontls_lease.lease_owner(Path(t)/'owner',pins=XARRAY4493,execution_deadline=end) as lease:
                self.assertEqual(lease['deadline'],end)
                self.assertEqual(lease['_deadlines'],(end,end+15))
                self.assertFalse(lease['closed'])
            report=native_nontls_lease.recover(Path(t)/'owner',pins=XARRAY4493)
            self.assertTrue(report['cleanup_complete'])
            self.assertFalse(report['restart_permitted'])

    def test_xarray_missing_expired_and_unbounded_deadline_refuse_before_mkdir(self):
        now=900.046
        with patch('time.monotonic',return_value=now),patch.object(Path,'mkdir',side_effect=AssertionError('no write')):
            for end in (None,True,math.inf,math.nan,now-1,now,math.nextafter(now+1800,math.inf)):
                with self.subTest(end=end),self.assertRaisesRegex(ValueError,'original_xarray4493_deadline_required'):
                    with native_nontls_lease.lease_owner('unused',pins=XARRAY4493,execution_deadline=end):pass

    def test_old_profiles_keep_original_resource_and_deadline_defaults(self):
        for pins in (FLASK4045,PYTEST9359,SEABORN3010):
            self.assertIs(canonical_pins(pins),pins)
            self.assertEqual(pins.memory_bytes,536870912)
            self.assertEqual(pins.tmpfs_spec,'/tmp:rw,nosuid,nodev,noexec,size=256m')
        self.assertEqual(XARRAY4493.memory_bytes,1073741824)
        self.assertEqual(XARRAY4493.tmpfs_spec,'/work:noexec,nosuid,nodev,size=256m,uid=65534,gid=65534,mode=700')
    def test_original_deadline_is_preserved_without_float_roundtrip(self):
        end=math.nextafter(float(2**20),0.0)
        with tempfile.TemporaryDirectory() as t,patch('time.monotonic',return_value=end-120):
            with native_nontls_lease.lease_owner(Path(t)/'owner',pins=XARRAY4493,execution_deadline=end) as lease:
                self.assertEqual(lease['deadline'],end)
