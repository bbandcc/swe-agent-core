"""Concrete Flask 5063 graph verifier bound to the native owner and receipt log."""
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
import time
import uuid

from agent.evaluation import native_nontls_container, native_nontls_lease
from agent.evaluation.native_flask5063.candidate import (
    IMAGE, MODEL_TREE_SHA256, POLICY, TEST_PATCH_SHA256, member_spec, prepare_candidate,
)
from agent.evaluation.native_nontls_profile import FLASK5063
from agent.evaluation.native_observer import native_observer_spec, observe_native_result
from agent.evaluation.native_receipts import bind_native_receipts
from agent.evaluation.native_result import NativeAttemptIdentity
from agent.evaluation.repository_candidate import freeze_candidate
from agent.evaluation.repository_observer import capture_tree, tree_fingerprint
from agent.runtime import RunIdentity
from agent.verification.contracts import (
    VerificationAttempt, VerificationAttemptStatus, VerificationCheckStatus, VerificationResult,
    VerificationSummary, verification_spec_digest,
)


CHECK_SECONDS = 195
_FLASK5063_TERMINAL_SEALED = object()


def _sha(data):
    return sha256(data).hexdigest()


def _root(path):
    return native_nontls_lease.ordinary(path, pins=FLASK5063)


class NativeFlask5063Runner:
    """Execute one persisted STARTED attempt at a time under the fixed lease."""

    def __init__(self, task, identity, *, baseline_root, generation_root, control_root,
                 runtime_root, test_patch, lease, owner_root):
        self._task, self._members = task, member_spec(task)
        self._test_patch = test_patch
        self._roots = tuple(map(_root, (baseline_root, generation_root, control_root, runtime_root, owner_root)))
        self._baseline, self.generation_root, self._control, self.runtime_root, self._owner_root = self._roots
        if any(a == b or a in b.parents or b in a.parents for i, a in enumerate(self._roots) for b in self._roots[i+1:]):
            raise ValueError('Flask 5063 runner roots overlap')
        if (type(identity) is not RunIdentity or identity.task_id != task.instance_id
                or identity.workspace.canonical_root != str(self.generation_root)
                or type(test_patch) is not bytes or _sha(test_patch) != TEST_PATCH_SHA256
                or any(tree_fingerprint(path) != MODEL_TREE_SHA256 for path in (self._baseline, self.generation_root))):
            raise ValueError('Flask 5063 runner inputs changed')
        self._lease, self._owner, self._identity = lease, lease.get('owner'), identity
        self._deadlines = lease.get('_deadlines')
        if not self._owner_active():
            raise ValueError('Flask 5063 owner lease required')
        self._control.mkdir()
        self._observer = self._control / 'observer'
        self.spec = self._spec = native_observer_spec(self._observer, timeout_seconds=CHECK_SECONDS)
        self._attempt = None
        self._seen = set()
        self._receipts, self._native, self._mapping = [], [], ()
        self._environment = None

    def _owner_active(self):
        lease = self._lease
        return (lease.get('_pins') is FLASK5063 and lease.get('_active') is True and lease.get('closed') is False
                and lease.get('owner') == self._owner and lease.get('creation_in_flight') is False
                and lease.get('creation_unknown') is False and _root(lease['directory']) == self._owner_root
                and lease['_deadlines'] == self._deadlines == (lease['deadline'], lease['cleanup_deadline'])
                and time.monotonic() < lease['deadline']
                and native_nontls_lease.recover(self._owner_root, pins=FLASK5063)['status'] == 'OWNER_ACTIVE')

    def permits(self, spec, workspace_root):
        try:
            return (self.spec == self._spec and self.run.__func__ is NativeFlask5063Runner.run
                    and type(spec.timeout_seconds) in (int, float) and 0 < spec.timeout_seconds <= CHECK_SECONDS
                    and replace(spec, timeout_seconds=CHECK_SECONDS) == self._spec
                    and _root(workspace_root) == self.generation_root
                    and tuple(map(_root, self._roots)) == self._roots
                    and self._roots == (self._baseline, self.generation_root, self._control, self.runtime_root, self._owner_root)
                    and self._members == member_spec(self._task) and _sha(self._test_patch) == TEST_PATCH_SHA256
                    and tree_fingerprint(self._baseline) == MODEL_TREE_SHA256 and self._owner_active())
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            return False

    def bind_attempt(self, attempt):
        if (type(attempt) is not VerificationAttempt or attempt.status is not VerificationAttemptStatus.STARTED
                or attempt.run_id != self._identity.run_id or attempt.task_id != self._identity.task_id
                or attempt.spec_digest != verification_spec_digest(self._spec)
                or attempt.spec_index != 0 or attempt.attempt_ordinal != 0
                or attempt.phase not in ('baseline', 'post') or not 0 <= attempt.repair_attempt <= 2
                or attempt.phase == 'baseline' and attempt.repair_attempt != 0
                or self._attempt is not None or attempt.attempt_id in self._seen):
            return False
        self._attempt = attempt
        return True

    def _source(self):
        return capture_tree(self.generation_root)[1]

    @staticmethod
    def _unverified(spec):
        return VerificationResult.create(name=spec.name, argv=spec.argv, cwd=spec.cwd,
            status=VerificationCheckStatus.EXECUTION_ERROR, exit_code=None, message='Native Flask 5063 verification incomplete')

    def run(self, spec):
        started = time.monotonic()
        attempt, self._attempt = self._attempt, None
        if attempt is None:
            return self._unverified(spec)
        self._seen.add(attempt.attempt_id)
        if not self.permits(spec, self.generation_root):
            return self._unverified(spec)
        end = min(started + spec.timeout_seconds, self._lease['deadline'])
        receipt = uuid.uuid4().hex
        case = self._control / receipt[:12]
        try:
            case.mkdir()
            sealed = freeze_candidate(self._baseline, self.generation_root, POLICY, case / 'snapshot')
            if not sealed.ok:
                raise ValueError('Flask 5063 candidate rejected')
            prepared = prepare_candidate(sealed.snapshot, baseline_root=self._baseline, task=self._task,
                test_patch=self._test_patch, directory=case / 'prepared', execution_deadline=end)
            if self._environment is not None and prepared.environment_sha256 != self._environment:
                raise ValueError('Flask 5063 execution environment changed')
            self._environment = prepared.environment_sha256
            remaining = end - time.monotonic() - 25
            if remaining <= 0:
                raise ValueError('Flask 5063 candidate preparation exhausted the deadline')
            observation = native_nontls_container.observe(prepared, self._lease, pins=FLASK5063,
                timeout_seconds=min(remaining, FLASK5063.case_limit_seconds), execution_deadline=end)
            if (observation['status'] != 'OBSERVED' or observation['cleanup_complete'] is not True
                    or observation['creation_unknown'] or observation['gate_released'] is not True):
                raise ValueError('Flask 5063 owned container did not complete')
            guest = json.loads((prepared.directory / 'guest-result.json').read_bytes())
            identity = NativeAttemptIdentity(self._task.instance_id, self._task.row_sha256, IMAGE, self._environment,
                prepared.candidate_sha256, receipt, attempt.phase, attempt.repair_attempt)
            result = observe_native_result(self._members, identity, expected_identity=identity, log=guest['native_log'],
                exit_code=guest['exit_code'], completed=True, cleanup_complete=True, directory=self._observer,
                runtime_root=self.runtime_root, timeout_seconds=min(25, end-time.monotonic()))
            if (result.verification.status is VerificationCheckStatus.EXECUTION_ERROR or result.native is None
                    or self._mapping not in ((), result.case_mapping) or _sha(self._source()) != prepared.candidate_sha256
                    or time.monotonic() >= end):
                return self._unverified(spec)
            summary = asdict(VerificationSummary.from_result(result.verification))
            self._mapping = result.case_mapping
            self._native.append(result.native)
            self._receipts.append({'receipt_id': receipt, 'source_hash': prepared.candidate_sha256,
                'result_digest': _sha(json.dumps(summary, sort_keys=True, default=str).encode())})
            return result.verification
        except (OSError, ValueError, TypeError, KeyError):
            return self._unverified(spec)

    def bind_attempts(self, result, *, runtime_root):
        if native_nontls_lease.recover(self._owner_root, pins=FLASK5063)['status'] != 'CLEANED':
            raise ValueError('Flask 5063 resource cleanup unconfirmed')
        return bind_native_receipts(result, spec=self._members, runtime_root=runtime_root,
            configured_runtime_root=self.runtime_root, generation_root=self.generation_root, receipts=self._receipts,
            native_attempts=tuple(self._native), source_reader=self._source, receipt_prefix='native_receipt=',
            case_mapping=self._mapping, expected_image=IMAGE, expected_environment_sha256=self._environment)

    def finalize_resources(self):
        """Close this original active owner before durable graph END, without replay."""
        result = {'profile': 'flask5063', 'status': 'UNKNOWN', 'code': 'cleanup_unknown'}
        try:
            lease = self._lease
            if (type(lease) is not dict or lease.get('_pins') is not FLASK5063
                    or lease.get('_active') is not True or not self._owner
                    or lease.get('owner') != self._owner
                    or _root(lease['directory']) != self._owner_root
                    or type(self._deadlines) is not tuple or len(self._deadlines) != 2
                    or lease.get('_deadlines') != self._deadlines
                    or (lease.get('deadline'), lease.get('cleanup_deadline')) != self._deadlines):
                result['code'] = 'owner_identity_changed'
                return result
            report = native_nontls_lease.seal_terminal(
                lease,
                pins=FLASK5063,
                cleanup_deadline=self._deadlines[1],
                token=_FLASK5063_TERMINAL_SEALED,
            )
            containers = lease.get('containers')
            if (report.get('status') == 'CLEANED' and report.get('cleanup_complete') is True
                    and lease.get('closed') is True and lease.get('cleanup_complete') is True
                    and lease.get('creation_unknown') is False and lease.get('creation_in_flight') is False
                    and type(containers) is list and all(row.get('removed') is True for row in containers)
                    and native_nontls_lease.terminal_owner_is_sealed(
                        lease, pins=FLASK5063, token=_FLASK5063_TERMINAL_SEALED
                    )):
                result.update(status='CLEANED', code='owner_sealed')
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            result['code'] = 'cleanup_seal_failed'
        return result
