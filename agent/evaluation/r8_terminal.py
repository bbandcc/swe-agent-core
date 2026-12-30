"""R8 release gate for completed tasks and controlled failures."""
from contextlib import closing
from dataclasses import asdict
from datetime import datetime
import json
import sqlite3
from uuid import UUID

from langgraph.checkpoint.sqlite import SqliteSaver

from agent.evaluation.attempt_receipts import read_original_record
from agent.evaluation.native_receipts import NativeReceiptAudit
from agent.outcome import WorkflowOutcome
from agent.runtime.budget import BudgetSnapshot, BudgetErrorCode
from agent.runtime.checkpointing import checkpoint_serializer
from agent.runtime.durable import DurableRunStatus, budget_record
from agent.verification.contracts import VerificationCheckStatus, VerificationStatus
from agent.verification.evaluation import AcceptanceReason, AcceptanceResult
from agent.verification.workflow import workflow_acceptance


def _same_channel(saved, live):
    # MsgPack restores tuples as lists. Other types matter, e.g. False == 0
    # and string-valued enums compare equal to their bare string values.
    if type(saved) in (tuple, list) and type(live) in (tuple, list):
        return len(saved) == len(live) and all(_same_channel(a, b) for a, b in zip(saved, live))
    return type(saved) is type(live) and saved == live


def _sqlite_versions(values):
    # Fresh R8 runs use SqliteSaver, which assigns string versions.
    return type(values) is dict and all(
        type(key) is str and key and type(version) is str and version
        for key, version in values.items()
    )


def _snapshot_metadata_valid(data):
    """get_tuple deserializes even when graph.get_state cannot read a snapshot."""
    timestamp = data.get("ts")
    if type(timestamp) is not str:
        return False
    try:
        if datetime.fromisoformat(timestamp).tzinfo is None:
            return False
    except ValueError:
        return False
    versions = data.get("channel_versions")
    seen = data.get("versions_seen")
    return (_sqlite_versions(versions) and data["channel_values"].keys() <= versions.keys()
            and type(seen) is dict and bool(seen)
            and all(type(node) is str and node and _sqlite_versions(reads) and reads.keys() <= versions.keys()
                    for node, reads in seen.items()))


def _checkpoint(runtime, identity, state):
    uri = (runtime / "checkpoints.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        saver = SqliteSaver(db, serde=checkpoint_serializer())
        cp = saver.get_tuple({"configurable": {"thread_id": identity.thread_id}})
        if not cp or db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            return False
        # LangGraph 1.2.11 writes v4 with UUIDv6 ids. SqliteSaver returns the
        # selected row key independently of the deserialized payload.
        data = cp.checkpoint
        row_id = cp.config["configurable"]["checkpoint_id"]
        if (type(data) is not dict or type(data.get("v")) is not int or data["v"] != 4
                or type(data.get("id")) is not str or data["id"] != row_id
                or UUID(row_id).version != 6 or type(data.get("channel_values")) is not dict
                or not _snapshot_metadata_valid(data)):
            return False
        saved = data["channel_values"]
        missing = object()
        return all(_same_channel(saved.get(k, missing), state.get(k, missing)) for k in (
            "acceptance", "developer_status", "baseline_verification", "post_verification",
            "run_identity", "run_config_digest", "budget", "agent_revision", "verification_status",
            "runtime_error_code", "native_resource_seal", "verification_attempts", "repair_attempts",
            "repair_failure_signatures", "repair_patch_digests", "applied_repair_policy", "outcome",
        ))


def _record_matches(result, config, request):
    state = result.state or {}
    code = state.get("runtime_error_code")
    outcome = state.get("outcome")
    acceptance = state.get("acceptance")
    if acceptance is not None and (type(acceptance) is not AcceptanceResult
            or acceptance.accepted is not (acceptance.reason is AcceptanceReason.ACCEPTED)):
        return False
    if result.status is DurableRunStatus.FAILED:
        if (outcome is not WorkflowOutcome.FAILED or not isinstance(code, BudgetErrorCode)
                or code.value != result.error_code or (acceptance is not None and acceptance.accepted)):
            return False
    elif (result.status is not DurableRunStatus.COMPLETED or result.error_code is not None or code is not None
          or not isinstance(outcome, WorkflowOutcome) or outcome is WorkflowOutcome.PENDING):
        return False
    elif acceptance != workflow_acceptance(
        state.get("developer_status"), state.get("baseline_verification", ()), state.get("post_verification", ())
    ):
        return False
    if (state.get("run_identity") != request.identity or state.get("run_config_digest") != request.run_config_digest
            or state.get("agent_revision") != request.agent_revision or result.repair_policy is not config.repair_policy):
        return False

    record = read_original_record(result, runtime_root=config.runtime_root, configured_runtime_root=config.runtime_root,
                                  generation_root=config.workspace_root)
    budget = state.get("budget")
    if not isinstance(budget, BudgetSnapshot) or budget.active or budget.has_unknown_outcome:
        return False
    limits = BudgetSnapshot.create(max_steps=config.max_steps, max_cost_usd=config.max_cost_usd,
                                   deadline_at=record.started_at + config.timeout_seconds)
    return (record.record_ref == result.record_ref and record.run_config_digest == request.run_config_digest
            and record.agent_revision == asdict(request.agent_revision)
            and record.error_code == result.error_code and record.workflow_outcome == outcome.value
            and record.verification_status == getattr(state.get("verification_status"), "value", None)
            and budget.max_steps == limits.max_steps and budget.deadline_at == limits.deadline_at
            and budget.max_cost_microusd == limits.max_cost_microusd
            and json.dumps(record.budget, sort_keys=True)
            == json.dumps(budget_record(state, config.repair_policy), sort_keys=True))


def terminal_audit(runner, result, config, request, pins, issues):
    """A failed model call may finish a trial only with independently bound evidence."""
    state = result.state or {}
    if state.get("native_resource_seal") != dict(profile=pins.key, status="CLEANED", code="owner_sealed"):
        issues += ("native_seal_unconfirmed",)
    if result.audit_incomplete:
        issues += ("native_audit_incomplete",)
    try:
        if not _checkpoint(config.runtime_root, request.identity, state):
            issues += ("native_checkpoint_unconfirmed",)
    except Exception:
        issues += ("native_checkpoint_failed",)
    if issues:
        return None, issues
    try:
        audit = runner.bind_attempts(result, runtime_root=config.runtime_root)
        if type(audit) is not NativeReceiptAudit:
            return None, ("native_binding_missing",)
        if not runner.terminal_journal_matches():
            return None, ("native_owner_mismatch",)
    except Exception:
        return None, ("native_binding_failed",)
    try:
        if not _record_matches(result, config, request):
            return None, ("native_record_mismatch",)
    except Exception:
        return None, ("native_record_unavailable",)

    attempts = state.get("verification_attempts", ())
    if not getattr(state.get("acceptance"), "accepted", False):
        expected = ("graph_outcome_not_accepted",) if attempts else ("no_native_attempts",)
        normal_ok = (not audit.resolved and audit.issues == expected
                     and len(audit.bindings) == len(attempts))
        sealed_containers = getattr(runner, "sealed_container_count", None)
        uncreated_ok = (
            bool(attempts)
            and not audit.resolved
            and audit.issues == ("uncreated_terminal_verification_error",)
            and len(audit.bindings) == len(attempts) - 1
            and result.status is DurableRunStatus.COMPLETED
            and result.error_code is None
            and state.get("outcome") is WorkflowOutcome.FAILED
            and state.get("verification_status") is VerificationStatus.VERIFICATION_ERROR
            and attempts[-1].result is not None
            and attempts[-1].result.status is VerificationCheckStatus.EXECUTION_ERROR
            and attempts[-1].result.report is None
            and attempts[-1].result.exit_code is None
            and callable(sealed_containers)
            and sealed_containers() == len(audit.bindings)
        )
        if not normal_ok and not uncreated_ok:
            return None, ("native_binding_conflict",)
    elif not audit.resolved or audit.issues:
        return None, ("native_binding_conflict",)
    return audit, tuple(audit.issues)
