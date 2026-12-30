"""Public, data-only acceptance for repository candidate snapshots."""

from pathlib import Path
import hashlib
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch


class RepositoryCandidateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.baseline, self.generation = self.root / "B", self.root / "G"
        self.baseline.mkdir(); self.generation.mkdir()
        for root in (self.baseline, self.generation):
            (root / "src").mkdir()
            (root / "src/a.py").write_bytes(b"a=1\r\n")

    def freeze(self, policy=None, destination=None):
        from agent.evaluation.repository_candidate import CandidatePolicy, freeze_candidate
        return freeze_candidate(self.baseline, self.generation, policy or CandidatePolicy(),
                                destination or self.root / "snapshot")

    def test_complete_tree_keeps_windows_executable_suffix_bytes(self):
        for root in (self.baseline,self.generation):
            (root/'docs').mkdir()
            for suffix in ('bat','cmd','exe','com'):
                (root/'docs'/('source.'+suffix)).write_bytes(b'authored byte-only fixture\n')
        (self.generation/'src/a.py').write_bytes(b'a=2\r\n')
        result=self.freeze()
        self.assertTrue(result.ok,result)
        for suffix in ('bat','cmd','exe','com'):
            self.assertEqual((result.snapshot.root/'docs'/('source.'+suffix)).read_bytes(),
                             b'authored byte-only fixture\n')

    def test_two_edits_are_in_the_same_complete_frozen_tree(self):
        from agent.evaluation.repository_candidate import CandidatePolicy, freeze_candidate

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline, generation = root / "B", root / "G"
            baseline.mkdir(); generation.mkdir()
            for name, old, new in (("a.py", "a=1\n", "a=2\n"), ("b.py", "b=1\n", "b=3\n"),
                                   ("README.md", "unchanged\n", "unchanged\n")):
                (baseline / name).write_bytes(old.encode())
                (generation / name).write_bytes(new.encode())
            result = freeze_candidate(baseline, generation, CandidatePolicy(), root / "snapshot")
            self.assertTrue(result.ok, result)
            self.assertEqual([item.path for item in result.snapshot.changes], ["a.py", "b.py"])
            self.assertEqual((root / "snapshot/README.md").read_bytes(), b"unchanged\n")
            self.assertEqual((root / "snapshot/a.py").read_bytes(), b"a=2\n")
            for entry in result.snapshot.entries:
                data = (root / "snapshot" / entry.path).read_bytes()
                self.assertEqual(entry.sha256, hashlib.sha256(data).hexdigest())
                self.assertEqual(entry.size, len(data))
            self.assertEqual(result.snapshot.patch_sha256, hashlib.sha256(result.snapshot.patch).hexdigest())
            self.assertEqual(result.snapshot.tree_sha256, hashlib.sha256(result.snapshot.manifest_bytes).hexdigest())

    def test_create_nested_source_and_leave_unchanged_binary_bytes_intact(self):
        (self.generation / "src/new").mkdir()
        (self.generation / "src/new/b.py").write_bytes("值=2\n".encode())
        for root in (self.baseline, self.generation):
            (root / "image.dat").write_bytes(b"\xff\x00")
        result = self.freeze()
        self.assertTrue(result.ok, result)
        self.assertEqual([(c.path, c.operation, c.before_sha256) for c in result.snapshot.changes],
                         [("src/new/b.py", "CREATE", None)])
        self.assertEqual((result.snapshot.root / "image.dat").read_bytes(), b"\xff\x00")

    def test_noop_snapshot_is_not_an_edit_and_tree_hash_is_deterministic(self):
        first = self.freeze()
        second = self.freeze(destination=self.root / "second")
        self.assertTrue(first.ok and second.ok)
        self.assertEqual(first.snapshot.changes, ())
        self.assertEqual(first.snapshot.patch, b"")
        self.assertEqual(first.snapshot.tree_sha256, second.snapshot.tree_sha256)

    def test_protected_oracle_credentials_and_vcs_entries_are_rejected(self):
        from agent.evaluation.repository_candidate import CandidatePolicy
        for name in (".env.local", ".git/config", "oracle/test_hidden.py"):
            path = self.generation / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"never publish")
            result = self.freeze(CandidatePolicy(protected_paths=("oracle",)))
            self.assertFalse(result.ok, name)
            self.assertEqual(result.error_code, "protected_path")
            self.assertFalse((self.root / "snapshot").exists())
            path.unlink()

    def test_edit_prefix_delete_and_changed_encoding_fail_closed(self):
        from agent.evaluation.repository_candidate import CandidatePolicy
        target = self.generation / "src/a.py"
        target.write_bytes(b"a=2\n")
        self.assertEqual(self.freeze(CandidatePolicy(editable_prefixes=("other",))).error_code, "edit_scope")
        target.unlink()
        self.assertEqual(self.freeze().error_code, "delete_unsupported")
        target.write_bytes(b"\xff")
        self.assertEqual(self.freeze().error_code, "changed_encoding")

    def test_entry_total_and_changed_byte_limits(self):
        from agent.evaluation.repository_candidate import CandidatePolicy
        (self.generation / "src/a.py").write_bytes(b"a=2\n")
        self.assertEqual(self.freeze(CandidatePolicy(max_entries=1)).error_code, "entry_limit")
        self.assertEqual(self.freeze(CandidatePolicy(max_total_bytes=1)).error_code, "byte_limit")
        self.assertEqual(self.freeze(CandidatePolicy(max_changed_bytes=1)).error_code, "changed_byte_limit")

    def test_policy_cannot_escape_and_existing_destination_is_preserved(self):
        from agent.evaluation.repository_candidate import CandidatePolicy
        for path in ("../src", "/src", "C:/src", "src/../src"):
            with self.assertRaises(ValueError):
                CandidatePolicy(editable_prefixes=(path,))
        with self.assertRaises(ValueError):
            CandidatePolicy(max_entries=True)
        self.assertEqual(self.freeze(destination=self.generation / "snapshot").error_code, "overlapping_roots")
        destination = self.root / "snapshot"
        destination.mkdir(); (destination / "keep").write_bytes(b"user")
        self.assertEqual(self.freeze().error_code, "destination_exists")
        self.assertEqual((destination / "keep").read_bytes(), b"user")

    def test_hardlink_and_directory_link_are_not_published(self):
        target = self.generation / "src/a.py"
        os.link(target, self.generation / "alias.py")
        self.assertEqual(self.freeze().error_code, "unsupported_file")
        (self.generation / "alias.py").unlink()
        link = self.generation / "outside"
        try:
            link.symlink_to(self.baseline, target_is_directory=True)
        except OSError:
            return  # Windows without symbolic-link privilege; hardlink rejection was still checked.
        self.assertEqual(self.freeze().error_code, "linked_entry")

    def test_source_change_during_snapshot_write_rejects_without_publication(self):
        original_open = Path.open
        def mutating_open(path, *args, **kwargs):
            if any(parent.name.startswith(".candidate-") for parent in path.parents):
                (self.generation / "src/a.py").write_bytes(b"a=concurrent\n")
            return original_open(path, *args, **kwargs)
        with patch.object(Path, "open", mutating_open):
            result = self.freeze()
        self.assertFalse(result.ok, result)
        self.assertEqual(result.error_code, "source_changed")
        self.assertFalse((self.root / "snapshot").exists())
        self.assertEqual(list(self.root.glob(".candidate-*")), [])

    def test_utf8_crlf_and_missing_final_newline_have_hashed_patch_evidence(self):
        (self.generation / "src/a.py").write_bytes("值=2".encode())
        result = self.freeze()
        self.assertTrue(result.ok, result)
        self.assertEqual((result.snapshot.root / "src/a.py").read_bytes(), "值=2".encode())
        self.assertIn(b"\\ No newline at end of file\n", result.snapshot.patch)
        (self.generation / "src/empty.py").write_bytes(b"")
        self.assertEqual(self.freeze(destination=self.root / "empty-snapshot").error_code, "empty_create_unsupported")

    def test_snapshot_write_fault_keeps_destination_absent_and_cleans_owned_stage(self):
        original_open = Path.open
        def failed_open(path, *args, **kwargs):
            if any(parent.name.startswith(".candidate-") for parent in path.parents):
                raise OSError("Authored output disk failure")
            return original_open(path, *args, **kwargs)
        with patch.object(Path, "open", failed_open):
            result = self.freeze()
        self.assertFalse(result.ok, result)
        self.assertEqual(result.error_code, "io_error")
        self.assertFalse((self.root / "snapshot").exists())
        self.assertEqual(list(self.root.glob(".candidate-*")), [])

    def test_windows_rename_retries_transient_permission_and_sharing_errors_until_success(self):
        from agent.evaluation import repository_candidate as rc

        for winerror, exc_type in ((5, PermissionError), (32, OSError), (33, OSError)):
            with self.subTest(winerror=winerror):
                destination = self.root / f"win-retry-{winerror}"
                original_rename = Path.rename
                attempts = {"count": 0}
                sleeps = []

                def flaky_rename(path, target):
                    if path.name.startswith(".candidate-"):
                        attempts["count"] += 1
                        if attempts["count"] <= 2:
                            err = exc_type(13, r"Access denied C:\Users\secret\sk-test")
                            err.winerror = winerror
                            raise err
                    return original_rename(path, target)

                with (
                    patch.object(rc, "_is_windows", return_value=True),
                    patch.object(Path, "rename", flaky_rename),
                ):
                    result = rc.freeze_candidate(
                        self.baseline,
                        self.generation,
                        rc.CandidatePolicy(),
                        destination,
                        rename_sleeper=sleeps.append,
                    )
                self.assertTrue(result.ok, result)
                self.assertEqual(attempts["count"], 3)
                self.assertEqual(len(sleeps), 2)
                self.assertGreater(sleeps[0], 0)
                self.assertGreater(sleeps[1], sleeps[0])
                self.assertEqual((destination / "src/a.py").read_bytes(), b"a=1\r\n")
                self.assertEqual(list(self.root.glob(".candidate-*")), [])

    def test_windows_rename_retry_exhaustion_cleans_staging_and_preserves_pathless_code(self):
        from agent.evaluation import repository_candidate as rc

        for winerror, exc_type in ((5, PermissionError), (32, OSError)):
            with self.subTest(winerror=winerror):
                destination = self.root / f"win-exhaust-{winerror}"
                attempts = {"count": 0}
                sleeps = []

                def always_fail(path, target):
                    if path.name.startswith(".candidate-"):
                        attempts["count"] += 1
                        err = exc_type(13, r"Locked C:\Users\secret\sk-leak-token")
                        err.winerror = winerror
                        raise err
                    raise AssertionError("unexpected rename")

                with (
                    patch.object(rc, "_is_windows", return_value=True),
                    patch.object(Path, "rename", always_fail),
                ):
                    result = rc.freeze_candidate(
                        self.baseline,
                        self.generation,
                        rc.CandidatePolicy(),
                        destination,
                        rename_sleeper=sleeps.append,
                    )
                self.assertFalse(result.ok)
                self.assertEqual(attempts["count"], 5)
                self.assertEqual(len(sleeps), 4)
                self.assertEqual(sleeps, sorted(sleeps))
                self.assertEqual(result.error_code, f"rename_io_error:winerror={winerror}")
                self.assertNotIn("C:", result.error_code)
                self.assertNotIn("sk-leak", result.error_code)
                self.assertFalse(destination.exists())
                self.assertEqual(list(self.root.glob(".candidate-*")), [])

    def test_windows_rename_never_retries_non_transient_or_posix_errors(self):
        from agent.evaluation import repository_candidate as rc

        cases = (
            ("nt", FileExistsError, 183, 17, "rename_io_error:winerror=183"),
            ("nt", FileNotFoundError, 2, 2, "rename_io_error:winerror=2"),
            ("nt", PermissionError, 19, 13, "rename_io_error:winerror=19"),
            ("nt", PermissionError, 1314, 13, "rename_io_error:winerror=1314"),
            ("posix", PermissionError, None, 13, "rename_io_error:errno=13"),
        )
        for os_name, exc_type, winerror, err_no, expected_code in cases:
            with self.subTest(os_name=os_name, exc=exc_type.__name__, winerror=winerror):
                destination = self.root / f"no-retry-{os_name}-{winerror}-{err_no}"
                attempts = {"count": 0}
                sleeps = []

                def fail_once(path, target):
                    if path.name.startswith(".candidate-"):
                        attempts["count"] += 1
                        err = exc_type(err_no, r"Denied D:\private\secret")
                        if winerror is not None:
                            err.winerror = winerror
                        raise err
                    raise AssertionError("unexpected rename")

                with (
                    patch.object(rc, "_is_windows", return_value=(os_name == "nt")),
                    patch.object(Path, "rename", fail_once),
                ):
                    result = rc.freeze_candidate(
                        self.baseline,
                        self.generation,
                        rc.CandidatePolicy(),
                        destination,
                        rename_sleeper=sleeps.append,
                    )
                self.assertFalse(result.ok)
                self.assertEqual(attempts["count"], 1)
                self.assertEqual(sleeps, [])
                self.assertEqual(result.error_code, expected_code)
                self.assertFalse(destination.exists())
                self.assertEqual(list(self.root.glob(".candidate-*")), [])


from agent.evaluation.repository_candidate import CandidatePolicy,freeze_candidate

class ImmutableCandidateTests(unittest.TestCase):
    def fixture(self,root):
        base=root/'base';base.mkdir();(base/'astropy_helpers').mkdir()
        (base/'astropy_helpers/helper.py').write_bytes(b'fixed helper\n')
        (base/'.gitmodules').write_bytes(b'fixed metadata\n');(base/'parent.py').write_bytes(b'old\n')
        shutil.copytree(base,root/'work');return base,root/'work'

    def test_unchanged_immutable_subtree_allows_parent_edit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);base,work=self.fixture(root);(work/'parent.py').write_bytes(b'new\n')
            result=freeze_candidate(base,work,CandidatePolicy(immutable_paths=('astropy_helpers','.gitmodules')),root/'snapshot')
            self.assertTrue(result.ok,result.error_code)
            self.assertEqual((root/'snapshot/astropy_helpers/helper.py').read_bytes(),b'fixed helper\n')
            self.assertEqual([c.path for c in result.snapshot.changes],['parent.py'])

    def test_immutable_edit_create_delete_and_rename_are_refused(self):
        for operation in ('edit','metadata','create','mkdir','delete','rename'):
            with self.subTest(operation=operation),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);base,work=self.fixture(root)
                if operation=='edit':(work/'astropy_helpers/helper.py').write_bytes(b'tampered')
                elif operation=='metadata':(work/'.gitmodules').write_bytes(b'tampered')
                elif operation=='create':(work/'astropy_helpers/new.py').write_bytes(b'new')
                elif operation=='mkdir':(work/'astropy_helpers/newdir').mkdir()
                elif operation=='delete':(work/'astropy_helpers/helper.py').unlink()
                else:(work/'astropy_helpers/helper.py').rename(work/'astropy_helpers/renamed.py')
                result=freeze_candidate(base,work,CandidatePolicy(immutable_paths=('astropy_helpers','.gitmodules')),root/'snapshot')
                self.assertFalse(result.ok);self.assertFalse((root/'snapshot').exists())

    def test_existing_hidden_protected_paths_still_refuse_presence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);base,work=self.fixture(root)
            result=freeze_candidate(base,work,CandidatePolicy(protected_paths=('astropy_helpers',)),root/'snapshot')
            self.assertFalse(result.ok);self.assertEqual(result.error_code,'protected_path')

    def test_immutable_case_rename_and_hardlink_alias_are_refused(self):
        for operation in ('case-rename','hardlink'):
            with self.subTest(operation=operation),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);base,work=self.fixture(root)
                if operation=='case-rename':
                    (work/'.gitmodules').rename(work/'temporary-name')
                    (work/'temporary-name').rename(work/'.GITMODULES')
                else:os.link(work/'parent.py',work/'astropy_helpers/new.py')
                result=freeze_candidate(base,work,CandidatePolicy(immutable_paths=('astropy_helpers','.gitmodules')),root/'snapshot')
                self.assertFalse(result.ok);self.assertFalse((root/'snapshot').exists())


if __name__ == "__main__":
    unittest.main()
