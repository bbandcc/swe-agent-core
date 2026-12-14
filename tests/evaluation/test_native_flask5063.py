"""Offline unit and terminal-seal contracts for the fixed Flask 5063 profile."""
import base64
from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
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
from agent.evaluation.native_flask5063 import candidate, result as flask_result, runtime
from agent.evaluation.native_flask5063_runner import CHECK_SECONDS, NativeFlask5063Runner
from agent.evaluation.native_nontls_profile import FLASK5063, PYTEST9359
from agent.evaluation.native_runner import NativeAdmission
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
    VerificationSpec,
    VerificationSummary,
    VerificationResult,
)
from tests.runtime._config_support import RunConfigTestCase
from tests.runtime.test_durable_runtime import structured_result


def _sha(data: bytes) -> str:
    return sha256(data).hexdigest()


def _encoded(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _synthetic_flask_task(*, extra_pass: int = 52) -> tuple[NativeTaskSpec, bytes]:
    test_patch = b"diff --git a/tests/test_cli.py b/tests/test_cli.py\n"
    f2p = (
        "tests/test_cli.py::test_routes_command_all_methods",
        "tests/test_cli.py::test_routes_command_subdomain",
    )
    p2p = (
        candidate.CASE_PREFIX,
        candidate.CASE_PREFIX + 'create_app2("foo",',
        *(f"tests/test_cli.py::test_synthetic_{i:02d}" for i in range(extra_pass)),
    )
    task = NativeTaskSpec(
        instance_id="pallets__flask-5063",
        repository="pallets/flask",
        version="2.3",
        base_commit="1" * 40,
        row_sha256="2" * 64,
        harness_commit="b8d53321b98c1193f9df999ff11d57ac5f5f551d",
        environment=NativeEnvironmentRequirements(
            "3.11",
            "testbed",
            ("python", "-m", "pip", "install", "-e", "."),
            ("prepared-repository", "isolated-package-environment", "guest-tmp-and-home"),
            (),
        ),
        test_argv=("pytest", "-rA", "tests/test_cli.py"),
        test_environment=(),
        parser_id="pytest",
        test_files=("tests/test_cli.py",),
        directives=("tests/test_cli.py",),
        test_patch_sha256=_sha(test_patch),
        fail_to_pass=f2p,
        pass_to_pass=p2p,
    )
    return task, test_patch


def _valid_status_text(**overrides: str) -> str:
    fields = {
        "Name": "python",
        "Uid": "65534\t65534\t65534\t65534",
        "Gid": "65534\t65534\t65534\t65534",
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


def _make_synthetic_flask_repo(root: Path) -> None:
    (root / "src" / "flask").mkdir(parents=True)
    (root / "src" / "flask" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "src" / "flask" / "cli.py").write_text("def routes_command():\n    return 1\n", encoding="utf-8")
    (root / "src" / "flask" / "test_helper.py").write_text("X = 1\n", encoding="utf-8")
    (root / "src" / "flask" / "data.txt").write_text("plain\n", encoding="utf-8")


class Flask5063RuntimeTests(unittest.TestCase):
    def test_validate_status_accepts_nobody_zero_caps_and_rejects_privilege_drift(self):
        self.assertTrue(runtime.validate_status(_valid_status_text()))
        self.assertTrue(runtime.validate_status(_valid_status_text(Groups="")))
        for field, value in (
            ("Uid", "0 0 0 0"),
            ("Gid", "65534 65534 65534 0"),
            ("Groups", "0"),
            ("NoNewPrivs", "0"),
            ("CapEff", "0000000000000001"),
            ("CapBnd", "0000000000000010"),
        ):
            with self.subTest(field=field, value=value):
                self.assertFalse(runtime.validate_status(_valid_status_text(**{field: value})))

    def test_tree_hashes_regular_files_ignores_git_and_rejects_hardlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _make_synthetic_flask_repo(root)
            baseline = runtime.tree(root)
            (root / ".git").mkdir()
            (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            self.assertEqual(runtime.tree(root), baseline)

            alias = Path(tmp) / "hardlink.py"
            os.link(root / "src" / "flask" / "cli.py", alias)
            with self.assertRaisesRegex(ValueError, "Invalid Flask source member"):
                runtime.tree(root)

    def test_apply_delta_applies_valid_edit_and_rejects_unsafe_or_mismatched_batches_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            _make_synthetic_flask_repo(work)
            (work / "src" / "flask" / "tests").mkdir()
            (work / "src" / "flask" / "tests" / "x.py").write_text("A = 1\n", encoding="utf-8")
            (work / "src" / "flask" / "conftest.py").write_text("B = 1\n", encoding="utf-8")
            (work / "src" / "flask" / "cli_test.py").write_text("C = 1\n", encoding="utf-8")

            cli_path = work / "src" / "flask" / "cli.py"
            original = cli_path.read_bytes()
            updated = b"def routes_command():\n    return 2\n"
            good_row = {
                "path": "src/flask/cli.py",
                "before": _sha(original),
                "after": _sha(updated),
                "content": base64.b64encode(updated).decode("ascii"),
            }

            with patch.object(runtime, "WORK", work):
                # Reject malformed container / paths / duplicates / hash mismatches without partial write.
                invalid_batches = [
                    "not-a-list",
                    [good_row] * 65,
                    [{"path": "src/flask/cli.py"}],
                    [dict(good_row, path="tests/test_cli.py")],
                    [dict(good_row, path="src/flask/../cli.py")],
                    [dict(good_row, path="src/flask/data.txt")],
                    [dict(good_row, path="src/flask/test_helper.py")],
                    [dict(good_row, path="src/flask/tests/x.py")],
                    [dict(good_row, path="src/flask/conftest.py")],
                    [dict(good_row, path="src/flask/cli_test.py")],
                    [dict(good_row, path="src/flask/missing.py")],
                    [dict(good_row, before=_sha(b"wrong"))],
                    [dict(good_row, after=_sha(b"wrong"))],
                    [dict(good_row, content=base64.b64encode(original).decode("ascii"), after=_sha(original))],
                    [good_row, dict(good_row, path="src/flask/CLI.py")],
                    [good_row, dict(good_row, path="src/flask/__init__.py", before=_sha(b"bad"))],
                ]
                for index, batch in enumerate(invalid_batches):
                    with self.subTest(batch=index):
                        with self.assertRaises((ValueError, FileNotFoundError)):
                            runtime.apply_delta(batch)
                        self.assertEqual(cli_path.read_bytes(), original)

                # Valid edit succeeds and returns exact post-edit sha256 map.
                applied = runtime.apply_delta([good_row])
                self.assertEqual(applied, {"src/flask/cli.py": _sha(updated)})
                self.assertEqual(cli_path.read_bytes(), updated)


class Flask5063CandidateAndResultTests(unittest.TestCase):
    def test_member_spec_rejects_unpinned_tasks_and_expands_fixed_case_members(self):
        task, _ = _synthetic_flask_task()
        with self.assertRaisesRegex(ValueError, "Fixed Flask 5063 task spec required"):
            candidate.member_spec(object())
        with self.assertRaisesRegex(ValueError, "Fixed Flask 5063 task spec required"):
            candidate.member_spec(task)

        spec_sha = _sha(_encoded(asdict(task)))
        with patch.object(candidate, "SPEC_SHA256", spec_sha):
            expanded = candidate.member_spec(task)
            self.assertEqual(len(expanded.pass_to_pass), 55)
            self.assertEqual(len(expanded.fail_to_pass), 2)
            self.assertIn(candidate.CASE_PREFIX + " create_app () -app]", expanded.pass_to_pass)
            self.assertIn(candidate.CASE_PREFIX + 'create_app2("foo", "bar")-app2_foo_bar]', expanded.pass_to_pass)

        bad_task, _ = _synthetic_flask_task(extra_pass=51)
        with patch.object(candidate, "SPEC_SHA256", _sha(_encoded(asdict(bad_task)))):
            with self.assertRaisesRegex(ValueError, "Fixed Flask 5063 case mapping changed"):
                candidate.member_spec(bad_task)

    def test_prepare_and_validate_candidate_inputs_and_guest_result(self):
        task, test_patch = _synthetic_flask_task()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            baseline = root / "baseline"
            generation = root / "generation"
            _make_synthetic_flask_repo(baseline)
            shutil.copytree(baseline, generation)
            (generation / "src" / "flask" / "cli.py").write_text(
                "def routes_command():\n    return 2\n", encoding="utf-8"
            )
            sealed = freeze_candidate(baseline, generation, candidate.POLICY, root / "snap")
            self.assertTrue(sealed.ok)

            # Expired deadline refuses immediately without patching pins.
            with self.assertRaisesRegex(ValueError, "deadline"):
                candidate.prepare_candidate(
                    sealed.snapshot,
                    baseline_root=baseline,
                    task=task,
                    test_patch=test_patch,
                    directory=root / "prep-expired",
                    execution_deadline=time.monotonic() - 1,
                )

            spec_sha = _sha(_encoded(asdict(task)))
            model_sha = tree_fingerprint(baseline)
            patch_sha = _sha(test_patch)
            end = time.monotonic() + 60

            with (
                patch.object(candidate, "SPEC_SHA256", spec_sha),
                patch.object(candidate, "MODEL_TREE_SHA256", model_sha),
                patch.object(candidate, "TEST_PATCH_SHA256", patch_sha),
            ):
                # Reject bad patch, non-snapshot, overlapping dir, and wrong baseline.
                with self.assertRaisesRegex(ValueError, "test patch"):
                    candidate.prepare_candidate(
                        sealed.snapshot, baseline_root=baseline, task=task, test_patch=b"bad",
                        directory=root / "prep-bad-patch", execution_deadline=end,
                    )
                with self.assertRaisesRegex(ValueError, "candidate snapshot"):
                    candidate.prepare_candidate(
                        object(), baseline_root=baseline, task=task, test_patch=test_patch,
                        directory=root / "prep-bad-snap", execution_deadline=end,
                    )
                with self.assertRaisesRegex(ValueError, "disjoint"):
                    candidate.prepare_candidate(
                        sealed.snapshot, baseline_root=baseline, task=task, test_patch=test_patch,
                        directory=baseline / "inside", execution_deadline=end,
                    )

                # Reject edits to test helper or non-Python files under src/flask.
                for bad_rel in ("src/flask/test_helper.py", "src/flask/data.txt"):
                    with self.subTest(bad_rel=bad_rel):
                        bad_gen = root / ("gen-" + Path(bad_rel).stem)
                        shutil.copytree(baseline, bad_gen)
                        (bad_gen / bad_rel).write_text("CHANGED = 1\n", encoding="utf-8")
                        bad_snap = freeze_candidate(baseline, bad_gen, candidate.POLICY, root / ("s-" + Path(bad_rel).stem))
                        self.assertTrue(bad_snap.ok)
                        with self.assertRaisesRegex(ValueError, "existing package Python source"):
                            candidate.prepare_candidate(
                                bad_snap.snapshot, baseline_root=baseline, task=task, test_patch=test_patch,
                                directory=root / ("p-" + Path(bad_rel).stem), execution_deadline=end,
                            )

                # Valid preparation + validation.
                prepared = candidate.prepare_candidate(
                    sealed.snapshot, baseline_root=baseline, task=task, test_patch=test_patch,
                    directory=root / "prep-ok", execution_deadline=end,
                )
                candidate.validate_candidate_inputs(prepared, execution_deadline=end)
                self.assertEqual(
                    {p.name for p in prepared.inputs.iterdir()},
                    {"candidate.json", "config.json", "test.patch", "guest.py", "fixed_runtime.py"},
                )

                # Guest result validation: complete 57-case pass and failure rejections.
                expanded = candidate.member_spec(task)
                all_cases = expanded.fail_to_pass + expanded.pass_to_pass
                origin_sha = _sha((prepared.directory / "sealed" / "src" / "flask" / "__init__.py").read_bytes())
                edits_map = {
                    item["path"]: item["after"]
                    for item in json.loads((prepared.inputs / "candidate.json").read_bytes())
                }
                good_log = "\n".join(f"PASSED {case}" for case in all_cases) + "\n"
                good_guest = {
                    "native_log": good_log,
                    "exit_code": 0,
                    "native_stderr": "",
                    "dependencies": dict(runtime.DEPENDENCIES),
                    "edits": edits_map,
                    "origin": {
                        "path": "/tmp/work/src/flask/__init__.py",
                        "sha256": origin_sha,
                        "pytest_version": runtime.DEPENDENCIES["pytest"],
                    },
                }
                flask_result.validate_guest(prepared, good_guest, execution_deadline=end)

                for label, mutated in (
                    ("stderr", dict(good_guest, native_stderr="warn")),
                    ("exit_mismatch", dict(good_guest, exit_code=1)),
                    ("bad_exit_code", dict(good_guest, exit_code=2)),
                    ("deps", dict(good_guest, dependencies={"pytest": "0.0"})),
                    ("edits", dict(good_guest, edits={})),
                    ("origin", dict(good_guest, origin={"path": "/bad", "sha256": origin_sha, "pytest_version": "7.3.0"})),
                    ("duplicate_case", dict(good_guest, native_log=good_log + f"PASSED {all_cases[0]}\n")),
                    ("missing_case", dict(good_guest, native_log="\n".join(f"PASSED {c}" for c in all_cases[:-1]))),
                ):
                    with self.subTest(guest_rejection=label), self.assertRaises(ValueError):
                        flask_result.validate_guest(prepared, mutated, execution_deadline=end)

                # Drift detection in validate_candidate_inputs.
                with self.assertRaisesRegex(ValueError, "Public Flask 5063 preparation"):
                    candidate.validate_candidate_inputs(object(), execution_deadline=end)
                tampered_patch = prepared.inputs / "test.patch"
                saved_patch = tampered_patch.read_bytes()
                tampered_patch.write_bytes(saved_patch + b"# drift\n")
                with self.assertRaisesRegex(ValueError, "Flask 5063 material changed"):
                    candidate.validate_candidate_inputs(prepared, execution_deadline=end)
                tampered_patch.write_bytes(saved_patch)
                candidate.validate_candidate_inputs(prepared, execution_deadline=end)


class Flask5063RunnerAndTerminalSealTests(RunConfigTestCase):
    def _build_runner(self, root: Path, lease: dict, task: NativeTaskSpec, test_patch: bytes):
        baseline = root / "baseline"
        generation = root / "generation"
        _make_synthetic_flask_repo(baseline)
        shutil.copytree(baseline, generation)
        identity = RunIdentity(
            "flask5063-run",
            "flask5063-thread",
            task.instance_id,
            WorkspaceIdentity.from_root(generation),
        )
        spec_sha = _sha(_encoded(asdict(task)))
        model_sha = tree_fingerprint(baseline)
        patch_sha = _sha(test_patch)
        return baseline, generation, identity, spec_sha, model_sha, patch_sha

    def test_runner_rejects_foreign_task_before_paths(self):
        with patch("pathlib.Path.mkdir", side_effect=AssertionError("must not touch filesystem")):
            with self.assertRaisesRegex(ValueError, "Fixed Flask 5063 task spec required"):
                NativeFlask5063Runner(
                    object(), None,
                    baseline_root="unused", generation_root="unused", control_root="unused",
                    runtime_root="unused", test_patch=b"", lease={}, owner_root="unused",
                )

    def test_runner_permits_bind_attempt_and_finalize_resources_lifecycle(self):
        task, test_patch = _synthetic_flask_task()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
        ):
            root = Path(tmp).resolve()
            owner_root = root / "owner"
            with ownership.lease_owner(owner_root, pins=FLASK5063) as lease:
                baseline, generation, identity, spec_sha, model_sha, patch_sha = self._build_runner(
                    root, lease, task, test_patch
                )
                with (
                    patch.object(candidate, "SPEC_SHA256", spec_sha),
                    patch("agent.evaluation.native_flask5063_runner.MODEL_TREE_SHA256", model_sha),
                    patch("agent.evaluation.native_flask5063_runner.TEST_PATCH_SHA256", patch_sha),
                ):
                    runner = NativeFlask5063Runner(
                        task, identity,
                        baseline_root=baseline, generation_root=generation,
                        control_root=root / "control", runtime_root=root / "runtime",
                        test_patch=test_patch, lease=lease, owner_root=owner_root,
                    )
                    admission = NativeAdmission(runner)
                    self.assertTrue(admission.permits(runner.spec, runner, generation))
                    self.assertTrue(admission.permits(replace(runner.spec, timeout_seconds=CHECK_SECONDS - 1), runner, generation))
                    self.assertFalse(admission.permits(replace(runner.spec, timeout_seconds=CHECK_SECONDS + 1), runner, generation))
                    self.assertFalse(admission.permits(replace(runner.spec, argv=("python", "-m", "pytest", "other.py")), runner, generation))
                    self.assertFalse(admission.permits(runner.spec, runner, root / "other"))

                    # Running without bind_attempt returns EXECUTION_ERROR.
                    self.assertEqual(runner.run(runner.spec).status, VerificationCheckStatus.EXECUTION_ERROR)

                    # bind_attempt accepts valid STARTED baseline/post and rejects invalid/duplicate/concurrent.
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
                    self.assertFalse(runner.bind_attempt(make_attempt(run_id="other")))
                    self.assertFalse(runner.bind_attempt(make_attempt(repair_attempt=1)))
                    self.assertFalse(runner.bind_attempt(make_attempt(phase="post", repair_attempt=3)))
                    self.assertTrue(runner.bind_attempt(attempt))
                    self.assertFalse(runner.bind_attempt(attempt))

                    # Instance-overridden finalize_resources is ignored by NativeAdmission.
                    runner.finalize_resources = lambda: (_ for _ in ()).throw(
                        AssertionError("instance override must not be trusted")
                    )
                    seal = admission.finalize_resources(runner, generation)
                    self.assertEqual(seal, {"profile": "flask5063", "status": "CLEANED", "code": "owner_sealed"})
                    self.assertTrue(lease["closed"])
                    self.assertTrue(lease["cleanup_complete"])
                    self.assertFalse(admission.permits(runner.spec, runner, generation))

            # After lease_owner exits, recover still reports CLEANED (bind_attempts compatible).
            self.assertEqual(ownership.recover(owner_root, pins=FLASK5063)["status"], "CLEANED")

    def test_finalize_resources_failure_codes_and_agent_state_validation(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
        ):
            root = Path(tmp).resolve()
            owner_root = root / "owner"
            with ownership.lease_owner(owner_root, pins=FLASK5063) as lease:
                runner = object.__new__(NativeFlask5063Runner)
                runner._lease = lease
                runner._owner = lease["owner"]
                runner._owner_root = owner_root
                runner._deadlines = lease["_deadlines"]
                runner.generation_root = root / "gen"

                # Wrong pins -> owner_identity_changed.
                lease["_pins"] = PYTEST9359
                self.assertEqual(
                    NativeFlask5063Runner.finalize_resources(runner),
                    {"profile": "flask5063", "status": "UNKNOWN", "code": "owner_identity_changed"},
                )
                lease["_pins"] = FLASK5063

                # Expired cleanup deadline -> cleanup_seal_failed.
                with patch.object(ownership.time, "monotonic", return_value=lease["_deadlines"][1]):
                    self.assertEqual(
                        NativeFlask5063Runner.finalize_resources(runner),
                        {"profile": "flask5063", "status": "UNKNOWN", "code": "cleanup_seal_failed"},
                    )

                # Journal save failure -> cleanup_seal_failed.
                with patch.object(ownership, "save_lease", side_effect=OSError("disk full")):
                    self.assertEqual(
                        NativeFlask5063Runner.finalize_resources(runner),
                        {"profile": "flask5063", "status": "UNKNOWN", "code": "cleanup_seal_failed"},
                    )

                # creation_unknown -> cleanup_unknown.
                lease["creation_unknown"] = True
                self.assertEqual(
                    NativeFlask5063Runner.finalize_resources(runner),
                    {"profile": "flask5063", "status": "UNKNOWN", "code": "cleanup_unknown"},
                )

                # NativeAdmission workspace fault or swapped runner -> owner_identity_changed.
                admission = NativeAdmission(runner)
                with patch("agent.evaluation.native_runner.Path", side_effect=OSError("path fault")):
                    self.assertEqual(
                        admission.finalize_resources(runner, "."),
                        {"profile": "flask5063", "status": "UNKNOWN", "code": "owner_identity_changed"},
                    )
                admission.runner = object()
                self.assertEqual(
                    admission.finalize_resources(runner, "."),
                    {"profile": "flask5063", "status": "UNKNOWN", "code": "owner_identity_changed"},
                )

        # AgentState accepts valid flask5063 seals and rejects invalid/contradictory seals.
        state = AgentState(native_resource_seal={"profile": "flask5063", "status": "CLEANED", "code": "owner_sealed"})
        self.assertEqual(state.native_resource_seal["profile"], "flask5063")
        state_unknown = AgentState(
            native_resource_seal={"profile": "flask5063", "status": "UNKNOWN", "code": "cleanup_unknown"}
        )
        self.assertEqual(state_unknown.native_resource_seal["status"], "UNKNOWN")
        for invalid in (
            {"profile": "flask5063", "status": "CLEANED", "code": "cleanup_unknown"},
            {"profile": "flask5063", "status": "UNKNOWN", "code": "owner_sealed"},
            {"profile": "unreviewed_profile", "status": "CLEANED", "code": "owner_sealed"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                AgentState(native_resource_seal=invalid)

    def test_graph_terminal_sealing_for_flask5063_clean_and_unknown(self):
        for unknown in (False, True):
            with self.subTest(unknown=unknown), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                spec = VerificationSpec("authored", ("pytest", "--junitxml=report.xml"), ".", 30)
                config = self.make_config(root, verification_specs=(spec,), max_cost_usd=None)
                identity = RunIdentity(
                    f"flask5063-seal-{unknown}",
                    f"flask5063-thread-{unknown}",
                    "pallets__flask-5063",
                    WorkspaceIdentity.from_root(config.workspace_root),
                )
                request = StartRequest(
                    identity,
                    semantic_config_digest(config),
                    AgentCodeRevision("a" * 40, AgentRevisionStatus.KNOWN),
                )
                with (
                    ownership.lease_owner(root / "owner", pins=FLASK5063) as lease,
                    patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
                ):
                    runner = object.__new__(NativeFlask5063Runner)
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
                            NativeFlask5063Runner,
                            "run",
                            lambda self, s: structured_result(s, VerificationCheckStatus.PASS),
                        ),
                        patch.object(NativeFlask5063Runner, "permits", return_value=True),
                        patch.object(NativeFlask5063Runner, "bind_attempt", return_value=True),
                    ):
                        result = start_run(config, request, {}, graph_factory=factory, clock=lambda: 100.0)

                    self.assertEqual(result.status, DurableRunStatus.COMPLETED)
                    self.assertEqual(
                        result.state["outcome"],
                        WorkflowOutcome.FAILED if unknown else WorkflowOutcome.COMPLETED,
                    )
                    expected_seal = (
                        {"profile": "flask5063", "status": "UNKNOWN", "code": "cleanup_unknown"}
                        if unknown
                        else {"profile": "flask5063", "status": "CLEANED", "code": "owner_sealed"}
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
            with ownership.lease_owner(owner_root, pins=FLASK5063) as lease:
                runner = object.__new__(NativeFlask5063Runner)
                runner._lease = lease
                runner._owner = lease["owner"]
                runner._owner_root = owner_root
                runner._deadlines = lease["_deadlines"]
                runner.generation_root = root / "gen"

                first = NativeFlask5063Runner.finalize_resources(runner)
                self.assertEqual(first, {"profile": "flask5063", "status": "CLEANED", "code": "owner_sealed"})
                journal = json.loads((owner_root / "lease.json").read_bytes())
                self.assertEqual(journal["terminal_seal"]["owner"], lease["owner"])
                original_journal = (owner_root / "lease.json").read_bytes()

                # Guards remain active across repeat finalize_resources AND lease_owner.__exit__.
                guard_cleanup = patch.object(ownership, "_cleanup", side_effect=AssertionError("repeat cleanup"))
                guard_save = patch.object(ownership, "save_lease", side_effect=AssertionError("repeat write"))
                guard_cleanup.start()
                self.addCleanup(guard_cleanup.stop)
                guard_save.start()
                self.addCleanup(guard_save.stop)

                # Even after cleanup_deadline passes, repeat call returns cached CLEANED with zero writes/cleanup.
                with patch.object(ownership.time, "monotonic", return_value=lease["_deadlines"][1] + 30):
                    second = NativeFlask5063Runner.finalize_resources(runner)
                self.assertEqual(second, {"profile": "flask5063", "status": "CLEANED", "code": "owner_sealed"})

                # Tampering with cleanup_deadline or _deadlines is refused without writes/cleanup.
                saved_deadlines = lease["_deadlines"]
                saved_cleanup_deadline = lease["cleanup_deadline"]
                lease["cleanup_deadline"] = saved_cleanup_deadline + 10
                try:
                    self.assertEqual(
                        NativeFlask5063Runner.finalize_resources(runner),
                        {"profile": "flask5063", "status": "UNKNOWN", "code": "owner_identity_changed"},
                    )
                    lease["_deadlines"] = (saved_deadlines[0], saved_cleanup_deadline + 10)
                    runner._deadlines = lease["_deadlines"]
                    self.assertEqual(
                        NativeFlask5063Runner.finalize_resources(runner),
                        {"profile": "flask5063", "status": "UNKNOWN", "code": "cleanup_seal_failed"},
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
            with ownership.lease_owner(owner_root, pins=FLASK5063) as lease:
                name = FLASK5063.name_prefix + "a" * 32
                cid = "c" * 64
                ownership.begin_container(lease, name, owner_root, "sha256:" + "b" * 64, pins=FLASK5063)
                value = {
                    "Id": cid,
                    "Name": "/" + name,
                    "Image": "sha256:" + "b" * 64,
                    "Created": "now",
                    "Config": {
                        "Image": FLASK5063.image,
                        "Labels": {"org.opencontainers.image.version": "22.04", FLASK5063.label: lease["owner"]},
                    },
                }
                ownership.confirm_container(lease, name, value, pins=FLASK5063)

                runner = object.__new__(NativeFlask5063Runner)
                runner._lease = lease
                runner._owner = lease["owner"]
                runner._owner_root = owner_root
                runner._deadlines = lease["_deadlines"]
                runner.generation_root = root / "gen"

                def fail_rm(*args, **kwargs):
                    data = json.dumps([value]).encode() if args[0] == "inspect" else cid.encode()
                    return SimpleNamespace(returncode=1 if args[0] == "rm" else 0, stdout=data, stderr=b"")

                with patch.object(ownership, "command", side_effect=fail_rm):
                    seal = NativeFlask5063Runner.finalize_resources(runner)
                self.assertEqual(seal, {"profile": "flask5063", "status": "UNKNOWN", "code": "cleanup_unknown"})
                self.assertNotIn("terminal_seal", json.loads((owner_root / "lease.json").read_bytes()))

                # Allow context exit cleanup to succeed cleanly.
                allow_exit = patch.object(
                    ownership, "command", return_value=SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
                )
                allow_exit.start()
                self.addCleanup(allow_exit.stop)

    def test_runner_bind_attempts_enforces_cleanup_gate_and_passes_after_seal(self):
        task, test_patch = _synthetic_flask_task()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
        ):
            root = Path(tmp).resolve()
            owner_root = root / "owner"
            runtime_root = root / "runtime"
            with ownership.lease_owner(owner_root, pins=FLASK5063) as lease:
                baseline, generation, identity, spec_sha, model_sha, patch_sha = self._build_runner(
                    root, lease, task, test_patch
                )
                with (
                    patch.object(candidate, "SPEC_SHA256", spec_sha),
                    patch("agent.evaluation.native_flask5063_runner.MODEL_TREE_SHA256", model_sha),
                    patch("agent.evaluation.native_flask5063_runner.TEST_PATCH_SHA256", patch_sha),
                ):
                    runner = NativeFlask5063Runner(
                        task, identity,
                        baseline_root=baseline, generation_root=generation,
                        control_root=root / "control", runtime_root=runtime_root,
                        test_patch=test_patch, lease=lease, owner_root=owner_root,
                    )
                    # While owner lease is still active (uncleaned), bind_attempts refuses.
                    with self.assertRaisesRegex(ValueError, "Flask 5063 resource cleanup unconfirmed"):
                        runner.bind_attempts(object(), runtime_root=runtime_root)
                    self.assertEqual(
                        NativeFlask5063Runner.finalize_resources(runner),
                        {"profile": "flask5063", "status": "CLEANED", "code": "owner_sealed"},
                    )

            # After clean seal + lease exit, bind_attempts passes cleanup gate and delegates to bind_native_receipts.
            sentinel = object()
            with patch("agent.evaluation.native_flask5063_runner.bind_native_receipts", return_value=sentinel) as bind:
                bound = runner.bind_attempts("run-result", runtime_root=runtime_root)
            self.assertIs(bound, sentinel)
            self.assertEqual(bind.call_args.kwargs["expected_image"], candidate.IMAGE)

            # Unknown cleanup state after exit is still rejected by bind_attempts.
            owner_unknown = root / "owner-unknown"
            with ownership.lease_owner(owner_unknown, pins=FLASK5063) as bad_lease:
                bad_lease["creation_unknown"] = True
            runner._owner_root = owner_unknown
            with self.assertRaisesRegex(ValueError, "Flask 5063 resource cleanup unconfirmed"):
                runner.bind_attempts("run-result", runtime_root=runtime_root)

    def test_graph_runtime_failure_seals_resources_and_retains_original_error(self):
        for unknown in (False, True):
            with self.subTest(unknown=unknown), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                spec = VerificationSpec("authored", ("pytest", "--junitxml=report.xml"), ".", 30)
                config = self.make_config(root, verification_specs=(spec,), max_cost_usd=None)
                identity = RunIdentity(
                    f"flask5063-rtfail-{unknown}",
                    f"flask5063-rtthread-{unknown}",
                    "pallets__flask-5063",
                    WorkspaceIdentity.from_root(config.workspace_root),
                )
                request = StartRequest(
                    identity,
                    semantic_config_digest(config),
                    AgentCodeRevision("a" * 40, AgentRevisionStatus.KNOWN),
                )
                with (
                    ownership.lease_owner(root / "owner", pins=FLASK5063) as lease,
                    patch.object(ownership, "command", side_effect=AssertionError("no Docker RPC")),
                ):
                    runner = object.__new__(NativeFlask5063Runner)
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
                        {"profile": "flask5063", "status": "UNKNOWN", "code": "cleanup_unknown"}
                        if unknown
                        else {"profile": "flask5063", "status": "CLEANED", "code": "owner_sealed"}
                    )
                    self.assertEqual(result.state["native_resource_seal"], expected_seal)
                    with closing(sqlite3.connect(config.runtime_root / "checkpoints.sqlite", check_same_thread=False)) as conn:
                        saver = SqliteSaver(conn, serde=checkpoint_serializer())
                        cp = saver.get_tuple({"configurable": {"thread_id": identity.thread_id}})
                        self.assertEqual(cp.checkpoint["channel_values"]["native_resource_seal"], expected_seal)


if __name__ == "__main__":
    unittest.main()
