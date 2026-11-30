"""Concrete cooperative Seaborn3010 verification and native receipt audit."""
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import time
import uuid

from agent.evaluation.native_seaborn import candidate, container, profile, recover_seaborn
from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation.native_nontls_profile import SEABORN3010
from agent.evaluation.native_observer import native_observer_spec, observe_native_result
from agent.evaluation.native_receipts import bind_native_receipts
from agent.evaluation.native_result import NativeAttemptIdentity
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.runtime import RunIdentity
from agent.evaluation.repository_candidate import freeze_candidate
from agent.evaluation.repository_observer import capture_tree, tree_fingerprint
from agent.verification.contracts import (
    VerificationAttempt, VerificationAttemptStatus, VerificationCheckStatus,
    VerificationResult, VerificationSummary, verification_spec_digest,
)
def _ordinary(path):
    return ownership.ordinary(path,pins=SEABORN3010)


def _digest(value):
    return hashlib.sha256(profile.encoded(value)).hexdigest()


class NativeSeabornRunner:
    """Caller holds the fixed Seaborn owner lock until graph and cleanup finish.

    Only this fixed task and complete source view are supported.
    Native logs share the candidate's process and are not adversarial evidence.
    """

    def __init__(self, task, identity, *, baseline_root, generation_root,
                 control_root, runtime_root, test_patch, lease, owner_root):
        if type(task) is not NativeTaskSpec or _digest(asdict(task)) != profile.SPEC:
            raise ValueError('Fixed Seaborn spec required')
        if type(identity) is not RunIdentity:raise ValueError('Fixed Seaborn run identity required')
        roots = tuple(_ordinary(p) for p in
            (baseline_root, generation_root, control_root, runtime_root, owner_root))
        if any(a == b or a in b.parents or b in a.parents
               for i, a in enumerate(roots) for b in roots[i + 1:]):
            raise ValueError('Native Seaborn roots overlap')
        self.baseline_root, self.generation_root, self.root, self.runtime_root, self.owner_root = roots
        if (identity.task_id != task.instance_id
                or identity.workspace.canonical_root != str(self.generation_root)
                or tree_fingerprint(self.baseline_root) != profile.BASELINE
                or tree_fingerprint(self.generation_root) != profile.BASELINE):
            raise ValueError('Native Seaborn source/identity mismatch')
        if (_ordinary(lease['directory']) != self.owner_root
                or lease.get('_pins') is not SEABORN3010 or not lease.get('_active') or lease['closed']
                or lease.get('creation_unknown') or lease.get('creation_in_flight')
                or lease.get('_deadlines')!=(lease.get('deadline'),lease.get('cleanup_deadline'))
                or time.monotonic()>=lease['deadline']
                or recover_seaborn(self.owner_root)['status'] != 'OWNER_ACTIVE'):
            raise ValueError('Active Seaborn owner lease required')
        if type(test_patch) is not bytes or profile.sha(test_patch) != profile.TEST_PATCH:
            raise ValueError('Fixed Seaborn test patch required')
        if time.monotonic()>=lease['deadline']:raise ValueError('Seaborn owner deadline exhausted')
        self.root.mkdir(exist_ok=False)
        self.task, self.identity, self.lease = task, identity, lease
        self.policy = candidate.fixed_policy()
        self.test_patch = test_patch
        self.execution_root = self.root / 'observer'
        self.spec = native_observer_spec(self.execution_root, timeout_seconds=300)
        self._spec, self._run = self.spec, self.run
        self._roots = roots
        self._owner = lease['owner']
        self._code = candidate.host_identity()
        self._pending = None
        self._seen = set()
        self.receipts, self.native_attempts, self.case_mapping = [], [], ()
        self.environment_sha = None

    def permits(self, spec, workspace_root):
        try:
            return (self.spec == self._spec and replace(spec, timeout_seconds=300) == self._spec
                and type(spec.timeout_seconds) in (int,float) and 0 < spec.timeout_seconds <= 300 and self.run == self._run
                and Path(workspace_root).resolve() == self.generation_root
                and self._roots == (self.baseline_root, self.generation_root, self.root,
                    self.runtime_root, self.owner_root)
                and _digest(asdict(self.task)) == profile.SPEC
                and self.policy == candidate.fixed_policy()
                and profile.sha(self.test_patch) == profile.TEST_PATCH
                and candidate.host_identity() == self._code
                and tree_fingerprint(self.baseline_root) == profile.BASELINE
                and self.lease.get('_active') and not self.lease['closed']
                and self.lease['owner'] == self._owner
                and _ordinary(self.lease['directory']) == self.owner_root
                and not self.lease['creation_unknown'] and not self.lease['creation_in_flight']
                and time.monotonic() < self.lease['deadline']
                and recover_seaborn(self.owner_root)['status'] == 'OWNER_ACTIVE')
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def bind_attempt(self, attempt):
        if (type(attempt) is not VerificationAttempt
                or attempt.status is not VerificationAttemptStatus.STARTED
                or attempt.run_id != self.identity.run_id or attempt.task_id != self.task.instance_id
                or attempt.spec_digest != verification_spec_digest(self.spec)
                or attempt.spec_index != 0 or attempt.attempt_ordinal != 0
                or not 0 <= attempt.repair_attempt <= 2
                or attempt.phase == 'baseline' and attempt.repair_attempt != 0
                or attempt.attempt_id in self._seen or self._pending is not None):
            return False
        self._pending = attempt
        return True

    def _source(self):
        return capture_tree(self.generation_root)[1]

    def run(self, spec):
        started = time.monotonic()
        attempt, self._pending = self._pending, None
        if attempt is None:return self._error(spec)
        self._seen.add(attempt.attempt_id)
        if not self.permits(spec,self.generation_root):return self._error(spec)
        deadline = min(started + spec.timeout_seconds, self.lease['deadline'])
        receipt = uuid.uuid4().hex
        case = self.root / receipt[:12]
        try:
            case.mkdir(exist_ok=False)
            frozen = freeze_candidate(self.baseline_root, self.generation_root, self.policy, case / 'snapshot')
            if not frozen.ok:
                raise ValueError('Seaborn candidate rejected')
            prepared = candidate.prepare_candidate(frozen.snapshot, self.policy,
                baseline_root=self.baseline_root, task=self.task, test_patch=self.test_patch,
                directory=case / 'prepared',execution_deadline=deadline)
            if self.environment_sha is None:
                self.environment_sha = prepared.environment_sha256
            elif self.environment_sha != prepared.environment_sha256:
                raise ValueError('Seaborn baseline/post environment changed')
            remaining = deadline - time.monotonic()
            if remaining <= 30:
                raise ValueError('Seaborn preparation exhausted deadline')
            observed = container.observe(prepared, self.lease, timeout_seconds=min(240, remaining - 30),execution_deadline=deadline)
            if (observed.get('status') != 'OBSERVED' or not observed.get('cleanup_complete')
                    or observed.get('creation_unknown') or not observed.get('gate_released')):
                raise ValueError('Seaborn execution incomplete')
            guest = json.loads((prepared.directory / 'guest-result.json').read_text(encoding='utf-8'))
            source_sha = frozen.snapshot.tree_sha256
            if (guest.get('candidate_sha256') != source_sha
                    or guest.get('environment_sha256') != self.environment_sha):
                raise ValueError('Seaborn observation identity changed')
            native_identity = NativeAttemptIdentity(self.task.instance_id, self.task.row_sha256,
                profile.IMAGE, self.environment_sha, source_sha, receipt,
                attempt.phase, attempt.repair_attempt)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError('Seaborn check deadline exhausted')
            result = observe_native_result(self.task, native_identity, expected_identity=native_identity,
                log=guest['native_log'], exit_code=guest.get('exit_code'),
                completed=guest.get('phase') == 'completed', cleanup_complete=observed['cleanup_complete'],
                directory=self.execution_root, runtime_root=self.runtime_root,
                timeout_seconds=min(30, remaining))
            if result.verification.status is VerificationCheckStatus.EXECUTION_ERROR:
                return result.verification
            if profile.sha(self._source()) != source_sha:
                raise ValueError('Seaborn final source changed')
            if time.monotonic() >= deadline:
                raise ValueError('Seaborn observer/source audit exhausted deadline')
            self.case_mapping = result.case_mapping
            self.native_attempts.append(result.native)
            self.receipts.append({'receipt_id': receipt, 'source_hash': source_sha,
                'result_digest': hashlib.sha256(json.dumps(asdict(
                    VerificationSummary.from_result(result.verification)), sort_keys=True, default=str).encode()).hexdigest()})
            return result.verification
        except (OSError, ValueError, TypeError, KeyError):
            return self._error(spec)

    def bind_attempts(self, result, *, runtime_root):
        if (not self.lease.get('cleanup_complete') or not self.lease['closed']
                or self.lease.get('creation_unknown')
                or recover_seaborn(self.owner_root)['status'] != 'CLEANED'):
            raise ValueError('Global Seaborn cleanup incomplete')
        return bind_native_receipts(result, spec=self.task, runtime_root=runtime_root,
            configured_runtime_root=self.runtime_root, generation_root=self.generation_root,
            receipts=self.receipts, native_attempts=tuple(self.native_attempts), source_reader=self._source,
            receipt_prefix='native_receipt=', case_mapping=self.case_mapping,
            expected_image=profile.IMAGE, expected_environment_sha256=self.environment_sha)

    @staticmethod
    def _error(spec):
        return VerificationResult.create(name=spec.name, argv=spec.argv, cwd=spec.cwd,
            status=VerificationCheckStatus.EXECUTION_ERROR, exit_code=None,
            message='Native Seaborn execution could not be verified')
