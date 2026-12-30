"""Developer graph that stages each file in memory before one final commit."""

from collections.abc import Mapping, Sequence
from functools import wraps
from dataclasses import replace
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.constants import END, START
from langgraph.graph import StateGraph
from langgraph.prebuilt import ToolNode

from agent.developer.editing import classify_search_replace_failure, extract_search_replace_old_text
from agent.developer.feedback import feedback_view
from agent.developer.runtime import DeveloperRuntime, default_developer_runtime
from agent.developer.state import (
    DeveloperErrorCode,
    DeveloperStatus,
    SoftwareDeveloperState,
)
from agent.common.tool_message_renderer import render_tool_messages
from agent.developer.workflow_support import (
    duplicate_file_task_error,
    failed_edit,
    invalid_state,
    route_after_commit,
    route_after_staging,
    route_after_task_advance,
    sanitize_research_messages,
    select_ambiguous_match_excerpt,
    select_local_edit_excerpt,
    should_continue_after_preparation,
    should_continue_implementation_research,
    should_start,
    start_implementing,
    strip_ai_tool_call_metadata,
)
from agent.editing import (
    CommittedEdit,
    EditErrorCode,
    EditOperation,
    EditResult,
    EditStatus,
    RecoveryResult,
    RecoveryStatus,
    WorkspaceSnapshot,
    WriteIntent,
)
from agent.editing.text import sha256
from agent.tools.codemap import codemap_tools
from agent.tools.search import search_tools
from agent.runtime import DurableBudgetBoundary
from agent.runtime.budget import BudgetErrorCode
from agent.runtime.secrets import KnownSecretFilter
from agent.runtime.trajectory import EventRecorder
from agent.workspace import WorkspaceAccessPolicy, workspace_access_scope

_FORMAT_HINTS = {
    "pseudo_tool_call": "Tools are disabled. Replace the tool call with a SEARCH/REPLACE block.",
    "empty_response": "The response was empty. Provide one complete SEARCH/REPLACE block.",
    "markdown_fence": "Remove the Markdown fence. Output the bare SEARCH/REPLACE block.",
    "multiple_blocks": "Return only one block for this atomic step.",
    "missing_markers": "Use <<<<<<< SEARCH, ======= and >>>>>>> REPLACE on separate lines.",
    "extra_prose": "Remove all text outside the SEARCH/REPLACE block.",
    "multiple_separators": "Use one ======= separator. Avoid including heading underlines.",
    "empty_old_text": "Copy nonempty exact source text into SEARCH.",
    "malformed_block": "Order the markers as SEARCH, separator, REPLACE.",
}

_RECOVERY_COMMIT_ERRORS = frozenset(
    {
        EditErrorCode.WORKSPACE_NOT_FOUND,
        EditErrorCode.WORKSPACE_INVALID,
        EditErrorCode.PATH_INVALID,
        EditErrorCode.READ_FAILED,
        EditErrorCode.FILE_NOT_FOUND,
        EditErrorCode.FILE_EXISTS,
        EditErrorCode.HASH_MISMATCH,
        EditErrorCode.WRITE_FAILED,
        EditErrorCode.READ_DENIED,
        EditErrorCode.WRITE_DENIED,
        EditErrorCode.RECOVERY_CONFLICT,
    }
)


def create_developer_workflow(
    runtime: DeveloperRuntime | None = None,
    *,
    research_tools: Sequence[Any] | None = None,
    budget_boundary: DurableBudgetBoundary | None = None,
    secret_filter: KnownSecretFilter | None = None,
    event_recorder: EventRecorder | None = None,
    access_policy: WorkspaceAccessPolicy | None = None,
    run_id: str | None = None,
    task_id: str | None = None,
):
    runtime = runtime or default_developer_runtime()
    if type(runtime.format_retry_limit) is not int or runtime.format_retry_limit not in (0, 1):
        raise ValueError("Format retry limit must be 0 or 1")
    if type(runtime.local_retry_limit) is not int or not 0 <= runtime.local_retry_limit <= 2:
        raise ValueError("Local retry limit must be 0, 1 or 2")
    if runtime.max_research_turns is not None and (
        type(runtime.max_research_turns) is not int or runtime.max_research_turns < 1
    ):
        raise ValueError("Developer max_research_turns must be a positive integer or None")

    def render_observations(messages, *, for_editing: bool = False):
        sanitized = sanitize_research_messages(
            messages,
            drop_unexecuted_tool_calls=for_editing,
        )
        rendered = render_tool_messages(
            sanitized, last_n_observations=runtime.last_n_observations
        )
        if not for_editing:
            return rendered
        return strip_ai_tool_call_metadata(rendered)

    def next_model(state: SoftwareDeveloperState) -> str:
        if state.runtime_error_code is not None:
            return END
        remaining = runtime.remaining_model_requests
        if remaining is None:
            return "research"
        requests = remaining()
        if requests <= 0:
            return "exhausted"
        plan = state.active_implementation_plan
        if plan is None:
            return END
        edits = sum(len(task.atomic_tasks) for task in plan.tasks[state.current_task_idx:])
        return "edit" if requests <= edits - state.current_atomic_task_idx else "research"

    def exhausted(_: SoftwareDeveloperState) -> dict[str, Any]:
        # No provider dispatch failed. Leave the outer graph free to verify prior commits.
        return {
            "developer_status": DeveloperStatus.FAILED,
            "developer_error_code": DeveloperErrorCode.MODEL_REQUEST_LIMIT_EXCEEDED,
            "developer_message": "Model request budget exhausted before plan completion.",
            "current_file_transaction": None,
            "current_file_snapshot": None,
            "current_file_content": None,
        }

    def can_retry() -> bool:
        remaining = runtime.remaining_model_requests
        return remaining is None or remaining() > 0

    def after_prepare(state: SoftwareDeveloperState) -> str:
        return next_model(state) if should_continue_after_preparation(state) == "continue" else END

    def route_after_research(state: SoftwareDeveloperState) -> str:
        if not can_retry():
            return "exhausted"
        return should_continue_implementation_research(
            state, max_research_turns=runtime.max_research_turns
        )

    tools = list(
        search_tools + codemap_tools if research_tools is None else research_tools
    )

    def _committed_edit_update(
        state: SoftwareDeveloperState,
        transaction,
        result: EditResult,
        pending_write: WriteIntent | None,
    ) -> dict[str, Any]:
        """Append one applied edit idempotently to checkpoint-safe state."""
        try:
            if pending_write is not None:
                record = CommittedEdit.from_intent(pending_write, result)
            else:
                logical_task_id = task_id or f"task-{state.current_task_idx + 1}"
                record = CommittedEdit.create(
                    run_id=run_id or "local-run",
                    task_id=logical_task_id,
                    task_index=state.current_task_idx,
                    repair_attempt=state.repair_attempts,
                    transaction=transaction,
                    result=result,
                )
        except ValueError as error:
            return {
                "developer_status": DeveloperStatus.FAILED,
                "developer_message": str(error),
                "runtime_error_code": BudgetErrorCode.RECOVERY_CONFLICT,
                "runtime_message": str(error),
            }
        records = list(getattr(state, "committed_edits", ()))
        existing = next(
            (item for item in records if item.write_id == record.write_id), None
        )
        if existing is not None:
            if existing != record:
                return {
                    "developer_status": DeveloperStatus.FAILED,
                    "developer_message": "A committed edit identity has conflicting evidence.",
                    "runtime_error_code": BudgetErrorCode.RECOVERY_CONFLICT,
                    "runtime_message": "A committed edit identity has conflicting evidence.",
                }
            return {"committed_edits": tuple(records)}
        records.append(record)
        return {"committed_edits": tuple(records)}

    def prepare_model_values(
        state: SoftwareDeveloperState, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        if budget_boundary is None:
            return values, {}
        timeout, deadline_update = budget_boundary.model_dispatch_timeout(state)
        if deadline_update:
            return None, deadline_update
        assert timeout is not None
        values["_model_request_timeout_seconds"] = timeout
        return values, {}

    def validate_and_start(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        result = start_implementing(state)
        if result["developer_status"] is not DeveloperStatus.RUNNING:
            return result
        duplicate_error = duplicate_file_task_error(
            state, runtime.edit_executor().canonical_plan_path
        )
        if duplicate_error is not None:
            return {
                **result,
                "developer_status": DeveloperStatus.FAILED,
                "developer_error_code": DeveloperErrorCode.INVALID_PLAN,
                "developer_message": duplicate_error,
            }
        check_write = getattr(runtime.edit_executor(), "check_write", None)
        if callable(check_write) and state.active_implementation_plan is not None:
            for task in state.active_implementation_plan.tasks:
                denied = check_write(task.file_path)
                if denied is not None:
                    return {
                        **result,
                        **failed_edit(denied),
                    }
        return result

    def prepare_for_implementation(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        plan = state.active_implementation_plan
        if plan is None:
            return invalid_state("The Developer has no implementation plan.")
        current_task = plan.tasks[state.current_task_idx]
        started = runtime.edit_executor().begin(current_task.file_path)
        if not started.ok:
            assert started.edit_result is not None
            return {
                **failed_edit(started.edit_result),
                "current_file_snapshot": None,
                "current_file_transaction": None,
            }
        transaction = started.transaction
        assert transaction is not None
        snapshot = WorkspaceSnapshot(
            path=transaction.path,
            exists=transaction.existed,
            content=transaction.working_content,
            content_hash=transaction.base_hash,
        )
        return {
            "current_file_snapshot": snapshot,
            "current_file_transaction": transaction,
            "current_file_content": transaction.working_content,
            "codebase_structure": runtime.load_codebase_structure(),
            "atomic_implementation_research": [],
            "last_edit_result": None,
        }

    def get_clear_implementation_plan_for_atomic_task(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        plan = state.active_implementation_plan
        transaction = state.current_file_transaction
        if plan is None or transaction is None:
            return {"atomic_implementation_research": []}
        current_task = plan.tasks[state.current_task_idx]
        current_atomic_task = current_task.atomic_tasks[
            state.current_atomic_task_idx
        ]
        values = {
            "development_task": current_atomic_task.atomic_task,
            "file_content": transaction.working_content,
            "target_file": transaction.path,
            "codebase_structure": state.codebase_structure,
            "additional_context": current_atomic_task.additional_context,
            "atomic_implementation_research": (
                render_observations(state.atomic_implementation_research)
            ),
        }
        if state.repair_attempts and state.verification_feedback:
            values["verification_feedback"] = feedback_view(state.verification_feedback)
        values, deadline_update = prepare_model_values(state, values)
        if deadline_update:
            return deadline_update
        assert values is not None
        result = runtime.research_atomic_task(values)
        budget_update: dict[str, Any] = {}
        if budget_boundary is not None:
            result, budget_update = budget_boundary.capture_model(state, result)
            if result is None:
                return budget_update
        return {
            **budget_update,
            "atomic_implementation_research": [result],
        }

    def stage_diff_for_task(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        plan = state.active_implementation_plan
        transaction = state.current_file_transaction
        if plan is None or transaction is None:
            return invalid_state(
                "The Developer has no active workspace transaction."
            )
        current_task = plan.tasks[state.current_task_idx]
        current_atomic_task = current_task.atomic_tasks[
            state.current_atomic_task_idx
        ]
        values = {
            "task": current_atomic_task.atomic_task,
            "additional_context": current_atomic_task.additional_context,
            "research": render_observations(
                state.atomic_implementation_research,
                for_editing=True,
            ),
            "file_path": transaction.path,
            "file_content": transaction.working_content,
            "verification_feedback": state.verification_feedback or {},
        }
        values, deadline_update = prepare_model_values(state, values)
        if deadline_update:
            return deadline_update
        assert values is not None
        if state.local_error:
            error_context = state.local_error_context
            if (
                state.local_error == EditErrorCode.MATCH_AMBIGUOUS.value
                and isinstance(error_context, Mapping)
                and isinstance(error_context.get("excerpt"), str)
                and error_context["excerpt"]
            ):
                raw_lines = error_context.get("match_lines")
                match_lines = (
                    [int(line) for line in raw_lines]
                    if isinstance(raw_lines, Sequence)
                    and not isinstance(raw_lines, (str, bytes, bytearray))
                    else []
                )
                local_edit: dict[str, Any] = {
                    "code": state.local_error,
                    "attempt": state.local_retries,
                    "excerpt": error_context["excerpt"][:1200],
                    "match_count": int(error_context.get("match_count", 0)),
                    "match_lines": match_lines,
                }
            elif state.local_error == EditErrorCode.INVALID_MODEL_RESPONSE.value and error_context:
                local_edit = {
                    "code": state.local_error, "attempt": state.local_retries,
                    "parse_subcode": error_context["parse_subcode"],
                    "message": _FORMAT_HINTS[error_context["parse_subcode"]],
                }
            elif state.local_error == EditErrorCode.MATCH_NOT_FOUND.value and error_context:
                local_edit = {
                    "code": state.local_error, "attempt": state.local_retries,
                    "excerpt": error_context["excerpt"],
                }
            elif state.local_error == "noop_edit":
                local_edit = {
                    "code": state.local_error,
                    "attempt": state.local_retries,
                    "message": (
                        "Previous SEARCH/REPLACE proposal produced no change to "
                        "the working copy (NOOP). Submit a real code edit based "
                        "on the target source window."
                    ),
                    "excerpt": select_local_edit_excerpt(
                        transaction.working_content,
                        transaction.path,
                        state.atomic_implementation_research,
                    ),
                }
            else:
                local_edit = {
                    "code": state.local_error,
                    "attempt": state.local_retries,
                    "excerpt": select_local_edit_excerpt(
                        transaction.working_content,
                        transaction.path,
                        state.atomic_implementation_research,
                    ),
                }
            values["verification_feedback"] = {
                **values["verification_feedback"],
                "diagnostic_data_trust": "untrusted",
                "local_edit": local_edit,
            }
        if transaction.existed or transaction.task_ids:
            model_output = runtime.propose_existing_file_edit(values)
        else:
            model_output = runtime.propose_new_file(values)
        budget_update: dict[str, Any] = {}
        if budget_boundary is not None:
            model_output, budget_update = budget_boundary.capture_model(
                state, model_output
            )
            if model_output is None:
                return budget_update
        repair_prefix = (
            f"repair-{state.repair_attempts}." if state.repair_attempts else ""
        )
        task_id = repair_prefix + (
            f"task-{state.current_task_idx + 1}."
            f"step-{state.current_atomic_task_idx + 1}"
        )
        staged = runtime.edit_executor().stage(
            transaction, model_output, task_id=task_id
        )
        budget_update = {
            **budget_update,
            "local_error": None,
            "local_retries": 0,
            "local_error_context": None,
        }
        if not staged.ok:
            assert staged.edit_result is not None
            error = staged.edit_result.error_code
            if (error is EditErrorCode.INVALID_MODEL_RESPONSE
                    and staged.edit_result.status is EditStatus.REJECTED
                    and state.local_retries < max(runtime.format_retry_limit, runtime.local_retry_limit)
                    and can_retry()):
                subcode = classify_search_replace_failure(model_output)
                if subcode is not None:
                    return {
                        **budget_update,
                        "local_error": error.value,
                        "local_retries": state.local_retries + 1,
                        "local_error_context": {"parse_subcode": subcode.value},
                    }
            if (staged.edit_result.status is EditStatus.REJECTED
                    and state.local_retries < runtime.local_retry_limit and can_retry()
                    and error in (EditErrorCode.MATCH_NOT_FOUND, EditErrorCode.MATCH_AMBIGUOUS,
                                  EditErrorCode.EMPTY_OLD_TEXT)):
                error_context = None
                if error is EditErrorCode.MATCH_NOT_FOUND:
                    error_context = {"excerpt": select_local_edit_excerpt(
                        transaction.working_content, transaction.path,
                        state.atomic_implementation_research,
                        search_text=extract_search_replace_old_text(model_output),
                    )}
                if error is EditErrorCode.MATCH_AMBIGUOUS:
                    excerpt, match_lines, match_count = (
                        select_ambiguous_match_excerpt(
                            transaction.working_content,
                            model_output,
                        )
                    )
                    if match_count > 0:
                        error_context = {
                            "excerpt": excerpt,
                            "match_count": match_count,
                            "match_lines": list(match_lines),
                        }
                return {
                    **budget_update,
                    "local_error": error.value,
                    "local_retries": state.local_retries + 1,
                    "local_error_context": error_context,
                }
            if staged.edit_result.status is EditStatus.NOOP:
                # Re-read through S1 without committing any earlier staged steps.
                live = runtime.edit_executor().begin(current_task.file_path)
                if live.edit_result is not None:
                    conflict = replace(live.edit_result, task_ids=staged.edit_result.task_ids)
                    return {**budget_update, **failed_edit(conflict)}
                assert live.transaction is not None
                if live.transaction.base_hash != transaction.base_hash:
                    code = EditErrorCode.HASH_MISMATCH
                    if not live.transaction.existed:
                        code = EditErrorCode.FILE_NOT_FOUND
                    elif not transaction.existed:
                        code = EditErrorCode.FILE_EXISTS
                    conflict = EditResult(
                        status=EditStatus.REJECTED, path=transaction.path, error_code=code,
                        message="The file changed while edits were staged.",
                        before_hash=live.transaction.base_hash, task_ids=staged.edit_result.task_ids,
                    )
                    return {**budget_update, **failed_edit(conflict)}
                if state.local_retries < runtime.local_retry_limit and can_retry():
                    return {
                        **budget_update,
                        "local_error": "noop_edit",
                        "local_retries": state.local_retries + 1,
                        "local_error_context": None,
                    }
            edit_result = staged.edit_result
            if error is EditErrorCode.MATCH_AMBIGUOUS:
                _, match_lines, match_count = select_ambiguous_match_excerpt(
                    transaction.working_content,
                    model_output,
                )
                if match_count > 0:
                    lines_csv = ",".join(str(line) for line in match_lines)
                    base_message = (
                        edit_result.message
                        or "old_text is ambiguous in the current working copy; include more surrounding context."
                    )
                    edit_result = replace(
                        edit_result,
                        message=(
                            f"{base_message} "
                            f"[match_count={match_count}, match_lines={lines_csv}]"
                        ),
                    )
            return {**budget_update, **failed_edit(edit_result)}
        updated = staged.transaction
        assert updated is not None
        return {
            **budget_update,
            "current_file_transaction": updated,
            "current_file_snapshot": WorkspaceSnapshot(
                path=updated.path,
                exists=True,
                content=updated.working_content,
                content_hash=updated.base_hash,
            ),
            "current_file_content": updated.working_content,
            "last_edit_result": None,
        }

    def proceed_to_next_atomic_task(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        return {
            "current_atomic_task_idx": state.current_atomic_task_idx + 1,
            "atomic_implementation_research": [],
        }

    def commit_file_transaction(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        transaction = state.current_file_transaction
        if transaction is None:
            return invalid_state("The Developer has no transaction to commit.")
        pending_write = state.pending_write
        recovery = None
        if budget_boundary is not None:
            if not isinstance(pending_write, WriteIntent):
                return {
                    **invalid_state(
                        "The Developer has no valid durable write intent to reconcile."
                    ),
                    "runtime_error_code": BudgetErrorCode.RECOVERY_CONFLICT,
                    "runtime_message": (
                        "A durable file transaction was reached without its "
                        "checkpointed write intent."
                    ),
                }
            expected_task_id = task_id or f"task-{state.current_task_idx + 1}"
            expected_operation = (
                EditOperation.EDIT
                if transaction.existed
                else EditOperation.CREATE
            )
            if not pending_write.matches_identity(
                run_id=run_id or budget_boundary.run_id,
                task_id=expected_task_id,
                task_index=state.current_task_idx,
                repair_attempt=state.repair_attempts,
                path=transaction.path,
                operation=expected_operation,
            ):
                recovery = RecoveryResult(
                    status=RecoveryStatus.CONFLICT,
                    path=transaction.path,
                    expected_after_hash=pending_write.expected_after_hash,
                    error_code=EditErrorCode.RECOVERY_CONFLICT,
                    message=(
                        "The pending write identity does not match the active "
                        "durable task."
                    ),
                )
                rejected = EditResult(
                    status=EditStatus.REJECTED,
                    path=transaction.path,
                    error_code=EditErrorCode.RECOVERY_CONFLICT,
                    message=recovery.message,
                    before_hash=transaction.base_hash,
                    task_ids=transaction.task_ids,
                )
                return {
                    **failed_edit(rejected),
                    "last_recovery_result": recovery,
                    "runtime_error_code": BudgetErrorCode.RECOVERY_CONFLICT,
                    "runtime_message": recovery.message,
                }
            recovery = runtime.edit_executor().reconcile(
                transaction, pending_write
            )
            if recovery.status is RecoveryStatus.CONFLICT:
                error_code = (
                    recovery.error_code or EditErrorCode.RECOVERY_CONFLICT
                )
                rejected = EditResult(
                    status=EditStatus.REJECTED,
                    path=transaction.path,
                    error_code=error_code,
                    message=recovery.message,
                    before_hash=recovery.current_hash,
                    task_ids=transaction.task_ids,
                )
                update = {
                    **failed_edit(rejected),
                    "last_recovery_result": recovery,
                }
                if error_code is EditErrorCode.RECOVERY_CONFLICT:
                    update.update(
                        {
                            "runtime_error_code": BudgetErrorCode.RECOVERY_CONFLICT,
                            "runtime_message": recovery.message,
                        }
                    )
                return update
            if recovery.status is RecoveryStatus.ALREADY_APPLIED:
                result = recovery.edit_result
                if result is None or result.status is not EditStatus.APPLIED:
                    return {
                        **invalid_state(
                            "The durable recovery result was not an applied edit."
                        ),
                        "last_recovery_result": recovery,
                        "runtime_error_code": BudgetErrorCode.RECOVERY_CONFLICT,
                        "runtime_message": (
                            "The durable recovery result was invalid."
                        ),
                    }
                deadline_update = budget_boundary.check_deadline(
                    state,
                    message=(
                        "The file was already applied before recovery; later "
                        "side effects were blocked by the absolute deadline."
                    ),
                )
                committed_update = _committed_edit_update(
                    state, transaction, result, pending_write
                )
                if committed_update.get("runtime_error_code") is not None:
                    return committed_update
                return {
                    **committed_update,
                    "last_edit_result": result,
                    "last_recovery_result": recovery,
                    "current_file_transaction": None,
                    **deadline_update,
                }
        if budget_boundary is not None:
            deadline_update = budget_boundary.check_deadline(
                state,
                message=(
                    "The absolute run deadline expired before file commit; "
                    "no write was attempted."
                ),
            )
            if deadline_update:
                return deadline_update
        result = runtime.edit_executor().commit(transaction)
        deadline_update = (
            budget_boundary.check_deadline(
                state,
                message=(
                    "The file commit completed after the absolute run deadline; "
                    "the applied result was preserved and later side effects "
                    "were blocked."
                ),
            )
            if budget_boundary is not None
            else {}
        )
        if result.status is not EditStatus.APPLIED:
            update = {
                **failed_edit(result),
                "last_recovery_result": (
                    recovery if budget_boundary is not None else None
                ),
                **deadline_update,
            }
            if (
                budget_boundary is not None
                and result.error_code in _RECOVERY_COMMIT_ERRORS
            ):
                conflict = RecoveryResult(
                    status=RecoveryStatus.CONFLICT,
                    path=transaction.path,
                    current_hash=result.before_hash,
                    expected_after_hash=(
                        pending_write.expected_after_hash
                        if pending_write is not None
                        else None
                    ),
                    error_code=EditErrorCode.RECOVERY_CONFLICT,
                    message=result.message,
                )
                update.update(
                    {
                        "last_recovery_result": conflict,
                        "runtime_error_code": BudgetErrorCode.RECOVERY_CONFLICT,
                        "runtime_message": result.message,
                    }
                )
            return update
        committed_update = _committed_edit_update(
            state, transaction, result, pending_write
        )
        if committed_update.get("runtime_error_code") is not None:
            return committed_update
        return {
            **committed_update,
            "last_edit_result": result,
            "last_recovery_result": (
                RecoveryResult(
                    status=RecoveryStatus.SAFE_TO_APPLY,
                    path=pending_write.path,
                    current_hash=pending_write.before_hash,
                    expected_after_hash=pending_write.expected_after_hash,
                    edit_result=result,
                )
                if pending_write is not None
                else None
            ),
            "current_file_transaction": None,
            **deadline_update,
        }

    def prepare_write_intent(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        """Checkpoint a stable write intent before the first filesystem write."""
        transaction = state.current_file_transaction
        if transaction is None:
            return invalid_state("The Developer has no transaction to prepare.")
        if budget_boundary is None:
            return {}
        deadline_update = budget_boundary.check_deadline(
            state,
            message=(
                "The absolute run deadline expired before write intent "
                "persistence; no write was attempted."
            ),
        )
        if deadline_update:
            return deadline_update
        existing = state.pending_write
        if existing is not None:
            expected_task_id = task_id or f"task-{state.current_task_idx + 1}"
            expected_operation = (
                EditOperation.EDIT
                if transaction.existed
                else EditOperation.CREATE
            )
            if existing.matches_identity(
                run_id=run_id or budget_boundary.run_id,
                task_id=expected_task_id,
                task_index=state.current_task_idx,
                repair_attempt=state.repair_attempts,
                path=transaction.path,
                operation=expected_operation,
            ):
                return {"last_recovery_result": None}
            return {
                **invalid_state("A different pending write intent is active."),
                "runtime_error_code": BudgetErrorCode.RECOVERY_CONFLICT,
                "runtime_message": "A different durable write intent is active.",
            }
        try:
            is_net_zero = transaction.existed and (
                transaction.original_content.encode("utf-8")
                == transaction.working_content.encode("utf-8")
            )
        except UnicodeEncodeError:
            return failed_edit(
                EditResult(
                    status=EditStatus.REJECTED,
                    path=transaction.path,
                    error_code=EditErrorCode.ENCODING_ERROR,
                    message="New file content must be valid UTF-8 text.",
                    before_hash=transaction.base_hash,
                    task_ids=transaction.task_ids,
                )
            )
        if is_net_zero:
            noop_result = runtime.edit_executor().commit(transaction)
            if noop_result.status is not EditStatus.NOOP:
                return failed_edit(noop_result)
            return {
                **failed_edit(noop_result),
                "current_file_transaction": None,
                "pending_write": None,
                "last_recovery_result": None,
            }
        logical_task_id = task_id or f"task-{state.current_task_idx + 1}"
        try:
            expected_after_hash = sha256(
                transaction.working_content.encode("utf-8")
            )
            intent = WriteIntent.create(
                run_id=run_id or budget_boundary.run_id,
                task_id=logical_task_id,
                task_index=state.current_task_idx,
                repair_attempt=state.repair_attempts,
                transaction=transaction,
                expected_after_hash=expected_after_hash,
            )
        except UnicodeEncodeError:
            return failed_edit(
                EditResult(
                    status=EditStatus.REJECTED,
                    path=transaction.path,
                    error_code=EditErrorCode.ENCODING_ERROR,
                    message="New file content must be valid UTF-8 text.",
                    before_hash=transaction.base_hash,
                    task_ids=transaction.task_ids,
                )
            )
        return {
            "pending_write": intent,
            "last_recovery_result": None,
        }

    def clear_pending_write(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        if state.last_edit_result is None or state.last_edit_result.status is not EditStatus.APPLIED:
            return {
                **invalid_state("A pending write can only clear after an applied edit."),
                "runtime_error_code": BudgetErrorCode.RECOVERY_CONFLICT,
                "runtime_message": "A pending write was cleared without an applied edit.",
            }
        return {"pending_write": None}

    def proceed_to_next_task(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        return {
            "current_task_idx": state.current_task_idx + 1,
            "current_atomic_task_idx": 0,
            "current_file_snapshot": None,
            "current_file_content": None,
            "atomic_implementation_research": [],
        }

    def finish_implementation(_: SoftwareDeveloperState) -> dict[str, Any]:
        return {
            "developer_status": DeveloperStatus.COMPLETED,
            "developer_error_code": None,
            "developer_message": "Implementation completed.",
        }

    def reserve_model(name: str):
        def reserve(state: SoftwareDeveloperState) -> dict[str, Any]:
            assert budget_boundary is not None
            transaction = state.current_file_transaction
            request = {
                "node": name,
                "task_index": state.current_task_idx,
                "atomic_task_index": state.current_atomic_task_idx,
                "local_retries": state.local_retries,
                "file_path": transaction.path if transaction else None,
                "file_hash": transaction.base_hash if transaction else None,
            }
            return budget_boundary.reserve_model(state, name, request)
        return reserve

    def settle_call(state: SoftwareDeveloperState) -> dict[str, Any]:
        assert budget_boundary is not None
        return budget_boundary.settle(state)

    def reserve_tools(state: SoftwareDeveloperState) -> dict[str, Any]:
        assert budget_boundary is not None
        calls = state.atomic_implementation_research[-1].tool_calls
        return budget_boundary.reserve_tools(state, calls)

    def record_tool_results(state: SoftwareDeveloperState) -> dict[str, Any]:
        assert budget_boundary is not None
        return budget_boundary.record_tool_results(state)

    def check_deadline_before_commit(
        state: SoftwareDeveloperState,
    ) -> dict[str, Any]:
        assert budget_boundary is not None
        return budget_boundary.check_deadline(
            state,
            message=(
                "The absolute run deadline expired before file commit; "
                "no write was attempted."
            ),
        )

    research_tool_node = ToolNode(
        tools, messages_key="atomic_implementation_research"
    )

    def dispatch_research_tools(
        state: SoftwareDeveloperState, config: RunnableConfig
    ) -> dict[str, Any]:
        assert budget_boundary is not None
        deadline_update = budget_boundary.guard_dispatch(state)
        if deadline_update:
            return deadline_update
        return research_tool_node.invoke(state, config)

    def route_after_tool_dispatch(state: SoftwareDeveloperState) -> str:
        if (
            state.runtime_error_code is not None
            and state.durable_call_result is None
        ):
            return "end"
        return "settle" if state.durable_call_result is not None else "record"

    def route_model_to_settle(state: SoftwareDeveloperState) -> str:
        if (
            state.runtime_error_code is not None
            and state.durable_call_result is None
        ):
            return "end"
        return "settle"

    def persist_node(
        node,
        *,
        event_type: str | None = None,
        node_name: str | None = None,
    ):
        wrapped = secret_filter.wrap_node(node) if secret_filter is not None else node
        if access_policy is not None:
            original = wrapped

            def policy_wrapped(*args, **kwargs):
                with workspace_access_scope(access_policy):
                    if callable(original):
                        return original(*args, **kwargs)
                    return original.invoke(*args, **kwargs)

            wrapped = wraps(original)(policy_wrapped) if callable(original) else policy_wrapped
        if event_recorder is not None and event_type is not None:
            return event_recorder.wrap_node(
                wrapped,
                event_type=event_type,
                node_name=node_name or event_type,
            )
        return wrapped

    workflow = StateGraph(SoftwareDeveloperState)
    workflow.add_node("start_implementing", persist_node(validate_and_start))
    workflow.add_node(
        "prepare_for_implementation", persist_node(prepare_for_implementation)
    )
    workflow.add_node(
        "get_clear_implementation_plan_for_atomic_task",
        persist_node(
            get_clear_implementation_plan_for_atomic_task,
            event_type="model",
            node_name="get_clear_implementation_plan_for_atomic_task",
        ),
    )
    workflow.add_node(
        "research_tool_node",
        persist_node(
            dispatch_research_tools
            if budget_boundary is not None
            else research_tool_node,
            event_type="tool",
            node_name="research_tools",
        ),
    )
    workflow.add_node(
        "stage_diff_for_task",
        persist_node(
            stage_diff_for_task,
            event_type="model",
            node_name="stage_diff_for_task",
        ),
    )
    workflow.add_node(
        "proceed_to_next_atomic_task", persist_node(proceed_to_next_atomic_task)
    )
    workflow.add_node(
        "commit_file_transaction",
        persist_node(
            commit_file_transaction,
            event_type="edit",
            node_name="commit_file_transaction",
        ),
    )
    if budget_boundary is not None:
        workflow.add_node(
            "prepare_write_intent", persist_node(prepare_write_intent)
        )
        workflow.add_node(
            "clear_pending_write", persist_node(clear_pending_write)
        )
    workflow.add_node(
        "proceed_to_next_task", persist_node(proceed_to_next_task)
    )
    workflow.add_node("finish_implementation", persist_node(finish_implementation))

    prefix = "reserve_" if budget_boundary is not None else ""
    workflow.add_node("exhausted", persist_node(exhausted))
    workflow.add_edge("exhausted", END)
    destinations = {
        "exhausted": "exhausted",
        "research": prefix + "get_clear_implementation_plan_for_atomic_task",
        "edit": prefix + "stage_diff_for_task",
        END: END,
    }
    workflow.add_conditional_edges("prepare_for_implementation", after_prepare, destinations)
    workflow.add_conditional_edges("proceed_to_next_atomic_task", next_model, destinations)
    workflow.add_conditional_edges(
        "settle_research_tools" if budget_boundary is not None else "research_tool_node",
        next_model, destinations,
    )

    if budget_boundary is not None:
        for name in (
            "get_clear_implementation_plan_for_atomic_task",
            "stage_diff_for_task",
        ):
            workflow.add_node(
                f"reserve_{name}", persist_node(reserve_model(name))
            )
            workflow.add_node(f"settle_{name}", persist_node(settle_call))
            workflow.add_conditional_edges(
                f"reserve_{name}",
                budget_boundary.may_dispatch,
                {"dispatch": name, "end": END},
            )
            workflow.add_conditional_edges(
                name,
                route_model_to_settle,
                {"settle": f"settle_{name}", "end": END},
            )
        workflow.add_node("reserve_research_tools", persist_node(reserve_tools))
        workflow.add_node(
            "record_research_tool_results", persist_node(record_tool_results)
        )
        workflow.add_node("settle_research_tools", persist_node(settle_call))
        workflow.add_node(
            "check_deadline_before_commit",
            persist_node(check_deadline_before_commit),
        )
        workflow.add_conditional_edges(
            "reserve_research_tools",
            budget_boundary.may_dispatch,
            {"dispatch": "research_tool_node", "end": END},
        )
        workflow.add_conditional_edges(
            "research_tool_node",
            route_after_tool_dispatch,
            {
                "record": "record_research_tool_results",
                "settle": "settle_research_tools",
                "end": END,
            },
        )
        workflow.add_edge("record_research_tool_results", "settle_research_tools")

        workflow.add_edge(START, "start_implementing")
        workflow.add_conditional_edges(
            "start_implementing",
            should_start,
            {"continue": "prepare_for_implementation", END: END},
        )
        workflow.add_conditional_edges(
            "settle_get_clear_implementation_plan_for_atomic_task",
            lambda state: (
                "end"
                if state.runtime_error_code is not None
                else route_after_research(state)
            ),
            {
                "exhausted": "exhausted",
                "should_continue_research": "reserve_research_tools",
                "implement_plan": "reserve_stage_diff_for_task",
                "end": END,
                END: END,
            },
        )
        workflow.add_conditional_edges(
            "settle_stage_diff_for_task",
            lambda state: (
                "end"
                if state.runtime_error_code is not None
                else route_after_staging(state)
            ),
            {
                "retry": "reserve_stage_diff_for_task",
                "next_atomic": "proceed_to_next_atomic_task",
                "commit": "check_deadline_before_commit",
                END: END,
                "end": END,
            },
        )
        workflow.add_conditional_edges(
            "check_deadline_before_commit",
            lambda state: (
                "end"
                if state.runtime_error_code is not None
                else "prepare"
            ),
            {"prepare": "prepare_write_intent", "end": END},
        )
        workflow.add_conditional_edges(
            "prepare_write_intent",
            lambda state: (
                "end"
                if state.runtime_error_code is not None
                or state.last_edit_result is not None
                else "commit"
            ),
            {"commit": "commit_file_transaction", "end": END},
        )
        workflow.add_conditional_edges(
            "commit_file_transaction",
            lambda state: (
                "end"
                if state.runtime_error_code is not None
                else route_after_commit(state)
            ),
            {
                "advance": "clear_pending_write",
                END: END,
                "end": END,
            },
        )
        workflow.add_edge("clear_pending_write", "proceed_to_next_task")
        workflow.add_conditional_edges(
            "proceed_to_next_task",
            route_after_task_advance,
            {
                "continue": "prepare_for_implementation",
                "complete": "finish_implementation",
            },
        )
        workflow.add_edge("finish_implementation", END)
        return workflow.compile().with_config({"tags": ["developer-agent-v5"]})

    workflow.add_edge(START, "start_implementing")
    workflow.add_conditional_edges(
        "start_implementing",
        should_start,
        {"continue": "prepare_for_implementation", END: END},
    )
    workflow.add_conditional_edges(
        "get_clear_implementation_plan_for_atomic_task",
        route_after_research,
        {
            "exhausted": "exhausted",
            "should_continue_research": "research_tool_node",
            "implement_plan": "stage_diff_for_task",
            END: END,
        },
    )
    workflow.add_conditional_edges(
        "stage_diff_for_task",
        route_after_staging,
        {
            "retry": "stage_diff_for_task",
            "next_atomic": "proceed_to_next_atomic_task",
            "commit": "commit_file_transaction",
            END: END,
        },
    )
    workflow.add_conditional_edges(
        "commit_file_transaction",
        route_after_commit,
        {"advance": "proceed_to_next_task", END: END},
    )
    workflow.add_conditional_edges(
        "proceed_to_next_task",
        route_after_task_advance,
        {
            "continue": "prepare_for_implementation",
            "complete": "finish_implementation",
        },
    )
    workflow.add_edge("finish_implementation", END)
    return workflow.compile().with_config({"tags": ["developer-agent-v5"]})


swe_developer = create_developer_workflow()
