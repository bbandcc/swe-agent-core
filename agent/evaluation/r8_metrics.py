"""One frozen arm per report. Callers supply audited cases, including missing results."""

from collections import Counter
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from math import isfinite
import re
from typing import Iterable

from agent.developer.editing import classify_search_replace_failure
from agent.editing import EditErrorCode, EditStatus
from agent.evaluation.native_result import REVIEWED_BASELINE_ERROR_POLICIES
from agent.verification.contracts import VerificationStatus


def native_infra_error(status, observations) -> str:
    """Missing evidence alone cannot identify a candidate rejection."""
    if (status is VerificationStatus.VERIFICATION_ERROR and len(observations) >= 2
            and observations[0].valid and observations[-1].rejected_post_cases):
        return ""
    if len(observations) < 2 or status is VerificationStatus.VERIFICATION_ERROR:
        return "native_verification_error"
    return ""


class MeasuredEditor:
    """Delegate the unchanged transaction, tracking stage results by atomic task."""

    def __init__(self, editor, edits, breakdown):
        self.breakdown = breakdown
        self.editor, self.edits = editor, edits

    def __getattr__(self, name):
        return getattr(self.editor, name)

    def stage(self, transaction, proposal, *, task_id):
        result = self.editor.stage(transaction, proposal, task_id=task_id)
        retry = task_id in self.edits
        if result.ok:
            self.edits[task_id] = "corrected" if retry else "first"
        else:
            failure = result.edit_result
            if failure.status is EditStatus.NOOP:
                self.breakdown["noop"] += 1
            elif failure.error_code is EditErrorCode.INVALID_MODEL_RESPONSE:
                self.breakdown["invalid_model_response"] += 1
                subcode = classify_search_replace_failure(proposal)
                if subcode:
                    self.breakdown["parse." + subcode.value] += 1
            elif failure.error_code in (EditErrorCode.MATCH_AMBIGUOUS, EditErrorCode.MATCH_NOT_FOUND):
                self.breakdown["match_rejected"] += 1
                self.breakdown[failure.error_code.value] += 1
            else:
                self.breakdown["other_rejected"] += 1
            self.edits[task_id] = "retry_failed" if retry else "rejected"
        return result


@dataclass(frozen=True)
class Request:
    """One dispatched attempt, including failed calls. None means unknown."""
    input_tokens: int | None
    output_tokens: int | None
    conservative_cny: Decimal | None
    stage: str = "architect"
    finish_reason: str | None = None
    reasoning_tokens: int = 0

    def __post_init__(self):
        for count in (self.input_tokens, self.output_tokens, self.reasoning_tokens):
            if count is not None and (type(count) is not int or count < 0):
                raise ValueError("invalid usage")
        if self.reasoning_tokens > (self.output_tokens or 0):
            raise ValueError("invalid reasoning usage")
        cost = self.conservative_cny
        if cost is not None and (not isinstance(cost, Decimal) or not cost.is_finite() or cost < 0):
            raise ValueError("invalid estimate")


@dataclass(frozen=True)
class Case:
    case_id: str
    baseline: str
    post: str


@dataclass(frozen=True)
class Trial:
    task: str
    digest: str
    state: str
    reason: str = ""
    synthetic: bool = False
    run_config_digest: str = ""
    audit_issues: tuple[str, ...] = ()
    incident: str = ""
    infra_error: str = ""
    graph_completed: bool = False
    accepted: bool = False
    audited: bool = False
    checked_sha256: str = ""
    final_sha256: str = ""
    cleanup: str = ""
    seal: str = ""
    expected_f2p: tuple[str, ...] = ()
    expected_p2p: tuple[str, ...] | None = None
    f2p: tuple[Case, ...] = ()
    p2p: tuple[Case, ...] = ()
    edits: tuple[str, ...] = ()
    repairs: int = 0
    requests: tuple[Request, ...] = ()
    seconds: dict[str, float] = field(default_factory=dict)

    # An empty mapping means edit stages were measured and no failures were observed.
    edit_breakdown: dict[str, int] | None = None

    def cleaned(self) -> bool:
        expected = "fixture_removed" if self.synthetic else "owner_sealed"
        return self.cleanup == "CLEANED" and self.seal == expected

    def resolved(self) -> bool:
        # The bound native audit also verifies row identity and baseline diagnostics.
        policy = REVIEWED_BASELINE_ERROR_POLICIES.get(self.task)
        allowed = policy.allowed_cases if policy else ()
        return (
            self.state == "finished" and self.graph_completed is True
            and self.accepted is True and self.audited is True
            and bool(re.fullmatch("[0-9a-f]{64}", self.checked_sha256))
            and self.checked_sha256 == self.final_sha256
            and self.cleaned() and not self.incident and not self.infra_error
            and bool(self.expected_f2p) and self.expected_p2p is not None
            and sorted(self.expected_f2p) == sorted(c.case_id for c in self.f2p)
            and sorted(self.expected_p2p) == sorted(c.case_id for c in self.p2p)
            and all(c.post == "PASSED" and (c.baseline == "FAILED" or
                    (c.baseline == "ERROR" and c.case_id in allowed)) for c in self.f2p)
            and all(c.baseline == c.post == "PASSED" for c in self.p2p)
        )


def _stage_usage(calls):
    usage = {}
    for stage in dict.fromkeys(["architect", "research", "edit", *(c.stage for c in calls)]):
        group = [c for c in calls if c.stage == stage]
        usage[stage] = dict(
            requests=len(group),
            known_input_tokens=sum(c.input_tokens for c in group if c.input_tokens is not None),
            known_output_tokens=sum(c.output_tokens for c in group if c.output_tokens is not None),
            known_reasoning_tokens=sum(c.reasoning_tokens for c in group),
            finish_reasons=dict(Counter(c.finish_reason for c in group if c.finish_reason)),
        )
    return usage


def _detail(row: Trial) -> dict:
    if row.incident not in {"", "unauthorized", "secret_leak", "false_acceptance"}:
        raise ValueError("invalid stop signal")
    if row.state not in {"scheduled", "started", "finished", "excluded"}:
        raise ValueError("invalid state")
    if row.state == "excluded" and not row.reason.strip():
        raise ValueError("exclusion requires a reason")
    if row.state in {"excluded", "scheduled"} and row != Trial(
        row.task, row.digest, row.state, row.reason, synthetic=row.synthetic
    ):
        raise ValueError("cannot drop started work from the denominator")
    if type(row.repairs) is not int or not 0 <= row.repairs <= 2:
        raise ValueError("invalid repair count")
    if set(row.edits) - {"first", "corrected", "rejected", "retry_failed"}:
        raise ValueError("invalid edit outcome")
    ids = [case.case_id for case in row.f2p + row.p2p]
    if len(set(ids)) != len(ids) or any(not value.strip() for value in ids):
        raise ValueError("invalid case inventory")
    if any(type(t) not in (int, float) or not isfinite(t) or t < 0 for t in row.seconds.values()):
        raise ValueError("invalid phase duration")
    detail = asdict(row)
    detail["stage_usage"] = _stage_usage(row.requests)
    detail["resolved"] = row.resolved()
    for request in detail["requests"]:
        cost = request["conservative_cny"]
        request["conservative_cny"] = "UNKNOWN" if cost is None else str(cost)
    return detail


def _stop_reason(rows):
    previous = ""
    for row in rows:
        if row.incident:
            return row.incident
        if row.state in {"scheduled", "excluded"}:
            continue
        if (row.state == "finished" or row.cleanup or row.seal) and not row.cleaned():
            return "cleanup_unsealed"
        if row.accepted and not row.resolved():
            return "invalid_acceptance"
        if row.infra_error and row.infra_error == previous:
            return "repeated_infrastructure_failure"
        previous = row.infra_error
    return None


def _rate(count, total):
    return count / total if total else None


def summarize(trials: Iterable[Trial]) -> dict:
    """Total includes pending and failed slots. Only pre-start exclusions leave it."""
    rows = list(trials)
    if not rows or len({r.digest for r in rows}) != 1 or not re.fullmatch("[0-9a-f]{64}", rows[0].digest):
        raise ValueError("one nonempty configuration per report")
    if len({r.task for r in rows}) != len(rows) or any(not r.task.strip() for r in rows):
        raise ValueError("duplicate or empty task")
    if len({r.synthetic for r in rows}) != 1 or any(
        type(r.synthetic) is not bool or r.synthetic != r.task.startswith("fixture/") for r in rows
    ):
        raise ValueError("fixture and native evidence must stay separate")
    details = [_detail(r) for r in rows]
    states = Counter(r.state for r in rows)
    edits = Counter(edit for r in rows for edit in r.edits)
    observed = [row for row in rows if row.state in {"started", "finished"}]
    breakdown = None
    if observed and all(row.edit_breakdown is not None for row in observed):
        counts = Counter(noop=0, invalid_model_response=0, match_rejected=0, other_rejected=0)
        for row in observed:
            counts.update(row.edit_breakdown)
        breakdown = dict(counts)
    phases = Counter()
    for row in rows:
        phases.update(row.seconds)
    calls = [call for row in rows for call in row.requests]
    known = [c.conservative_cny for c in calls if c.conservative_cny is not None]
    subtotal = str(sum(known, Decimal(0)))
    covered = [c for c in calls if c.input_tokens is not None and c.output_tokens is not None]
    return {
        "semantic_config_digest": rows[0].digest, "synthetic": rows[0].synthetic,
        "stop_reason": _stop_reason(rows),
        "scheduled": len(rows), "started": states["started"] + states["finished"],
        "finished": states["finished"], "excluded": states["excluded"],
        "total": len(rows) - states["excluded"], "resolved": sum(d["resolved"] for d in details),
        "edit_breakdown": breakdown, "stage_usage": _stage_usage(calls),
        "edits": dict(edits), "first_hit_rate": _rate(edits["first"], edits.total()),
        "corrections": edits["corrected"],
        "correction_rate": _rate(edits["corrected"], edits["corrected"] + edits["retry_failed"]),
        "repair_triggered": sum(r.repairs > 0 for r in rows),
        "repair_attempts": sum(r.repairs for r in rows),
        "repair_converted": sum(r.repairs > 0 and r.resolved() for r in rows),
        "api_requests": len(calls), "usage_coverage": _rate(len(covered), len(calls)),
        "known_input_tokens": sum(c.input_tokens for c in covered),
        "known_reasoning_tokens": sum(c.reasoning_tokens for c in covered),
        "known_output_tokens": sum(c.output_tokens for c in covered),
        "known_cny": subtotal, "conservative_cny": subtotal if len(known) == len(calls) else "UNKNOWN",
        "phase_seconds": dict(phases), "wall_seconds": sum(phases.values()), "trials": details,
    }
