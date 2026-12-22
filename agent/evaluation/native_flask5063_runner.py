"""Concrete Flask 5063 graph verifier bound to the native owner and receipt log."""
from hashlib import sha256

from agent.evaluation.native_flask5063.candidate import (
    IMAGE,
    MODEL_TREE_SHA256,
    POLICY,
    TEST_PATCH_SHA256,
    member_spec,
    prepare_candidate,
)
from agent.evaluation.native_generic_runner import GenericNoTlsNativeRunner, REVIEWED_RUNNER_PROFILES
from agent.evaluation.native_receipts import bind_native_receipts


CHECK_SECONDS = REVIEWED_RUNNER_PROFILES['flask5063'].check_seconds


def _sha(data: bytes) -> str:
    return sha256(data).hexdigest()


class NativeFlask5063Runner(GenericNoTlsNativeRunner):
    """Execute one persisted STARTED attempt at a time under the fixed lease."""

    _PROFILE = REVIEWED_RUNNER_PROFILES['flask5063']

    def __init__(self, task, identity, *, baseline_root, generation_root, control_root,
                 runtime_root, test_patch, lease, owner_root):
        self._task, self._members = task, member_spec(task)
        self._test_patch = test_patch
        if type(test_patch) is not bytes or _sha(test_patch) != TEST_PATCH_SHA256:
            raise ValueError('Flask 5063 runner inputs changed')
        self._init_common(
            profile=self._PROFILE,
            observed_task=self._members,
            identity=identity,
            baseline_root=baseline_root,
            generation_root=generation_root,
            control_root=control_root,
            runtime_root=runtime_root,
            lease=lease,
            owner_root=owner_root,
            expected_model_tree_sha256=MODEL_TREE_SHA256,
            overlap_error='Flask 5063 runner roots overlap',
            inputs_error='Flask 5063 runner inputs changed',
            owner_error='Flask 5063 owner lease required',
        )

    def permits(self, spec, workspace_root):
        return self._permits_common(
            spec,
            workspace_root,
            expected_model_tree_sha256=MODEL_TREE_SHA256,
            extra_check=lambda: (
                self._observed_task == self._members == member_spec(self._task)
                and _sha(self._test_patch) == TEST_PATCH_SHA256
            ),
        )

    def run(self, spec):
        return self._run_attempt(
            spec,
            prepare_fn=lambda snapshot, directory, end: prepare_candidate(
                snapshot,
                baseline_root=self._baseline,
                task=self._task,
                test_patch=self._test_patch,
                directory=directory,
                execution_deadline=end,
            ),
            expected_image=IMAGE,
        )

    def bind_attempts(self, result, *, runtime_root):
        return self._bind_attempts_common(
            result,
            runtime_root=runtime_root,
            expected_image=IMAGE,
            cleanup_error_message='Flask 5063 resource cleanup unconfirmed',
            bind_fn=bind_native_receipts,
        )
