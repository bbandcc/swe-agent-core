"""Offline contracts for declarative NoTLS runner profiles and GenericNoTlsNativeRunner."""
from copy import copy
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation.native_flask5063_runner import NativeFlask5063Runner
from agent.evaluation.native_generic_runner import (
    GenericNoTlsNativeRunner,
    REVIEWED_RUNNER_PROFILES,
    canonical_runner_profile,
)
from agent.evaluation.native_nontls_profile import (
    CANONICAL_NOTLS_PROFILES,
    FLASK4045,
    FLASK5063,
    PYTEST9359,
    SYMPY14308,
    XARRAY4493,
)
from agent.evaluation.native_runner import NativeAdmission
from agent.evaluation.native_sympy14308_runner import NativeSympy14308Runner
from agent.evaluation.repository_observer import tree_fingerprint
from agent.runtime import RunIdentity, WorkspaceIdentity
from agent.runtime.revision import WorkspaceRevision, WorkspaceRevisionReason
from agent.verification import VerificationAttempt, VerificationCheckStatus
from tests.evaluation.test_native_flask5063 import _make_synthetic_flask_repo, _synthetic_flask_task


class GenericNoTlsProfileAndRunnerTests(unittest.TestCase):
    def test_canonical_runner_profile_is_closed_and_frozen(self):
        profile = REVIEWED_RUNNER_PROFILES['flask5063']
        self.assertIs(canonical_runner_profile(profile), profile)
        with self.assertRaises(FrozenInstanceError):
            profile.check_seconds = 999
        for foreign in (None, 'flask5063', object(), copy(profile), replace(profile)):
            with self.subTest(foreign=type(foreign).__name__), self.assertRaises(ValueError):
                canonical_runner_profile(foreign)
        # Declarative profile fields exist on all canonical NoTLS pins.
        self.assertIn(FLASK5063, CANONICAL_NOTLS_PROFILES)
        self.assertTrue(FLASK5063.terminal_sealable)
        self.assertTrue(SYMPY14308.terminal_sealable)
        self.assertTrue(XARRAY4493.terminal_sealable)
        self.assertFalse(FLASK4045.terminal_sealable)
        self.assertFalse(PYTEST9359.terminal_sealable)

    def test_existing_runners_share_generic_base_and_disallow_unreviewed_subclasses(self):
        self.assertTrue(issubclass(NativeFlask5063Runner, GenericNoTlsNativeRunner))
        self.assertTrue(issubclass(NativeSympy14308Runner, GenericNoTlsNativeRunner))

        class ForeignGenericSubclass(GenericNoTlsNativeRunner):
            pass

        with self.assertRaises(ValueError):
            NativeAdmission(object.__new__(ForeignGenericSubclass))
        # Uninitialized GenericNoTlsNativeRunner without a canonical profile is refused.
        with self.assertRaises(ValueError):
            NativeAdmission(object.__new__(GenericNoTlsNativeRunner))
        # Partially initialized GenericNoTlsNativeRunner fails closed in permits() without AttributeError.
        partial = object.__new__(GenericNoTlsNativeRunner)
        partial._profile = REVIEWED_RUNNER_PROFILES['flask5063']
        partial_admission = NativeAdmission(partial)
        self.assertFalse(partial_admission.permits(object(), partial, '.'))

    def test_generic_runner_rejects_unreviewed_profile_or_image_before_touching_filesystem(self):
        task, _ = _synthetic_flask_task()
        profile = REVIEWED_RUNNER_PROFILES['flask5063']
        with patch('pathlib.Path.mkdir', side_effect=AssertionError('must not touch filesystem')):
            with self.assertRaisesRegex(ValueError, 'canonical_runner_profile_required'):
                GenericNoTlsNativeRunner(
                    replace(profile),
                    task,
                    None,
                    baseline_root='unused',
                    generation_root='unused',
                    control_root='unused',
                    runtime_root='unused',
                    lease={},
                    owner_root='unused',
                    expected_model_tree_sha256='a' * 64,
                    prepare_candidate=lambda snapshot, directory, deadline: None,
                    expected_image=profile.pins.image,
                )
            with self.assertRaisesRegex(ValueError, 'Pinned runner image required'):
                GenericNoTlsNativeRunner(
                    profile,
                    task,
                    None,
                    baseline_root='unused',
                    generation_root='unused',
                    control_root='unused',
                    runtime_root='unused',
                    lease={},
                    owner_root='unused',
                    expected_model_tree_sha256='a' * 64,
                    prepare_candidate=lambda snapshot, directory, deadline: None,
                    expected_image='other/image@sha256:' + '0' * 64,
                )

    def test_generic_runner_lifecycle_admission_and_terminal_seal(self):
        task, _ = _synthetic_flask_task()
        profile = REVIEWED_RUNNER_PROFILES['flask5063']
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, 'command', side_effect=AssertionError('no Docker RPC')),
        ):
            root = Path(tmp).resolve()
            baseline = root / 'baseline'
            generation = root / 'generation'
            owner_root = root / 'owner'
            runtime_root = root / 'runtime'
            _make_synthetic_flask_repo(baseline)
            shutil.copytree(baseline, generation)
            model_sha = tree_fingerprint(baseline)
            identity = RunIdentity(
                'generic-run',
                'generic-thread',
                task.instance_id,
                WorkspaceIdentity.from_root(generation),
            )
            with ownership.lease_owner(owner_root, pins=FLASK5063) as lease:
                runner = GenericNoTlsNativeRunner(
                    profile,
                    task,
                    identity,
                    baseline_root=baseline,
                    generation_root=generation,
                    control_root=root / 'control',
                    runtime_root=runtime_root,
                    lease=lease,
                    owner_root=owner_root,
                    expected_model_tree_sha256=model_sha,
                    prepare_candidate=lambda snapshot, directory, deadline: None,
                    expected_image=FLASK5063.image,
                )
                admission = NativeAdmission(runner)
                self.assertTrue(admission.permits(runner.spec, runner, generation))
                self.assertEqual(runner.run(runner.spec).status, VerificationCheckStatus.EXECUTION_ERROR)

                attempt = VerificationAttempt.started(
                    run_id=identity.run_id,
                    task_id=task.instance_id,
                    phase='baseline',
                    repair_attempt=0,
                    spec_index=0,
                    spec=runner.spec,
                    attempt_ordinal=0,
                    workspace_revision=WorkspaceRevision.unknown(WorkspaceRevisionReason.NOT_GIT),
                )
                self.assertTrue(runner.bind_attempt(attempt))
                self.assertFalse(runner.bind_attempt(attempt))

                # Instance override on finalize_resources is ignored by NativeAdmission.
                runner.finalize_resources = lambda: (_ for _ in ()).throw(AssertionError('override ignored'))
                # Tampering with runner._profile fails closed in both permits() and finalize_resources().
                runner._profile = REVIEWED_RUNNER_PROFILES['sympy14308']
                self.assertFalse(admission.permits(runner.spec, runner, generation))
                self.assertEqual(
                    admission.finalize_resources(runner, generation),
                    {'profile': 'flask5063', 'status': 'UNKNOWN', 'code': 'owner_identity_changed'},
                )
                runner._profile = profile

                # Post-init tampering with _observed_task or _expected_image fails closed in permits().
                saved_task = runner._observed_task
                runner._observed_task = replace(saved_task, row_sha256='9' * 64)
                self.assertFalse(admission.permits(runner.spec, runner, generation))
                runner._observed_task = saved_task
                runner._expected_image = 'other/image@sha256:' + '9' * 64
                self.assertFalse(admission.permits(runner.spec, runner, generation))
                runner._expected_image = FLASK5063.image
                self.assertTrue(admission.permits(runner.spec, runner, generation))

                seal = admission.finalize_resources(runner, generation)
                self.assertEqual(seal, {'profile': 'flask5063', 'status': 'CLEANED', 'code': 'owner_sealed'})
                self.assertFalse(admission.permits(runner.spec, runner, generation))

                # Repeat call past deadline returns cached CLEANED with zero writes.
                with (
                    patch.object(ownership, '_cleanup', side_effect=AssertionError('repeat cleanup')),
                    patch.object(ownership, 'save_lease', side_effect=AssertionError('repeat write')),
                    patch.object(ownership.time, 'monotonic', return_value=lease['_deadlines'][1] + 30),
                ):
                    self.assertEqual(
                        admission.finalize_resources(runner, generation),
                        {'profile': 'flask5063', 'status': 'CLEANED', 'code': 'owner_sealed'},
                    )

            from agent.runtime.durable import DurableRunResult, DurableRunStatus
            from agent.verification import RepairPolicy

            # Preserve the complete trusted result through the cleanup gate.
            def audit(result, *, expected_image, baseline_error_policy, **evidence):
                self.assertEqual(expected_image, FLASK5063.image)
                self.assertIs(baseline_error_policy, profile.baseline_error_policy)
                return result.repair_policy

            with patch('agent.evaluation.native_generic_runner.bind_native_receipts', audit):
                default = DurableRunResult(DurableRunStatus.COMPLETED)
                self.assertIs(runner.bind_attempts(default, runtime_root=runtime_root),
                              RepairPolicy.REGRESSION_ONLY)
                feedback = replace(default, repair_policy=RepairPolicy.BOUNDED_F2P_FEEDBACK)
                self.assertIs(runner.bind_attempts(feedback, runtime_root=runtime_root),
                              RepairPolicy.BOUNDED_F2P_FEEDBACK)

    def test_freeze_candidate_failure_preserves_safe_error_subcode_without_paths(self):
        from agent.evaluation.repository_candidate import CandidateSnapshotResult

        task, _ = _synthetic_flask_task()
        profile = REVIEWED_RUNNER_PROFILES['flask5063']
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, 'command', side_effect=AssertionError('no Docker RPC')),
        ):
            root = Path(tmp).resolve()
            baseline = root / 'baseline'
            generation = root / 'generation'
            owner_root = root / 'owner'
            runtime_root = root / 'runtime'
            _make_synthetic_flask_repo(baseline)
            shutil.copytree(baseline, generation)
            model_sha = tree_fingerprint(baseline)
            identity = RunIdentity(
                'generic-freeze-err',
                'generic-thread',
                task.instance_id,
                WorkspaceIdentity.from_root(generation),
            )
            with ownership.lease_owner(owner_root, pins=FLASK5063) as lease:
                runner = GenericNoTlsNativeRunner(
                    profile,
                    task,
                    identity,
                    baseline_root=baseline,
                    generation_root=generation,
                    control_root=root / 'control',
                    runtime_root=runtime_root,
                    lease=lease,
                    owner_root=owner_root,
                    expected_model_tree_sha256=model_sha,
                    prepare_candidate=lambda snapshot, directory, deadline: None,
                    expected_image=FLASK5063.image,
                )
                attempt = VerificationAttempt.started(
                    run_id=identity.run_id,
                    task_id=task.instance_id,
                    phase='baseline',
                    repair_attempt=0,
                    spec_index=0,
                    spec=runner.spec,
                    attempt_ordinal=0,
                    workspace_revision=WorkspaceRevision.unknown(WorkspaceRevisionReason.NOT_GIT),
                )
                self.assertTrue(runner.bind_attempt(attempt))
                with patch(
                    'agent.evaluation.native_generic_runner.freeze_candidate',
                    return_value=CandidateSnapshotResult(False, error_code='rename_io_error:winerror=5'),
                ):
                    result = runner.run(runner.spec)
                self.assertEqual(result.status, VerificationCheckStatus.EXECUTION_ERROR)
                self.assertIn('freeze_candidate:rename_io_error:winerror=5', result.message)
                self.assertNotIn('native_receipt=', result.message)
                self.assertNotIn('\n', result.message)
                self.assertNotIn(str(root), result.message)


if __name__ == '__main__':
    unittest.main()
