"""Bind native observations to original durable audit data; never admit execution.

Only a concrete controller can establish the observations, pins and case mapping.
This module does not run a candidate, query SQLite, or authenticate foreign logs.
"""
from dataclasses import dataclass
import json
import re

from agent.evaluation.attempt_receipts import bind_attempt_receipts
from agent.evaluation.native_result import (
    NativeAttemptResult, NativeBaselineErrorPolicy, grade_native_attempts,
)
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.outcome import WorkflowOutcome
from agent.runtime.budget import BudgetSnapshot, CallKind, CallStatus
from agent.runtime.durable import DurableRunStatus
from agent.verification.contracts import RepairPolicy
from agent.verification.workflow import verification_failure_signature
from agent.runtime.trajectory import RunRecord
from agent.verification.contracts import VerificationCheckStatus, VerificationStatus
from agent.verification.evaluation import AcceptanceResult, classify_verification, evaluate_acceptance
from agent.workspace import WorkspacePathResolver, has_single_regular_file_link


@dataclass(frozen=True, slots=True)
class NativeBoundReceipt:
    receipt_id: str
    attempt_id: str
    phase: str
    repair_attempt: int
    source_sha256: str


@dataclass(frozen=True, slots=True)
class NativeReceiptAudit:
    resolved: bool
    issues: tuple[str, ...]
    bindings: tuple[NativeBoundReceipt, ...] = ()


def _feedback_history(state, record, intermediate):
    """Recheck the checkpoint's graph-owned repair evidence against original reports."""
    budget = state.get('budget')
    audit = record.budget
    if (type(budget) is not BudgetSnapshot or not audit
            or state.get('run_config_digest') != record.run_config_digest
            or budget.active or budget.has_unknown_outcome
            or budget.deadline_at != audit.get('deadline_at')
            or budget.cost_unknown is not audit.get('cost_unknown')
            or budget.steps_used > budget.max_steps
            or budget.max_steps != audit.get('max_steps')
            or budget.steps_used != audit.get('steps_used')
            or budget.max_cost_microusd != audit.get('max_cost_microusd')
            or budget.cost_microusd != audit.get('cost_microusd')
            or (budget.max_cost_microusd is not None and (
                budget.cost_unknown or budget.cost_microusd > budget.max_cost_microusd))
            or sum(r.kind is CallKind.MODEL and r.status is CallStatus.COMPLETED
                   for r in budget.reservations) < len(intermediate) + 1):
        return False
    signatures = tuple(verification_failure_signature((s,)) for s in intermediate)
    patches = state.get('repair_patch_digests', ())
    if (signatures != state.get('repair_failure_signatures', ())
            or type(patches) is not tuple or len(patches) != len(signatures)
            or any(type(p) is not str or not re.fullmatch('[a-f0-9]{64}', p) for p in patches)):
        return False
    return all(signature and (index == 0 or signature != signatures[index-1]
               or patches[index] != patches[index-1])
               for index, signature in enumerate(signatures))


def bind_native_receipts(result, *, spec, runtime_root, configured_runtime_root,
                         generation_root, receipts, native_attempts, source_reader,
                         receipt_prefix, case_mapping, expected_image,
                         expected_environment_sha256,
                         baseline_error_policy: NativeBaselineErrorPolicy | None = None,
                         allow_uncreated_terminal_error: bool = False) -> NativeReceiptAudit:
    """Require agreement of native data, original summaries, RunRecord and source.

    The caller supplies original checkpoint state and independently obtained pins.
    Receipt UUIDs remain distinct from original SHA attempt IDs. A true return is
    a data audit, not a replacement for the runner/SQLite integration control.
    """
    try:
        state = result.state or {}
        acceptance = state.get('acceptance')
        accepted = type(acceptance) is AcceptanceResult and acceptance.accepted is True
        attempts = state.get('verification_attempts', ())
        if (native_attempts == () and not receipts and not attempts
                and result.status is DurableRunStatus.FAILED and state.get('outcome') is WorkflowOutcome.FAILED
                and state.get('runtime_error_code') and not accepted):
            # Architect can terminate before baseline. There are no native results to grade.
            return NativeReceiptAudit(False, ('no_native_attempts',))
        uncreated_terminal = (
            allow_uncreated_terminal_error is True
            and not accepted
            and result.status is DurableRunStatus.COMPLETED
            and result.error_code is None
            and state.get('outcome') is WorkflowOutcome.FAILED
            and state.get('verification_status') is VerificationStatus.VERIFICATION_ERROR
            and isinstance(attempts, (tuple, list))
            and 1 <= len(attempts) <= 4
            and type(native_attempts) is tuple
            and len(native_attempts) == len(receipts) == len(attempts) - 1
        )
        if uncreated_terminal and not native_attempts:
            if (type(spec) is not NativeTaskSpec
                    or (baseline_error_policy is not None
                        and type(baseline_error_policy) is not NativeBaselineErrorPolicy)):
                return NativeReceiptAudit(False, ('native_audit_inputs_invalid',))
            original = bind_attempt_receipts(result, runtime_root=runtime_root,
                configured_runtime_root=configured_runtime_root, generation_root=generation_root,
                receipts=receipts, source_reader=source_reader, receipt_prefix=receipt_prefix,
                allow_unreceipted_terminal_error=True)
            if original:
                return NativeReceiptAudit(False, ('native_receipt_set_mismatch',))
            record_path = WorkspacePathResolver(runtime_root).resolve_file(result.record_ref)
            if (not record_path.ok or not has_single_regular_file_link(record_path.path)
                    or record_path.path.stat().st_size > 256 * 1024):
                return NativeReceiptAudit(False, ('original_record_unavailable',))
            record = RunRecord.from_dict(json.loads(record_path.path.read_text(encoding='utf-8')))
            policy = result.repair_policy
            default = RepairPolicy.REGRESSION_ONLY.value
            if (type(policy) is not RepairPolicy
                    or state.get('applied_repair_policy', policy.value) != policy.value
                    or (record.budget or {}).get('repair_policy', default) != policy.value):
                return NativeReceiptAudit(False, ('repair_policy_mismatch',))
            if (record.workflow_outcome != state['outcome'].value
                    or record.verification_status != state['verification_status'].value
                    or record.error_code != result.error_code):
                return NativeReceiptAudit(False, ('original_record_outcome_mismatch',))
            repair_count = state.get('repair_attempts')
            if (type(repair_count) is not int or repair_count != 0
                    or (attempts[0].phase, attempts[0].repair_attempt) != ('baseline', 0)
                    or attempts[0].task_id != spec.instance_id):
                return NativeReceiptAudit(False, ('original_repair_count_mismatch',))
            return NativeReceiptAudit(False, ('uncreated_terminal_verification_error',), ())
        if (type(spec) is not NativeTaskSpec or type(native_attempts) is not tuple
                or not 1 <= len(native_attempts) <= 4
                or any(type(a) is not NativeAttemptResult for a in native_attempts)
                or type(expected_environment_sha256) is not str
                or not re.fullmatch('[a-f0-9]{64}',expected_environment_sha256)
                or (baseline_error_policy is not None
                    and type(baseline_error_policy) is not NativeBaselineErrorPolicy)):
            return NativeReceiptAudit(False,('native_audit_inputs_invalid',))
        roster = spec.fail_to_pass+spec.pass_to_pass
        if (type(case_mapping) is not tuple or len(case_mapping)!=len(roster)
                or any(type(v) is not tuple or len(v)!=2
                    or any(type(s) is not str or not s for s in v) for v in case_mapping)):
            return NativeReceiptAudit(False,('case_mapping_invalid',))
        mapping = dict(case_mapping)
        if (len(mapping)!=len(case_mapping) or set(mapping)!=set(roster)
                or len(set(mapping.values()))!=len(mapping)):
            return NativeReceiptAudit(False,('case_mapping_invalid',))
        if accepted and (len(native_attempts) < 2 or result.status is not DurableRunStatus.COMPLETED
                or state.get('outcome') is not WorkflowOutcome.COMPLETED
                or state.get('verification_status') not in (VerificationStatus.IMPROVED, VerificationStatus.VERIFIED)):
            return NativeReceiptAudit(False, ('invalid_native_acceptance',))
        original = bind_attempt_receipts(result,runtime_root=runtime_root,
            configured_runtime_root=configured_runtime_root,generation_root=generation_root,
            receipts=receipts,source_reader=source_reader,receipt_prefix=receipt_prefix,
            allow_unreceipted_terminal_error=uncreated_terminal)
        record_path = WorkspacePathResolver(runtime_root).resolve_file(result.record_ref)
        if (not record_path.ok or not has_single_regular_file_link(record_path.path)
                or record_path.path.stat().st_size>256*1024):
            return NativeReceiptAudit(False,('original_record_unavailable',))
        record = RunRecord.from_dict(json.loads(record_path.path.read_text(encoding='utf-8')))
        policy = result.repair_policy
        default = RepairPolicy.REGRESSION_ONLY.value
        if (type(policy) is not RepairPolicy
                or state.get('applied_repair_policy', policy.value if not accepted else default) != policy.value
                or (record.budget or {}).get('repair_policy', default) != policy.value):
            return NativeReceiptAudit(False, ('repair_policy_mismatch',))
        if (record.workflow_outcome!=state['outcome'].value
                or record.verification_status!=state['verification_status'].value
                or record.error_code != result.error_code or (accepted and result.error_code is not None)):
            return NativeReceiptAudit(False,('original_record_outcome_mismatch',))
        observed = {a.identity.attempt_id:a for a in native_attempts}
        if (len(observed)!=len(native_attempts)
                or set(observed)!={v['receipt']['receipt_id'] for v in original}):
            return NativeReceiptAudit(False,('native_receipt_set_mismatch',))
        by_id = {a.attempt_id:a for a in state['verification_attempts']}
        ordered = sorted(original,key=lambda v:(v['phase']!='baseline',v['repair_attempt']))
        repair_count = state.get('repair_attempts')
        if uncreated_terminal:
            trailing = attempts[-1]
            full_phases = [(v['phase'], v['repair_attempt']) for v in ordered] + [
                (trailing.phase, trailing.repair_attempt)
            ]
            if (type(repair_count) is not int or not 0 <= repair_count <= 2
                    or len(ordered) != repair_count + 1
                    or trailing.task_id != spec.instance_id
                    or full_phases != [('baseline', 0)] + [('post', i) for i in range(len(ordered))]):
                return NativeReceiptAudit(False, ('original_repair_count_mismatch',))
        elif (type(repair_count) is not int or not 0 <= repair_count <= 2
                or len(ordered) != repair_count + 2 and accepted
                or len(ordered) not in (repair_count + 1, repair_count + 2)
                or [(v['phase'], v['repair_attempt']) for v in ordered]
                   != [('baseline', 0)] + [('post', i) for i in range(len(ordered) - 1)]):
            return NativeReceiptAudit(False,('original_repair_count_mismatch',))
        bindings, evidence, summaries = [], [], []
        for item in ordered:
            receipt = item['receipt']; native = observed[receipt['receipt_id']]
            identity = native.identity; summary = by_id[item['attempt_id']].result
            if (identity.task_id!=spec.instance_id or item['task_id']!=spec.instance_id
                    or identity.row_sha256!=spec.row_sha256
                    or identity.image!=expected_image
                    or identity.environment_sha256!=expected_environment_sha256
                    or identity.phase!=item['phase'] or identity.repair_attempt!=item['repair_attempt']
                    or identity.source_sha256!=receipt['source_hash']):
                return NativeReceiptAudit(False,('original_native_identity_mismatch',))
            expected_status = VerificationCheckStatus.PASS if native.exit_code==0 else VerificationCheckStatus.FAIL
            rejected_post = (
                not accepted and not uncreated_terminal and item is ordered[-1] and native.rejected_post_cases
                and state['outcome'] is WorkflowOutcome.FAILED
                and state['verification_status'] is VerificationStatus.VERIFICATION_ERROR
                and summary is not None and summary.status is VerificationCheckStatus.EXECUTION_ERROR
                and summary.report is None and summary.exit_code is None
            )
            if not rejected_post and (summary is None or summary.report is None or summary.status is not expected_status
                    or summary.exit_code!=native.exit_code
                    or set(summary.report.case_map)!=set(mapping.values())
                    or any(summary.report.case_map[mapping[c]].status.value!=
                        ('pass' if status=='PASSED' else 'fail') for c,status in native.parsed.cases)):
                return NativeReceiptAudit(False,('original_native_cases_mismatch',))
            bindings.append(NativeBoundReceipt(identity.attempt_id,item['attempt_id'],
                item['phase'],item['repair_attempt'],identity.source_sha256))
            evidence.append(native)
            summaries.append(summary)
        if uncreated_terminal:
            return NativeReceiptAudit(False, ('uncreated_terminal_verification_error',), tuple(bindings))
        if not accepted:
            return NativeReceiptAudit(False, ('graph_outcome_not_accepted',), tuple(bindings))
        baseline, post = (summaries[0],), (summaries[-1],)
        feedback = policy is RepairPolicy.BOUNDED_F2P_FEEDBACK
        if feedback and not _feedback_history(state, record, summaries[1:-1]):
            return NativeReceiptAudit(False, ('repair_history_invalid',))
        for summary in summaries[1:-1]:
            status = classify_verification(baseline, (summary,))
            if status is VerificationStatus.REGRESSION:
                continue
            if (not feedback or status not in (VerificationStatus.PRE_EXISTING_FAILURE,
                                               VerificationStatus.IMPROVED)
                    or not any(summary.report.case_map[mapping[c]].status.value == 'fail'
                               and baseline[0].report.case_map[mapping[c]].status.value == 'fail'
                               for c in spec.fail_to_pass)):
                return NativeReceiptAudit(False, ('illegal_repair_transition',))
        if (classify_verification(baseline,post) is not state['verification_status']
                or not evaluate_acceptance(baseline,post).accepted):
            return NativeReceiptAudit(False,('original_acceptance_policy_mismatch',))
        grade = grade_native_attempts(spec, tuple(evidence), repair_policy=policy,
                                      baseline_error_policy=baseline_error_policy)
        return NativeReceiptAudit(grade.resolved,grade.issues,tuple(bindings))
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return NativeReceiptAudit(False,('original_audit_binding_invalid',))
