"""Validate externally bound native evidence; never attest or admit execution.

The caller must obtain lifecycle facts and expected identities independently of
candidate output. These data checks cannot prevent a candidate forging its log.
"""
from dataclasses import dataclass
import re
from types import MappingProxyType

from agent.evaluation.native_django_baseline import (
    DJANGO15252_ROW_SHA256,
    DJANGO15252_TASK_ID,
    MIGRATION_LABEL,
    project_django15252_baseline_log,
)
from agent.evaluation.native_log import NativeLogResult, parse_native_log
from agent.verification.contracts import RepairPolicy
from agent.evaluation.native_task_spec import NativeTaskSpec

SYMPY18835_TASK_ID = 'sympy__sympy-18835'
SYMPY18835_ROW_SHA256 = '4bedb1b968f8c1408e9dca0fa17963696b125777817a0135fd684dd885547816'


class NativeCaseRejection(ValueError):
    """A bounded guest report failed case validation after edit hashes matched."""


@dataclass(frozen=True, slots=True)
class NativeBaselineErrorPolicy:
    """Closed baseline-only ERROR admission pin; never admits post ERROR."""
    task_id: str
    row_sha256: str
    allowed_cases: tuple[str, ...]

    def __post_init__(self):
        if (type(self.task_id) is not str or not re.fullmatch(r'[A-Za-z0-9_.-]{1,200}', self.task_id)
                or type(self.row_sha256) is not str or not re.fullmatch(r'[a-f0-9]{64}', self.row_sha256)
                or type(self.allowed_cases) is not tuple or not 1 <= len(self.allowed_cases) <= 64
                or any(type(case) is not str or not 1 <= len(case) <= 4096
                       or any(ord(c) < 32 or ord(c) == 127 for c in case)
                       for case in self.allowed_cases)
                or len(set(self.allowed_cases)) != len(self.allowed_cases)):
            raise ValueError('Invalid native baseline error policy')


REVIEWED_BASELINE_ERROR_POLICIES = MappingProxyType({
    DJANGO15252_TASK_ID: NativeBaselineErrorPolicy(
        DJANGO15252_TASK_ID,
        DJANGO15252_ROW_SHA256,
        (MIGRATION_LABEL,),
    ),
    SYMPY18835_TASK_ID: NativeBaselineErrorPolicy(
        SYMPY18835_TASK_ID,
        SYMPY18835_ROW_SHA256,
        ('test_uniq',),
    ),
})


def reviewed_baseline_error_policy(spec: NativeTaskSpec) -> NativeBaselineErrorPolicy | None:
    """Return the audited baseline ERROR policy for spec, or None."""
    if type(spec) is not NativeTaskSpec:
        raise ValueError('An externally prepared native task spec is required')
    policy = REVIEWED_BASELINE_ERROR_POLICIES.get(spec.instance_id)
    if (policy is None or policy.row_sha256 != spec.row_sha256
            or not set(policy.allowed_cases) <= set(spec.fail_to_pass)):
        return None
    return policy


def _validate_baseline_error_policy(
    spec: NativeTaskSpec, policy: NativeBaselineErrorPolicy | None
) -> frozenset[str]:
    if policy is None:
        return frozenset()
    if type(policy) is not NativeBaselineErrorPolicy:
        raise ValueError('Invalid native baseline error policy')
    reviewed = REVIEWED_BASELINE_ERROR_POLICIES.get(policy.task_id)
    if reviewed is None or policy != reviewed:
        raise ValueError('Unreviewed native baseline error policy')
    if spec.instance_id != policy.task_id or spec.row_sha256 != policy.row_sha256:
        raise ValueError('Baseline error policy does not match prepared task')
    if not set(policy.allowed_cases) <= set(spec.fail_to_pass):
        raise ValueError('Baseline error policy cases must belong to fail_to_pass')
    return frozenset(policy.allowed_cases)


@dataclass(frozen=True, slots=True)
class NativeAttemptIdentity:
    task_id: str
    row_sha256: str
    image: str
    environment_sha256: str
    source_sha256: str
    attempt_id: str
    phase: str
    repair_attempt: int

    def __post_init__(self):
        if (type(self.task_id) is not str or not re.fullmatch(r'[A-Za-z0-9_.-]{1,200}', self.task_id)
                or type(self.image) is not str or len(self.image) > 4096
                or not re.fullmatch(r'[a-z0-9][a-z0-9._:/-]*@sha256:[a-f0-9]{64}', self.image)
                or any(type(v) is not str or not re.fullmatch(r'[a-f0-9]{64}', v)
                       for v in (self.row_sha256, self.environment_sha256, self.source_sha256))
                or type(self.attempt_id) is not str or not re.fullmatch(r'[a-f0-9]{32}', self.attempt_id)
                or self.phase not in ('baseline', 'post') or type(self.repair_attempt) is not int
                or not 0 <= self.repair_attempt <= 2
                or self.phase == 'baseline' and self.repair_attempt != 0):
            raise ValueError('Invalid native attempt identity')


@dataclass(frozen=True, slots=True)
class NativeAttemptResult:
    identity: NativeAttemptIdentity
    parsed: NativeLogResult
    exit_code: int | None
    issues: tuple[str, ...]

    @property
    def valid(self) -> bool:
        return not self.issues

    @property
    def rejected_post_cases(self) -> bool:
        """Only completed post checks with case-level failures qualify."""
        return (
            self.identity.phase == "post" and self.exit_code == 1
            and "non_binary_case_status" in self.issues
            and set(self.issues) <= {
                "non_binary_case_status", "missing_case", "case_origin_missing",
                "incomplete_native_log", "unexpected_failure",
            }
            and any(status in {"MISSING", "ERROR"} for _, status in self.parsed.cases)
        )


@dataclass(frozen=True, slots=True)
class NativeTransitionResult:
    resolved: bool
    issues: tuple[str, ...]


def _roster(spec: NativeTaskSpec) -> tuple[str, ...]:
    if type(spec) is not NativeTaskSpec:
        raise ValueError('An externally prepared native task spec is required')
    # The parser validates the complete exact roster, even on lifecycle failure.
    return spec.fail_to_pass + spec.pass_to_pass


def _case_issues(parsed: NativeLogResult, roster: tuple[str, ...], exit_code, *,
                 allowed_error_cases: frozenset[str] = frozenset()) -> set[str]:
    issues = set(parsed.issues)
    if not parsed.complete:
        issues.add('incomplete_native_log')
    if tuple(case for case, _ in parsed.cases) != roster:
        issues.add('case_roster_mismatch')
    if (tuple(case for case, _ in parsed.case_origins) != roster
            or any(type(origin) is not str or not origin for _, origin in parsed.case_origins)):
        issues.add('case_origin_missing')
    if any(status not in (('PASSED', 'FAILED', 'ERROR') if case in allowed_error_cases else ('PASSED', 'FAILED'))
           for case, status in parsed.cases):
        issues.add('non_binary_case_status')
    all_passed = all(status == 'PASSED' for _, status in parsed.cases)
    if parsed.strict_passed != (parsed.complete and all_passed):
        issues.add('inconsistent_parser_result')
    if type(exit_code) is not int or exit_code not in (0, 1):
        issues.add('execution_exit_error')
    elif exit_code != int(not all_passed):
        issues.add('exit_case_mismatch')
    return issues


def validate_native_attempt(spec: NativeTaskSpec, observed_identity: NativeAttemptIdentity, *,
                            expected_identity: NativeAttemptIdentity, log: str,
                            exit_code: int | None, completed: bool,
                            cleanup_complete: bool,
                            baseline_error_policy: NativeBaselineErrorPolicy | None = None) -> NativeAttemptResult:
    """Validate one observation against the caller's independent expected pins.

    An ordinary baseline test failure can be valid evidence, but is never a
    successful transition by itself. Timeout, skipped/error cases and cleanup
    uncertainty fail closed, except for reviewed baseline-only F2P ERROR cases
    explicitly bound via baseline_error_policy. No Docker or host code is
    executed here.
    """
    roster = _roster(spec)
    allowed_error_cases = _validate_baseline_error_policy(spec, baseline_error_policy)
    if type(expected_identity) is not NativeAttemptIdentity or type(observed_identity) is not NativeAttemptIdentity:
        raise ValueError('Exact native identities required')
    if (expected_identity.task_id != spec.instance_id
            or expected_identity.row_sha256 != spec.row_sha256):
        raise ValueError('Expected identity does not belong to the prepared task')
    is_baseline = expected_identity.phase == 'baseline' and observed_identity.phase == 'baseline'
    parse_input = log
    extra_issues: set[str] = set()
    if (is_baseline and baseline_error_policy is not None
            and baseline_error_policy.task_id == DJANGO15252_TASK_ID):
        try:
            parse_input, _ = project_django15252_baseline_log(spec, log)
        except ValueError:
            extra_issues.add('baseline_traceback_review_failed')
    parsed = parse_native_log(spec.parser_id, parse_input, roster)
    issues = _case_issues(parsed, roster, exit_code,
                          allowed_error_cases=allowed_error_cases if is_baseline else frozenset())
    issues.update(extra_issues)
    if observed_identity != expected_identity:
        issues.add('attempt_identity_mismatch')
    if completed is not True:
        issues.add('execution_incomplete')
    if cleanup_complete is not True:
        issues.add('cleanup_unknown')
    return NativeAttemptResult(observed_identity, parsed, exit_code, tuple(sorted(issues)))


def grade_native_attempts(spec: NativeTaskSpec,
                          attempts: tuple[NativeAttemptResult, ...], *,
                          repair_policy: RepairPolicy = RepairPolicy.REGRESSION_ONLY,
                          baseline_error_policy: NativeBaselineErrorPolicy | None = None) -> NativeTransitionResult:
    """Grade one baseline and 1..3 consecutive posts from already bound evidence.

    All attempted repairs must be present, with one environment and the same
    raw test origins. This does not bind SQLite/RunRecords or authenticate logs;
    a future concrete runner must perform those independent checks as well.
    """
    roster = _roster(spec)
    allowed_error_cases = _validate_baseline_error_policy(spec, baseline_error_policy)
    if type(repair_policy) is not RepairPolicy:
        return NativeTransitionResult(False, ('repair_policy_invalid',))
    if (type(attempts) is not tuple or not 2 <= len(attempts) <= 4
            or any(type(a) is not NativeAttemptResult
                   or type(a.identity) is not NativeAttemptIdentity
                   or type(a.parsed) is not NativeLogResult for a in attempts)):
        return NativeTransitionResult(False, ('attempt_sequence_invalid',))
    issues = set()
    before, after = attempts[0], attempts[-1]
    if before.identity.source_sha256 == after.identity.source_sha256:
        issues.add('unchanged_final_source')
    if (before.identity.phase != 'baseline' or before.identity.repair_attempt != 0
            or any(a.identity.phase != 'post' or a.identity.repair_attempt != i
                   for i, a in enumerate(attempts[1:]))
            or len({a.identity.attempt_id for a in attempts}) != len(attempts)):
        issues.add('attempt_sequence_invalid')
    for attempt in attempts:
        identity = attempt.identity
        if (identity.task_id != spec.instance_id or identity.row_sha256 != spec.row_sha256
                or identity.image != before.identity.image
                or identity.environment_sha256 != before.identity.environment_sha256):
            issues.add('cross_attempt_identity_mismatch')
        case_allow = allowed_error_cases if attempt is before and identity.phase == 'baseline' else frozenset()
        if attempt.issues or _case_issues(attempt.parsed, roster, attempt.exit_code, allowed_error_cases=case_allow):
            issues.add('invalid_attempt_evidence')
        if attempt.parsed.case_origins != before.parsed.case_origins:
            issues.add('cross_attempt_origin_mismatch')
    old, new = dict(before.parsed.cases), dict(after.parsed.cases)
    previous = None
    for intermediate in attempts[1:-1]:
        current = dict(intermediate.parsed.cases)
        regression = any(old.get(case) == 'PASSED' and current.get(case) == 'FAILED'
                         for case in spec.pass_to_pass)
        pending = any(old.get(case) in ('FAILED', 'ERROR') and current.get(case) == 'FAILED'
                      for case in spec.fail_to_pass)
        feedback = repair_policy is RepairPolicy.BOUNDED_F2P_FEEDBACK
        if not regression and not (feedback and pending):
            issues.add('repair_without_regression')
        # Independent of graph patch history, reject an identical failed candidate.
        signature = (intermediate.identity.source_sha256, intermediate.parsed.cases)
        if feedback and signature == previous:
            issues.add('repair_stagnated')
        previous = signature
    if not spec.fail_to_pass or any(
        old.get(c) not in (('FAILED', 'ERROR') if c in allowed_error_cases else ('FAILED',))
        or new.get(c) != 'PASSED'
        for c in spec.fail_to_pass
    ):
        issues.add('f2p_transition')
    if any(old.get(c) != 'PASSED' or new.get(c) != 'PASSED' for c in spec.pass_to_pass):
        issues.add('p2p_transition')
    return NativeTransitionResult(not issues, tuple(sorted(issues)))
