"""Offline unit and terminal-seal contracts for the fixed SymPy 14308 profile."""
import base64
from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tarfile
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from langgraph.checkpoint.sqlite import SqliteSaver

from agent.common.entities import AtomicTask, ImplementationPlan, ImplementationTask
from agent.developer.state import DeveloperStatus
from agent.editing import EditResult, EditStatus
from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation import native_sympy14308_materials as materials_mod
from agent.evaluation.native_nontls_profile import PYTEST9359, SYMPY14308
from agent.evaluation.native_runner import NativeAdmission
from agent.evaluation.native_sympy14308 import candidate, result as sympy_result, runtime
from agent.evaluation.native_sympy14308_materials import (
    PYTHON_VERSION,
    RUNTIME_IMAGE,
    Sympy14308Materials,
    freeze_materials,
)
from agent.evaluation.native_sympy14308_runner import CHECK_SECONDS, POLICY, NativeSympy14308Runner
from agent.evaluation.native_task_spec import NativeEnvironmentRequirements, NativeTaskSpec
from agent.evaluation.repository_candidate import freeze_candidate
from agent.evaluation.repository_observer import tree_fingerprint
from agent.graph import AgentState, create_workflow_graph
from agent.outcome import WorkflowOutcome
from agent.runtime import (
    AgentCodeRevision,
    AgentRevisionStatus,
    BudgetErrorCode,
    RunIdentity,
    StartRequest,
    WorkspaceIdentity,
    semantic_config_digest,
)
from agent.runtime.checkpointing import checkpoint_serializer
from agent.runtime.durable import DurableRunStatus, start_run
from agent.runtime.revision import WorkspaceRevision, WorkspaceRevisionReason
from agent.verification import (
    VerificationAttempt,
    VerificationCheckStatus,
    VerificationResult,
    VerificationSpec,
    VerificationSummary,
)
from tests.runtime._config_support import RunConfigTestCase
from tests.runtime.test_durable_runtime import structured_result


def _sha(data: bytes) -> str:
    return sha256(data).hexdigest()


def _encoded(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _synthetic_sympy_task() -> tuple[NativeTaskSpec, bytes]:
    test_patch = b"diff --git a/sympy/vector/tests/test_printing.py b/sympy/vector/tests/test_printing.py\n"
    f2p = ("test_pretty_print_unicode_v", "test_pretty_print_ascii_v")
    p2p = tuple(f"test_sympy_case_{i:03d}" for i in range(113))
    task = NativeTaskSpec(
        instance_id="sympy__sympy-14308",
        repository="sympy/sympy",
        version="1.1",
        base_commit="1" * 40,
        row_sha256="3" * 64,
        harness_commit="b8d53321b98c1193f9df999ff11d57ac5f5f551d",
        environment=NativeEnvironmentRequirements(
            "3.9",
            "testbed",
            ("python", "-m", "pip", "install", "-e", "."),
            ("prepared-repository", "isolated-package-environment", "guest-tmp-and-home"),
            ("mpmath:1.3.0",),
        ),
        test_argv=runtime.ARGV,
        test_environment=(("PYTHONWARNINGS", "ignore::UserWarning,ignore::SyntaxWarning"),),
        parser_id="sympy",
        test_files=("sympy/printing/pretty/tests/test_pretty.py", "sympy/vector/tests/test_printing.py"),
        directives=("sympy/printing/pretty/tests/test_pretty.py", "sympy/vector/tests/test_printing.py"),
        test_patch_sha256=_sha(test_patch),
        fail_to_pass=f2p,
        pass_to_pass=p2p,
    )
    return task, test_patch


def _valid_status_text(**overrides: str) -> str:
    fields = {
        "Uid": "65534 65534 65534 65534",
        "Gid": "65534 65534 65534 65534",
        "Groups": "65534",
        "NoNewPrivs": "1",
        "CapInh": "0000000000000000",
        "CapPrm": "0000000000000000",
        "CapEff": "0000000000000000",
        "CapBnd": "0000000000000000",
        "CapAmb": "0000000000000000",
    }
    fields.update(overrides)
    return "\n".join(f"{k}:\t{v}" for k, v in fields.items()) + "\n"


def _make_synthetic_sympy_repo(root: Path) -> None:
    (root / "sympy" / "vector").mkdir(parents=True)
    (root / "sympy" / "__init__.py").write_text("VERSION = '1.1'\n", encoding="utf-8")
    (root / "sympy" / "vector" / "vector.py").write_text("def fmt():\n    return 'old'\n", encoding="utf-8")
    (root / "sympy" / "vector" / "test_helper.py").write_text("X = 1\n", encoding="utf-8")
    (root / "sympy" / "data.txt").write_text("plain\n", encoding="utf-8")
    (root / "sympy" / "tests").mkdir()
    (root / "sympy" / "tests" / "test_basic.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")


def _write_tar(path: Path, entries: list[tuple[str, bytes | None, bytes]]) -> None:
    with tarfile.open(path, "w") as archive:
        for name, data, kind in entries:
            info = tarfile.TarInfo(name)
            info.type = kind
            if kind == tarfile.REGTYPE and data is not None:
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            else:
                info.linkname = "sympy/__init__.py"
                archive.addfile(info)


class Sympy14308RuntimeAndMaterialsTests(unittest.TestCase):
    def test_valid_edit_path_allows_package_python_and_rejects_tests_and_escapes(self):
        for valid in ("sympy/__init__.py", "sympy/printing/pretty/pretty.py", "sympy/vector/vector.py"):
            with self.subTest(valid=valid):
                self.assertTrue(runtime.valid_edit_path(valid))
        for invalid in (
            None,
            123,
            "",
            "other/foo.py",
            "SYMPY/vector.py",
            "sympy/../vector.py",
            "sympy/vector.txt",
            "sympy/tests/test_basic.py",
            "sympy/vector/tests/helper.py",
            "sympy/testing/runtests.py",
            "sympy/__pycache__/x.py",
            "sympy/conftest.py",
            "sympy/test_a.py",
            "sympy/a_test.py",
        ):
            with self.subTest(invalid=invalid):
                self.assertFalse(runtime.valid_edit_path(invalid))

    def test_validate_status_checks_nobody_and_zero_capabilities(self):
        self.assertTrue(runtime.validate_status(_valid_status_text()))
        self.assertTrue(runtime.validate_status(_valid_status_text(Groups="")))
        self.assertFalse(runtime.validate_status(_valid_status_text(Uid="0 0 0 0")))
        self.assertFalse(runtime.validate_status(_valid_status_text(NoNewPrivs="0")))
        self.assertFalse(runtime.validate_status(_valid_status_text(CapPrm="0000000000000001")))

    def test_unpack_extracts_safe_archive_and_rejects_unsafe_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            good_tar = root / "good.tar"
            _write_tar(good_tar, [("sympy/__init__.py", b"A = 1\n", tarfile.REGTYPE)])
            work_ok = root / "work-ok"
            with patch.object(runtime, "WORK", work_ok):
                runtime.unpack(good_tar)
            self.assertEqual((work_ok / "sympy" / "__init__.py").read_bytes(), b"A = 1\n")

            bad_cases = [
                ("absolute", [("/etc/passwd", b"x", tarfile.REGTYPE)]),
                ("parent", [("sympy/../escape.py", b"x", tarfile.REGTYPE)]),
                ("git", [(".git/config", b"x", tarfile.REGTYPE)]),
                ("symlink", [("sympy/link.py", None, tarfile.SYMTYPE)]),
                ("case_dup", [("sympy/a.py", b"1", tarfile.REGTYPE), ("sympy/A.py", b"2", tarfile.REGTYPE)]),
            ]
            for label, entries in bad_cases:
                with self.subTest(label=label):
                    tar_path = root / f"{label}.tar"
                    _write_tar(tar_path, entries)
                    with patch.object(runtime, "WORK", root / f"work-{label}"):
                        with self.assertRaisesRegex(ValueError, "Unsafe SymPy source archive member"):
                            runtime.unpack(tar_path)

    def test_apply_edits_applies_valid_and_rejects_invalid_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            _make_synthetic_sympy_repo(work)
            vec_path = work / "sympy" / "vector" / "vector.py"
            original = vec_path.read_bytes()
            updated = b"def fmt():\n    return 'new'\n"
            good_row = {
                "path": "sympy/vector/vector.py",
                "before": _sha(original),
                "after": _sha(updated),
                "content": base64.b64encode(updated).decode("ascii"),
            }
            with patch.object(runtime, "WORK", work):
                for index, batch in enumerate((
                    "not-a-list",
                    [good_row] * 65,
                    [{"path": "sympy/vector/vector.py"}],
                    [dict(good_row, path="sympy/tests/test_basic.py")],
                    [dict(good_row, path="sympy/vector/test_helper.py")],
                    [dict(good_row, path="sympy/data.txt")],
                    [dict(good_row, path="sympy/missing.py")],
                    [dict(good_row, before=_sha(b"wrong"))],
                    [dict(good_row, after=_sha(b"wrong"))],
                    [dict(good_row, content=base64.b64encode(original).decode("ascii"), after=_sha(original))],
                    [good_row, dict(good_row, path="sympy/vector/VECTOR.py")],
                    [good_row, dict(good_row, path="sympy/__init__.py", before=_sha(b"wrong"))],
                )):
                    with self.subTest(batch=index):
                        with self.assertRaises(ValueError):
                            runtime.apply_edits(batch)
                        self.assertEqual(vec_path.read_bytes(), original)

                applied = runtime.apply_edits([good_row])
                self.assertEqual(applied, {"sympy/vector/vector.py": _sha(updated)})
                self.assertEqual(vec_path.read_bytes(), updated)

    def test_freeze_materials_rejects_expired_deadline_tampered_inputs_and_hardlinks(self):
        task, test_patch = _synthetic_sympy_task()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            baseline = root / "baseline"
            _make_synthetic_sympy_repo(baseline)
            wrong_file = root / "wrong.bin"
            wrong_file.write_bytes(b"unrelated")

            # Expired / invalid deadline fails before touching files.
            for bad_end in (time.monotonic() - 1, float("nan"), float("inf"), True):
                with self.subTest(bad_end=bad_end), self.assertRaises(ValueError):
                    freeze_materials(
                        task=task,
                        baseline_root=baseline,
                        source_archive=root / "missing.tar",
                        wheel=root / "missing.whl",
                        test_patch=test_patch,
                        execution_deadline=bad_end,
                    )

            end = time.monotonic() + 60
            # Foreign task type or unpinned task digest.
            with self.assertRaisesRegex(ValueError, "task spec required"):
                freeze_materials(
                    task=object(), baseline_root=baseline, source_archive=wrong_file,
                    wheel=wrong_file, test_patch=test_patch, execution_deadline=end,
                )
            with self.assertRaisesRegex(ValueError, "task spec changed"):
                freeze_materials(
                    task=task, baseline_root=baseline, source_archive=wrong_file,
                    wheel=wrong_file, test_patch=test_patch, execution_deadline=end,
                )

            with patch.object(materials_mod, "TASK_SPEC_SHA256", _sha(_encoded(asdict(task)))):
                with self.assertRaisesRegex(ValueError, "test patch required"):
                    freeze_materials(
                        task=task, baseline_root=baseline, source_archive=wrong_file,
                        wheel=wrong_file, test_patch=b"wrong", execution_deadline=end,
                    )
                with patch.object(materials_mod, "TEST_PATCH_SHA256", _sha(test_patch)):
                    with self.assertRaisesRegex(ValueError, "source archive required"):
                        freeze_materials(
                            task=task, baseline_root=baseline, source_archive=wrong_file,
                            wheel=wrong_file, test_patch=test_patch, execution_deadline=end,
                        )
                    # Hardlinked archive is also refused.
                    alias = root / "alias.bin"
                    os.link(wrong_file, alias)
                    with self.assertRaisesRegex(ValueError, "source archive required"):
                        freeze_materials(
                            task=task, baseline_root=baseline, source_archive=wrong_file,
                            wheel=wrong_file, test_patch=test_patch, execution_deadline=end,
                        )


class Sympy14308CandidateAndResultTests(unittest.TestCase):
    def test_prepare_validate_candidate_and_guest_result(self):
        task, test_patch = _synthetic_sympy_task()
        archive_bytes = b"synthetic-sympy-archive"
        wheel_bytes = b"synthetic-mpmath-wheel"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            baseline = root / "baseline"
            generation = root / "generation"
            _make_synthetic_sympy_repo(baseline)
            shutil.copytree(baseline, generation)
            (generation / "sympy" / "vector" / "vector.py").write_text(
                "def fmt():\n    return 'fixed'\n", encoding="utf-8"
            )
            sealed = freeze_candidate(baseline, generation, POLICY, root / "snap")
            self.assertTrue(sealed.ok)
            model_sha = tree_fingerprint(baseline)
            materials = Sympy14308Materials(
                RUNTIME_IMAGE, PYTHON_VERSION, task, model_sha, archive_bytes, wheel_bytes, test_patch
            )
            end = time.monotonic() + 60

            # Expired deadline refuses immediately.
            with self.assertRaisesRegex(ValueError, "deadline"):
                candidate.prepare_candidate(
                    sealed.snapshot, materials, baseline_root=baseline,
                    directory=root / "prep-expired", execution_deadline=time.monotonic() - 1,
                )

            with (
                patch.object(candidate, "TASK_SPEC_SHA256", _sha(_encoded(asdict(task)))),
                patch.object(candidate, "MODEL_TREE_SHA256", model_sha),
                patch.object(candidate, "ARCHIVE_SHA256", _sha(archive_bytes)),
                patch.object(candidate, "WHEEL_SHA256", _sha(wheel_bytes)),
                patch.object(candidate, "TEST_PATCH_SHA256", _sha(test_patch)),
            ):
                # Reject bad types, tampered materials, overlapping dir.
                with self.assertRaisesRegex(ValueError, "Frozen SymPy candidate"):
                    candidate.prepare_candidate(
                        object(), materials, baseline_root=baseline, directory=root / "p1", execution_deadline=end
                    )
                with self.assertRaisesRegex(ValueError, "material changed"):
                    candidate.prepare_candidate(
                        sealed.snapshot, replace(materials, archive=b"tampered"), baseline_root=baseline,
                        directory=root / "p2", execution_deadline=end,
                    )
                with self.assertRaisesRegex(ValueError, "Disjoint"):
                    candidate.prepare_candidate(
                        sealed.snapshot, materials, baseline_root=baseline,
                        directory=baseline / "nested", execution_deadline=end,
                    )

                # Reject illegal edited paths under sympy/ (test_helper.py, data.txt).
                for bad_rel in ("sympy/vector/test_helper.py", "sympy/data.txt"):
                    with self.subTest(bad_rel=bad_rel):
                        bad_gen = root / ("gen-" + Path(bad_rel).stem)
                        shutil.copytree(baseline, bad_gen)
                        (bad_gen / bad_rel).write_text("CHANGED = 1\n", encoding="utf-8")
                        bad_snap = freeze_candidate(baseline, bad_gen, POLICY, root / ("s-" + Path(bad_rel).stem))
                        self.assertTrue(bad_snap.ok)
                        with self.assertRaisesRegex(ValueError, "existing package Python files"):
                            candidate.prepare_candidate(
                                bad_snap.snapshot, materials, baseline_root=baseline,
                                directory=root / ("p-" + Path(bad_rel).stem), execution_deadline=end,
                            )

                # Valid preparation + validation.
                prepared = candidate.prepare_candidate(
                    sealed.snapshot, materials, baseline_root=baseline,
                    directory=root / "prep-ok", execution_deadline=end,
                )
                candidate.validate_candidate_inputs(prepared, execution_deadline=end)
                self.assertEqual(
                    {p.name for p in prepared.inputs.iterdir()},
                    {"source.tar", runtime.WHEEL_NAME, "test.patch", "candidate.json", "config.json", "guest.py", "fixed_runtime.py"},
                )

                # Guest result validation: 115 cases (sympy parser format).
                roster = task.fail_to_pass + task.pass_to_pass
                self.assertEqual(len(roster), 115)
                origin_sha = _sha((generation / "sympy" / "__init__.py").read_bytes())
                edits_map = {
                    item["path"]: item["after"]
                    for item in json.loads((prepared.inputs / "candidate.json").read_bytes())
                }
                good_log = "\n".join(f"{name} ok" for name in roster) + "\n"
                good_guest = {
                    "native_log": good_log,
                    "exit_code": 0,
                    "native_stderr": "",
                    "edits": edits_map,
                    "origin": {"path": "/tmp/work/sympy/__init__.py", "sha256": origin_sha},
                }
                sympy_result.validate_guest(prepared, good_guest, execution_deadline=end)

                for label, mutated in (
                    ("stderr", dict(good_guest, native_stderr="err")),
                    ("edits", dict(good_guest, edits={})),
                    ("origin", dict(good_guest, origin={"path": "/tmp/work/sympy/__init__.py", "sha256": "0" * 64})),
                    ("exit_mismatch", dict(good_guest, exit_code=1)),
                    ("incomplete_roster", dict(good_guest, native_log="\n".join(f"{n} ok" for n in roster[:-1]))),
                ):
                    with self.subTest(guest_rejection=label), self.assertRaises(ValueError):
                        sympy_result.validate_guest(prepared, mutated, execution_deadline=end)

                # Drift detection in validate_candidate_inputs.
                with self.assertRaisesRegex(ValueError, "Fixed SymPy candidate preparation"):
                    candidate.validate_candidate_inputs(object(), execution_deadline=end)
                cfg = prepared.inputs / "config.json"
                saved_cfg = cfg.read_bytes()
                cfg.write_bytes(saved_cfg + b" ")
                with self.assertRaisesRegex(ValueError, "materials changed"):
                    candidate.validate_candidate_inputs(prepared, execution_deadline=end)
                cfg.write_bytes(saved_cfg)
                candidate.validate_candidate_inputs(prepared, execution_deadline=end)


class Sympy14308RunnerAndTerminalSealTests(RunConfigTestCase):
    def test_runner_rejects_foreign_inputs_before_paths(self):
        with patch("pathlib.Path.mkdir", side_effect=AssertionError("must not touch filesystem")):
            with self.assertRaisesRegex(ValueError, "Fixed SymPy 14308 inputs required"):
                NativeSympy14308Runner(
                    object(), None,
                    baseline_root="unused", generation_root="unused", control_root="unused",
                    runtime_root="unused", lease={}, owner_root="unused",
                )

    def test_runner_permits_bind_attempt_and_finalize_resources_lifecycle(self):
        task, test_patch = _synthetic_sympy_task()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
        ):
            root = Path(tmp).resolve()
            baseline = root / "baseline"
            generation = root / "generation"
            owner_root = root / "owner"
            _make_synthetic_sympy_repo(baseline)
            shutil.copytree(baseline, generation)
            model_sha = tree_fingerprint(baseline)
            materials = Sympy14308Materials(
                RUNTIME_IMAGE, PYTHON_VERSION, task, model_sha, b"arch", b"whl", test_patch
            )
            identity = RunIdentity(
                "sympy14308-run",
                "sympy14308-thread",
                task.instance_id,
                WorkspaceIdentity.from_root(generation),
            )
            with ownership.lease_owner(owner_root, pins=SYMPY14308) as lease:
                with patch("agent.evaluation.native_sympy14308_runner.MODEL_TREE_SHA256", model_sha):
                    runner = NativeSympy14308Runner(
                        materials, identity,
                        baseline_root=baseline, generation_root=generation,
                        control_root=root / "control", runtime_root=root / "runtime",
                        lease=lease, owner_root=owner_root,
                    )
                    admission = NativeAdmission(runner)
                    self.assertTrue(admission.permits(runner.spec, runner, generation))
                    self.assertTrue(admission.permits(replace(runner.spec, timeout_seconds=CHECK_SECONDS - 1), runner, generation))
                    self.assertFalse(admission.permits(replace(runner.spec, timeout_seconds=CHECK_SECONDS + 1), runner, generation))
                    self.assertFalse(admission.permits(replace(runner.spec, argv=("python", "-m", "pytest", "other.py")), runner, generation))
                    self.assertFalse(admission.permits(runner.spec, runner, root / "other"))

                    # Running without bind_attempt returns EXECUTION_ERROR.
                    self.assertEqual(runner.run(runner.spec).status, VerificationCheckStatus.EXECUTION_ERROR)

                    # bind_attempt accepts valid STARTED attempt and rejects invalid/duplicate.
                    rev = WorkspaceRevision.unknown(WorkspaceRevisionReason.NOT_GIT)

                    def make_attempt(**overrides):
                        kwargs = dict(
                            run_id=identity.run_id,
                            task_id=task.instance_id,
                            phase="baseline",
                            repair_attempt=0,
                            spec_index=0,
                            spec=runner.spec,
                            attempt_ordinal=0,
                            workspace_revision=rev,
                        )
                        kwargs.update(overrides)
                        return VerificationAttempt.started(**kwargs)

                    attempt = make_attempt()
                    recorded = attempt.with_result(
                        VerificationSummary.from_result(
                            VerificationResult.create(
                                name=runner.spec.name, argv=runner.spec.argv, cwd=runner.spec.cwd,
                                status=VerificationCheckStatus.EXECUTION_ERROR, exit_code=None,
                            )
                        )
                    )
                    self.assertFalse(runner.bind_attempt(object()))
                    self.assertFalse(runner.bind_attempt(recorded))
                    self.assertFalse(runner.bind_attempt(make_attempt(task_id="other")))
                    self.assertFalse(runner.bind_attempt(make_attempt(repair_attempt=1)))
                    self.assertFalse(runner.bind_attempt(make_attempt(phase="post", repair_attempt=3)))
                    self.assertTrue(runner.bind_attempt(attempt))
                    self.assertFalse(runner.bind_attempt(attempt))

                    # Instance-overridden finalize_resources is ignored by NativeAdmission.
                    runner.finalize_resources = lambda: (_ for _ in ()).throw(
                        AssertionError("instance override must not be trusted")
                    )
                    seal = admission.finalize_resources(runner, generation)
                    self.assertEqual(seal, {"profile": "sympy14308", "status": "CLEANED", "code": "owner_sealed"})
                    self.assertTrue(lease["closed"])
                    self.assertTrue(lease["cleanup_complete"])
                    self.assertFalse(admission.permits(runner.spec, runner, generation))

            self.assertEqual(ownership.recover(owner_root, pins=SYMPY14308)["status"], "CLEANED")

    def test_finalize_resources_failure_codes_and_agent_state_validation(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
        ):
            root = Path(tmp).resolve()
            owner_root = root / "owner"
            with ownership.lease_owner(owner_root, pins=SYMPY14308) as lease:
                runner = object.__new__(NativeSympy14308Runner)
                runner._lease = lease
                runner._owner = lease["owner"]
                runner._owner_root = owner_root
                runner._deadlines = lease["_deadlines"]
                runner.generation_root = root / "gen"

                lease["_pins"] = PYTEST9359
                self.assertEqual(
                    NativeSympy14308Runner.finalize_resources(runner),
                    {"profile": "sympy14308", "status": "UNKNOWN", "code": "owner_identity_changed"},
                )
                lease["_pins"] = SYMPY14308

                with patch.object(ownership.time, "monotonic", return_value=lease["_deadlines"][1]):
                    self.assertEqual(
                        NativeSympy14308Runner.finalize_resources(runner),
                        {"profile": "sympy14308", "status": "UNKNOWN", "code": "cleanup_seal_failed"},
                    )

                with patch.object(ownership, "save_lease", side_effect=OSError("disk full")):
                    self.assertEqual(
                        NativeSympy14308Runner.finalize_resources(runner),
                        {"profile": "sympy14308", "status": "UNKNOWN", "code": "cleanup_seal_failed"},
                    )

                lease["creation_unknown"] = True
                self.assertEqual(
                    NativeSympy14308Runner.finalize_resources(runner),
                    {"profile": "sympy14308", "status": "UNKNOWN", "code": "cleanup_unknown"},
                )

                admission = NativeAdmission(runner)
                with patch("agent.evaluation.native_runner.Path", side_effect=OSError("path fault")):
                    self.assertEqual(
                        admission.finalize_resources(runner, "."),
                        {"profile": "sympy14308", "status": "UNKNOWN", "code": "owner_identity_changed"},
                    )
                admission.runner = object()
                self.assertEqual(
                    admission.finalize_resources(runner, "."),
                    {"profile": "sympy14308", "status": "UNKNOWN", "code": "owner_identity_changed"},
                )

        state = AgentState(native_resource_seal={"profile": "sympy14308", "status": "CLEANED", "code": "owner_sealed"})
        self.assertEqual(state.native_resource_seal["profile"], "sympy14308")
        state_unknown = AgentState(
            native_resource_seal={"profile": "sympy14308", "status": "UNKNOWN", "code": "cleanup_seal_failed"}
        )
        self.assertEqual(state_unknown.native_resource_seal["status"], "UNKNOWN")
        for invalid in (
            {"profile": "sympy14308", "status": "CLEANED", "code": "cleanup_unknown"},
            {"profile": "sympy14308", "status": "UNKNOWN", "code": "owner_sealed"},
            {"profile": "pytest", "status": "CLEANED", "code": "owner_sealed"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                AgentState(native_resource_seal=invalid)

    def test_graph_terminal_sealing_for_sympy14308_clean_and_unknown(self):
        for unknown in (False, True):
            with self.subTest(unknown=unknown), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                spec = VerificationSpec("authored", ("pytest", "--junitxml=report.xml"), ".", 30)
                config = self.make_config(root, verification_specs=(spec,), max_cost_usd=None)
                identity = RunIdentity(
                    f"sympy14308-seal-{unknown}",
                    f"sympy14308-thread-{unknown}",
                    "sympy__sympy-14308",
                    WorkspaceIdentity.from_root(config.workspace_root),
                )
                request = StartRequest(
                    identity,
                    semantic_config_digest(config),
                    AgentCodeRevision("a" * 40, AgentRevisionStatus.KNOWN),
                )
                with (
                    ownership.lease_owner(root / "owner", pins=SYMPY14308) as lease,
                    patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
                ):
                    runner = object.__new__(NativeSympy14308Runner)
                    runner._lease = lease
                    runner._owner = lease["owner"]
                    runner._owner_root = root / "owner"
                    runner._deadlines = lease["_deadlines"]
                    runner.generation_root = config.workspace_root
                    runner.spec = spec
                    if unknown:
                        lease["creation_unknown"] = True
                    admission = NativeAdmission(runner)

                    def factory(cfg, run_id, saver, clock):
                        return create_workflow_graph(
                            architect=lambda state: {
                                "implementation_plan": ImplementationPlan(
                                    tasks=[
                                        ImplementationTask(
                                            file_path="fixture.py",
                                            logical_task="authored",
                                            atomic_tasks=[AtomicTask(atomic_task="fixture")],
                                        )
                                    ]
                                )
                            },
                            developer=lambda state: {
                                "developer_status": DeveloperStatus.COMPLETED,
                                "last_edit_result": EditResult(EditStatus.APPLIED, "fixture.py"),
                            },
                            verification_specs=(spec,),
                            verification_runner=runner,
                            workspace_root=cfg.workspace_root,
                            runtime_root=cfg.runtime_root,
                            durable_runtime=True,
                            clock=clock,
                            reviewed_inputs=admission,
                        ).compile(checkpointer=saver)

                    with (
                        patch.object(
                            NativeSympy14308Runner,
                            "run",
                            lambda self, s: structured_result(s, VerificationCheckStatus.PASS),
                        ),
                        patch.object(NativeSympy14308Runner, "permits", return_value=True),
                        patch.object(NativeSympy14308Runner, "bind_attempt", return_value=True),
                    ):
                        result = start_run(config, request, {}, graph_factory=factory, clock=lambda: 100.0)

                    self.assertEqual(result.status, DurableRunStatus.COMPLETED)
                    self.assertEqual(
                        result.state["outcome"],
                        WorkflowOutcome.FAILED if unknown else WorkflowOutcome.COMPLETED,
                    )
                    expected_seal = (
                        {"profile": "sympy14308", "status": "UNKNOWN", "code": "cleanup_unknown"}
                        if unknown
                        else {"profile": "sympy14308", "status": "CLEANED", "code": "owner_sealed"}
                    )
                    self.assertEqual(result.state["native_resource_seal"], expected_seal)
                    with closing(sqlite3.connect(config.runtime_root / "checkpoints.sqlite", check_same_thread=False)) as conn:
                        saver = SqliteSaver(conn, serde=checkpoint_serializer())
                        cp = saver.get_tuple({"configurable": {"thread_id": identity.thread_id}})
                        self.assertEqual(cp.checkpoint["channel_values"]["native_resource_seal"], expected_seal)

    def test_finalize_resources_is_idempotent_past_deadline_and_skips_exit_cleanup(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
        ):
            root = Path(tmp).resolve()
            owner_root = root / "owner"
            with ownership.lease_owner(owner_root, pins=SYMPY14308) as lease:
                runner = object.__new__(NativeSympy14308Runner)
                runner._lease = lease
                runner._owner = lease["owner"]
                runner._owner_root = owner_root
                runner._deadlines = lease["_deadlines"]
                runner.generation_root = root / "gen"

                first = NativeSympy14308Runner.finalize_resources(runner)
                self.assertEqual(first, {"profile": "sympy14308", "status": "CLEANED", "code": "owner_sealed"})
                journal = json.loads((owner_root / "lease.json").read_bytes())
                self.assertEqual(journal["terminal_seal"]["owner"], lease["owner"])
                original_journal = (owner_root / "lease.json").read_bytes()

                guard_cleanup = patch.object(ownership, "_cleanup", side_effect=AssertionError("repeat cleanup"))
                guard_save = patch.object(ownership, "save_lease", side_effect=AssertionError("repeat write"))
                guard_cleanup.start()
                self.addCleanup(guard_cleanup.stop)
                guard_save.start()
                self.addCleanup(guard_save.stop)

                with patch.object(ownership.time, "monotonic", return_value=lease["_deadlines"][1] + 30):
                    second = NativeSympy14308Runner.finalize_resources(runner)
                self.assertEqual(second, {"profile": "sympy14308", "status": "CLEANED", "code": "owner_sealed"})

                saved_deadlines = lease["_deadlines"]
                saved_cleanup_deadline = lease["cleanup_deadline"]
                lease["cleanup_deadline"] = saved_cleanup_deadline + 10
                try:
                    self.assertEqual(
                        NativeSympy14308Runner.finalize_resources(runner),
                        {"profile": "sympy14308", "status": "UNKNOWN", "code": "owner_identity_changed"},
                    )
                    lease["_deadlines"] = (saved_deadlines[0], saved_cleanup_deadline + 10)
                    runner._deadlines = lease["_deadlines"]
                    self.assertEqual(
                        NativeSympy14308Runner.finalize_resources(runner),
                        {"profile": "sympy14308", "status": "UNKNOWN", "code": "cleanup_seal_failed"},
                    )
                finally:
                    lease["cleanup_deadline"] = saved_cleanup_deadline
                    lease["_deadlines"] = saved_deadlines
                    runner._deadlines = saved_deadlines

            self.assertEqual((owner_root / "lease.json").read_bytes(), original_journal)

    def test_finalize_resources_failed_container_removal_returns_cleanup_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            owner_root = root / "owner"
            with ownership.lease_owner(owner_root, pins=SYMPY14308) as lease:
                name = SYMPY14308.name_prefix + "a" * 32
                cid = "c" * 64
                ownership.begin_container(lease, name, owner_root, "sha256:" + "b" * 64, pins=SYMPY14308)
                value = {
                    "Id": cid,
                    "Name": "/" + name,
                    "Image": "sha256:" + "b" * 64,
                    "Created": "now",
                    "Config": {
                        "Image": SYMPY14308.image,
                        "Labels": {"org.opencontainers.image.version": "22.04", SYMPY14308.label: lease["owner"]},
                    },
                }
                ownership.confirm_container(lease, name, value, pins=SYMPY14308)

                runner = object.__new__(NativeSympy14308Runner)
                runner._lease = lease
                runner._owner = lease["owner"]
                runner._owner_root = owner_root
                runner._deadlines = lease["_deadlines"]
                runner.generation_root = root / "gen"

                def fail_rm(*args, **kwargs):
                    data = json.dumps([value]).encode() if args[0] == "inspect" else cid.encode()
                    return SimpleNamespace(returncode=1 if args[0] == "rm" else 0, stdout=data, stderr=b"")

                with patch.object(ownership, "command", side_effect=fail_rm):
                    seal = NativeSympy14308Runner.finalize_resources(runner)
                self.assertEqual(seal, {"profile": "sympy14308", "status": "UNKNOWN", "code": "cleanup_unknown"})
                self.assertNotIn("terminal_seal", json.loads((owner_root / "lease.json").read_bytes()))

                allow_exit = patch.object(
                    ownership, "command", return_value=SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
                )
                allow_exit.start()
                self.addCleanup(allow_exit.stop)

    def test_runner_bind_attempts_enforces_cleanup_gate_and_passes_after_seal(self):
        task, test_patch = _synthetic_sympy_task()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
        ):
            root = Path(tmp).resolve()
            baseline = root / "baseline"
            generation = root / "generation"
            owner_root = root / "owner"
            runtime_root = root / "runtime"
            _make_synthetic_sympy_repo(baseline)
            shutil.copytree(baseline, generation)
            model_sha = tree_fingerprint(baseline)
            materials = Sympy14308Materials(
                RUNTIME_IMAGE, PYTHON_VERSION, task, model_sha, b"arch", b"whl", test_patch
            )
            identity = RunIdentity(
                "sympy14308-bind-run",
                "sympy14308-bind-thread",
                task.instance_id,
                WorkspaceIdentity.from_root(generation),
            )
            with ownership.lease_owner(owner_root, pins=SYMPY14308) as lease:
                with patch("agent.evaluation.native_sympy14308_runner.MODEL_TREE_SHA256", model_sha):
                    runner = NativeSympy14308Runner(
                        materials, identity,
                        baseline_root=baseline, generation_root=generation,
                        control_root=root / "control", runtime_root=runtime_root,
                        lease=lease, owner_root=owner_root,
                    )
                    with self.assertRaisesRegex(ValueError, "SymPy resource cleanup unconfirmed"):
                        runner.bind_attempts(object(), runtime_root=runtime_root)
                    self.assertEqual(
                        NativeSympy14308Runner.finalize_resources(runner),
                        {"profile": "sympy14308", "status": "CLEANED", "code": "owner_sealed"},
                    )

            sentinel = object()
            with patch("agent.evaluation.native_sympy14308_runner.bind_native_receipts", return_value=sentinel) as bind:
                bound = runner.bind_attempts("run-result", runtime_root=runtime_root)
            self.assertIs(bound, sentinel)
            self.assertEqual(bind.call_args.kwargs["expected_image"], RUNTIME_IMAGE)

            owner_unknown = root / "owner-unknown"
            with ownership.lease_owner(owner_unknown, pins=SYMPY14308) as bad_lease:
                bad_lease["creation_unknown"] = True
            runner._owner_root = owner_unknown
            with self.assertRaisesRegex(ValueError, "SymPy resource cleanup unconfirmed"):
                runner.bind_attempts("run-result", runtime_root=runtime_root)

    def test_graph_runtime_failure_seals_resources_and_retains_original_error(self):
        for unknown in (False, True):
            with self.subTest(unknown=unknown), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                spec = VerificationSpec("authored", ("pytest", "--junitxml=report.xml"), ".", 30)
                config = self.make_config(root, verification_specs=(spec,), max_cost_usd=None)
                identity = RunIdentity(
                    f"sympy14308-rtfail-{unknown}",
                    f"sympy14308-rtthread-{unknown}",
                    "sympy__sympy-14308",
                    WorkspaceIdentity.from_root(config.workspace_root),
                )
                request = StartRequest(
                    identity,
                    semantic_config_digest(config),
                    AgentCodeRevision("a" * 40, AgentRevisionStatus.KNOWN),
                )
                with (
                    ownership.lease_owner(root / "owner", pins=SYMPY14308) as lease,
                    patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
                ):
                    runner = object.__new__(NativeSympy14308Runner)
                    runner._lease = lease
                    runner._owner = lease["owner"]
                    runner._owner_root = root / "owner"
                    runner._deadlines = lease["_deadlines"]
                    runner.generation_root = config.workspace_root
                    runner.spec = spec
                    if unknown:
                        lease["creation_unknown"] = True
                    admission = NativeAdmission(runner)

                    def factory(cfg, run_id, saver, clock):
                        return create_workflow_graph(
                            architect=lambda state: {
                                "runtime_error_code": BudgetErrorCode.MODEL_REQUEST_REJECTED,
                                "runtime_message": "original fixture error",
                            },
                            developer=lambda state: self.fail("developer must not run after runtime failure"),
                            verification_specs=(spec,),
                            verification_runner=runner,
                            workspace_root=cfg.workspace_root,
                            runtime_root=cfg.runtime_root,
                            durable_runtime=True,
                            clock=clock,
                            reviewed_inputs=admission,
                        ).compile(checkpointer=saver)

                    result = start_run(config, request, {}, graph_factory=factory, clock=lambda: 100.0)
                    self.assertEqual(result.state["outcome"], WorkflowOutcome.FAILED)
                    self.assertEqual(result.error_code, "model_request_rejected")
                    self.assertEqual(result.state["runtime_message"], "original fixture error")
                    expected_seal = (
                        {"profile": "sympy14308", "status": "UNKNOWN", "code": "cleanup_unknown"}
                        if unknown
                        else {"profile": "sympy14308", "status": "CLEANED", "code": "owner_sealed"}
                    )
                    self.assertEqual(result.state["native_resource_seal"], expected_seal)
                    with closing(sqlite3.connect(config.runtime_root / "checkpoints.sqlite", check_same_thread=False)) as conn:
                        saver = SqliteSaver(conn, serde=checkpoint_serializer())
                        cp = saver.get_tuple({"configurable": {"thread_id": identity.thread_id}})
                        self.assertEqual(cp.checkpoint["channel_values"]["native_resource_seal"], expected_seal)


if __name__ == "__main__":
    unittest.main()
