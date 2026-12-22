"""Run fixed SymPy 14308 verification attempts and bind the original receipts."""
from agent.evaluation.native_generic_runner import GenericNoTlsNativeRunner, REVIEWED_RUNNER_PROFILES
from agent.evaluation.native_nontls_profile import SYMPY14308
from agent.evaluation.native_receipts import bind_native_receipts
from agent.evaluation.native_sympy14308.candidate import prepare_candidate
from agent.evaluation.native_sympy14308_materials import MODEL_TREE_SHA256, RUNTIME_IMAGE, Sympy14308Materials
from agent.runtime import RunIdentity


POLICY = REVIEWED_RUNNER_PROFILES['sympy14308'].candidate_policy
CHECK_SECONDS = REVIEWED_RUNNER_PROFILES['sympy14308'].check_seconds


class NativeSympy14308Runner(GenericNoTlsNativeRunner):
    """Execute one persisted STARTED SymPy 14308 attempt under the fixed lease."""

    _PROFILE = REVIEWED_RUNNER_PROFILES['sympy14308']

    def __init__(self, materials, identity, *, baseline_root, generation_root, control_root,
                 runtime_root, lease, owner_root):
        if (type(materials) is not Sympy14308Materials
                or type(identity) is not RunIdentity
                or identity.task_id != SYMPY14308.task_id):
            raise ValueError('Fixed SymPy 14308 inputs required')
        self._materials = materials
        self._task = materials.task
        self._init_common(
            profile=self._PROFILE,
            observed_task=materials.task,
            identity=identity,
            baseline_root=baseline_root,
            generation_root=generation_root,
            control_root=control_root,
            runtime_root=runtime_root,
            lease=lease,
            owner_root=owner_root,
            expected_model_tree_sha256=MODEL_TREE_SHA256,
            overlap_error='Fixed, disjoint SymPy roots required',
            inputs_error='Fixed, disjoint SymPy roots required',
            owner_error='Active SymPy owner required',
        )

    def permits(self, spec, workspace_root):
        return self._permits_common(
            spec,
            workspace_root,
            expected_model_tree_sha256=MODEL_TREE_SHA256,
        )

    def run(self, spec):
        return self._run_attempt(
            spec,
            prepare_fn=lambda snapshot, directory, end: prepare_candidate(
                snapshot,
                self._materials,
                baseline_root=self._baseline,
                directory=directory,
                execution_deadline=end,
            ),
            expected_image=RUNTIME_IMAGE,
        )

    def bind_attempts(self, result, *, runtime_root):
        return self._bind_attempts_common(
            result,
            runtime_root=runtime_root,
            expected_image=RUNTIME_IMAGE,
            cleanup_error_message='SymPy resource cleanup unconfirmed',
            bind_fn=bind_native_receipts,
        )
