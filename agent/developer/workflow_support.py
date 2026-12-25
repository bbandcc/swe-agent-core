"""Deterministic validation, routing, and message adaptation for Developer."""

from collections.abc import Callable, Mapping, Sequence
import json
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage
from langgraph.constants import END

from agent.common.entities import PlanStatus
from agent.common.tool_message_renderer import render_tool_messages
from agent.developer.editing import canonical_plan_path
from agent.developer.state import (
    DeveloperErrorCode,
    DeveloperStatus,
    SoftwareDeveloperState,
)
from agent.editing import EditResult, EditStatus
from agent.editing import EditErrorCode
from agent.runtime.budget import BudgetErrorCode
from agent.runtime.secrets import SENSITIVE_DATA_MESSAGE

_PSEUDO_TOOL_CALL_MARKER = "[UNTRUSTED TOOL CALL]"
_LOCAL_EDIT_EXCERPT_MAX_CHARS = 1200
_TOOL_CALL_METADATA_KEYS = frozenset({"tool_calls", "function_call"})


def start_implementing(state: SoftwareDeveloperState) -> dict[str, Any]:
    plan = state.active_implementation_plan
    error: str | None = None
    status = DeveloperStatus.RUNNING
    if plan is None:
        error = "The Developer requires an implementation plan."
    elif plan.status is PlanStatus.NO_CHANGES:
        if plan.tasks or not plan.no_change_reason.strip():
            error = (
                "A no-change plan must contain no tasks and provide a reason."
            )
        else:
            status = DeveloperStatus.NO_CHANGES
    elif not plan.tasks:
        error = (
            "An empty task list is invalid unless status is explicitly no_changes."
        )
    elif any(not task.atomic_tasks for task in plan.tasks):
        error = "Every implementation task must contain at least one atomic task."
    return {
        "current_task_idx": 0,
        "current_atomic_task_idx": 0,
        "current_file_transaction": None,
        "pending_write": None,
        "last_recovery_result": None,
        "last_edit_result": None,
        "developer_status": (
            DeveloperStatus.FAILED if error is not None else status
        ),
        "developer_error_code": (
            DeveloperErrorCode.INVALID_PLAN if error is not None else None
        ),
        "developer_message": (
            error or (plan.no_change_reason if plan is not None else "")
        ),
    }


def duplicate_file_task_error(
    state: SoftwareDeveloperState,
    canonicalize_path: Callable[[str], str | None],
) -> str | None:
    """Describe the first duplicate file task without accessing the workspace."""
    plan = state.active_implementation_plan
    if plan is None:
        return None
    seen: dict[str, str] = {}
    for task in plan.tasks:
        canonical = canonicalize_path(task.file_path)
        if canonical is None:
            continue
        previous = seen.get(canonical)
        if previous is not None:
            return (
                "Implementation tasks must target unique workspace files; "
                f"{task.file_path!r} duplicates {previous!r}."
            )
        seen[canonical] = task.file_path
    return None


def should_start(state: SoftwareDeveloperState):
    if (
        state.runtime_error_code is None
        and state.developer_status is DeveloperStatus.RUNNING
    ):
        return "continue"
    return END


def count_research_turns(messages: Sequence[AnyMessage]) -> int:
    """Count Developer research model turns recorded for the active atomic task."""
    return sum(1 for message in messages if getattr(message, "type", None) == "ai")


def is_pseudo_tool_call_message(message: AnyMessage) -> bool:
    """Detect plain-text pseudo-tool-call AI messages lacking real tool_calls."""
    if getattr(message, "type", None) != "ai":
        return False
    if getattr(message, "tool_calls", None):
        return False
    return _PSEUDO_TOOL_CALL_MARKER in _message_text(message).upper()


def _contains_tool_call_metadata(value: Any, *, _depth: int = 0) -> bool:
    if _depth > 4:
        return False
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key in _TOOL_CALL_METADATA_KEYS:
                return True
            if key == "finish_reason" and item in (
                "tool_calls",
                "function_call",
            ):
                return True
            if _contains_tool_call_metadata(item, _depth=_depth + 1):
                return True
        return False
    if isinstance(value, Sequence) and not isinstance(
        value, (str, bytes, bytearray)
    ):
        return any(
            _contains_tool_call_metadata(item, _depth=_depth + 1)
            for item in value
        )
    return False


def has_unexecuted_tool_call_metadata(message: AnyMessage) -> bool:
    """Detect malformed or raw provider tool-call metadata on an AIMessage."""
    if getattr(message, "type", None) != "ai":
        return False
    if getattr(message, "invalid_tool_calls", None):
        return True
    for attr in ("additional_kwargs", "response_metadata"):
        metadata = getattr(message, attr, None)
        if isinstance(metadata, Mapping) and _contains_tool_call_metadata(
            metadata
        ):
            return True
    return False


def _clean_ai_text_message(message: AnyMessage) -> AIMessage | None:
    text = _message_text(message).strip()
    if not text or _PSEUDO_TOOL_CALL_MARKER in text.upper():
        return None
    return AIMessage(content=text)


def _tool_call_id(raw_call: Any) -> str | None:
    if not isinstance(raw_call, Mapping):
        return None
    raw_id = raw_call.get("id")
    if raw_id is None:
        return None
    text = str(raw_id)
    return text or None


def sanitize_research_messages(
    messages: Sequence[AnyMessage],
    *,
    drop_trailing_unexecuted_tool_calls: bool = False,
    drop_unexecuted_tool_calls: bool = False,
) -> list[AnyMessage]:
    """Filter pseudo-tool text, malformed tool-call metadata, and unexecuted tool calls."""
    drop_unexecuted = (
        drop_trailing_unexecuted_tool_calls or drop_unexecuted_tool_calls
    )
    tool_ids_after: list[frozenset[str]] = []
    seen_ids: set[str] = set()
    for message in reversed(messages):
        tool_ids_after.append(frozenset(seen_ids))
        if getattr(message, "type", None) == "tool":
            raw_id = getattr(message, "tool_call_id", None)
            if raw_id is not None and str(raw_id):
                seen_ids.add(str(raw_id))
    tool_ids_after.reverse()

    cleaned: list[AnyMessage] = []
    for index, message in enumerate(messages):
        if getattr(message, "type", None) != "ai":
            cleaned.append(message)
            continue

        raw_tool_calls = getattr(message, "tool_calls", None) or ()
        if raw_tool_calls:
            if drop_unexecuted:
                following_ids = tool_ids_after[index]
                paired_calls = [
                    call
                    for call in raw_tool_calls
                    if (call_id := _tool_call_id(call)) is not None
                    and call_id in following_ids
                ]
                if not paired_calls:
                    clean_text = _clean_ai_text_message(message)
                    if clean_text is not None:
                        cleaned.append(clean_text)
                    continue
                if len(paired_calls) < len(
                    raw_tool_calls
                ) or has_unexecuted_tool_call_metadata(message):
                    cleaned.append(
                        AIMessage(
                            content=_message_text(message),
                            tool_calls=paired_calls,
                        )
                    )
                    continue
            cleaned.append(message)
            continue

        if is_pseudo_tool_call_message(message):
            continue
        if has_unexecuted_tool_call_metadata(message):
            clean_text = _clean_ai_text_message(message)
            if clean_text is not None:
                cleaned.append(clean_text)
            continue
        cleaned.append(message)

    return cleaned


def strip_ai_tool_call_metadata(
    messages: Sequence[AnyMessage],
) -> list[AnyMessage]:
    """Ensure rendered edit research contains no AIMessage tool-call metadata."""
    cleaned: list[AnyMessage] = []
    for message in messages:
        if getattr(message, "type", None) != "ai":
            cleaned.append(message)
            continue
        if getattr(message, "tool_calls", None) or has_unexecuted_tool_call_metadata(
            message
        ):
            text = _message_text(message).strip()
            if text:
                cleaned.append(AIMessage(content=text))
            continue
        cleaned.append(message)
    return cleaned


def select_local_edit_excerpt(
    working_content: str,
    target_path: str,
    research_messages: Sequence[AnyMessage],
    *,
    max_chars: int = _LOCAL_EDIT_EXCERPT_MAX_CHARS,
) -> str:
    """Return a bounded excerpt centered on the latest target-file read/search clue."""
    if not working_content or max_chars <= 0:
        return ""
    if len(working_content) <= max_chars:
        return working_content
    target_key = canonical_plan_path(target_path)
    if target_key is None:
        return working_content[:max_chars]
    center = _latest_target_center_char(
        working_content, target_key, research_messages
    )
    if center is None:
        return working_content[:max_chars]
    half = max_chars // 2
    start = max(0, min(center - half, len(working_content) - max_chars))
    return working_content[start : start + max_chars]


def _message_text(message: AnyMessage) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, Sequence) and not isinstance(content, (bytes, bytearray)):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, Mapping) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    return ""


def _parse_tool_payload(message: AnyMessage) -> Mapping[str, Any] | None:
    if getattr(message, "type", None) != "tool":
        return None
    if getattr(message, "status", None) == "error":
        return None
    content = getattr(message, "content", None)
    if isinstance(content, Mapping):
        return content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except (TypeError, ValueError):
            return None
        if isinstance(parsed, Mapping):
            return parsed
    return None


def _line_center_char(working_content: str, line_number: int) -> int:
    lines = working_content.splitlines(keepends=True)
    if not lines:
        return 0
    index = min(max(line_number - 1, 0), len(lines) - 1)
    start = sum(len(line) for line in lines[:index])
    return start + len(lines[index]) // 2


def _byte_range_center_char(
    working_content: str,
    start_byte: object,
    end_byte: object,
    snippet: object = None,
) -> int | None:
    if type(start_byte) is not int or start_byte < 0:
        return None
    raw_bytes = working_content.encode("utf-8")
    if start_byte > len(raw_bytes):
        return None
    if type(end_byte) is int and end_byte >= start_byte:
        clamped_end = min(end_byte, len(raw_bytes))
    else:
        snippet_bytes = (
            len(snippet.encode("utf-8")) if isinstance(snippet, str) else 0
        )
        clamped_end = min(start_byte + snippet_bytes, len(raw_bytes))
    char_start = len(raw_bytes[:start_byte].decode("utf-8", errors="ignore"))
    char_end = len(raw_bytes[:clamped_end].decode("utf-8", errors="ignore"))
    return (char_start + char_end) // 2


def _latest_target_center_char(
    working_content: str,
    target_key: str,
    research_messages: Sequence[AnyMessage],
) -> int | None:
    for message in reversed(research_messages):
        payload = _parse_tool_payload(message)
        if payload is None or payload.get("ok") is not True:
            continue
        tool_name = getattr(message, "name", None)
        range_info = payload.get("range")
        is_raw_read = tool_name == "get_raw_file_content" or (
            isinstance(range_info, Mapping) and "start_byte" in range_info
        )
        if is_raw_read:
            payload_path = payload.get("path")
            if (
                isinstance(payload_path, str)
                and canonical_plan_path(payload_path) == target_key
            ):
                if isinstance(range_info, Mapping):
                    center = _byte_range_center_char(
                        working_content,
                        range_info.get("start_byte"),
                        range_info.get("end_byte"),
                        payload.get("content"),
                    )
                    if center is not None:
                        return center
                snippet = payload.get("content")
                if isinstance(snippet, str) and snippet:
                    found = working_content.find(snippet)
                    if found != -1:
                        return found + len(snippet) // 2
            continue

        results = payload.get("results")
        if (
            tool_name == "search_keyword_in_directory"
            or isinstance(results, Sequence)
            and not isinstance(results, (str, bytes, bytearray))
        ) and isinstance(results, Sequence):
            for item in results:
                if not isinstance(item, Mapping):
                    continue
                item_path = item.get("path")
                if (
                    not isinstance(item_path, str)
                    or canonical_plan_path(item_path) != target_key
                ):
                    continue
                match_line = item.get("match_line")
                if type(match_line) is int and match_line >= 1:
                    return _line_center_char(working_content, match_line)
                item_range = item.get("range")
                if isinstance(item_range, Mapping):
                    start_line = item_range.get("start_line")
                    end_line = item_range.get("end_line")
                    if type(start_line) is int and start_line >= 1:
                        line = (
                            (start_line + end_line) // 2
                            if type(end_line) is int and end_line >= start_line
                            else start_line
                        )
                        return _line_center_char(working_content, line)
            continue

        if tool_name == "get_function_implementation":
            symbols = payload.get("symbols")
            if isinstance(symbols, Sequence) and not isinstance(
                symbols, (str, bytes, bytearray)
            ):
                for symbol in symbols:
                    if not isinstance(symbol, Mapping):
                        continue
                    symbol_path = symbol.get("path") or payload.get("path")
                    if (
                        not isinstance(symbol_path, str)
                        or canonical_plan_path(symbol_path) != target_key
                    ):
                        continue
                    center = _byte_range_center_char(
                        working_content,
                        symbol.get("start_byte"),
                        symbol.get("end_byte"),
                    )
                    if center is not None:
                        return center
                    start_line = symbol.get("start_line")
                    end_line = symbol.get("end_line")
                    if type(start_line) is int and start_line >= 1:
                        line = (
                            (start_line + end_line) // 2
                            if type(end_line) is int and end_line >= start_line
                            else start_line
                        )
                        return _line_center_char(working_content, line)
    return None


def should_continue_implementation_research(
    state: SoftwareDeveloperState,
    *,
    max_research_turns: int | None = None,
) -> str:
    if state.runtime_error_code is not None:
        return END
    if not state.atomic_implementation_research:
        return "implement_plan"
    last_research_step = state.atomic_implementation_research[-1]
    if getattr(last_research_step, "tool_calls", None):
        if (
            max_research_turns is not None
            and count_research_turns(state.atomic_implementation_research)
            >= max_research_turns
        ):
            return "implement_plan"
        return "should_continue_research"
    return "implement_plan"


def should_continue_after_preparation(state: SoftwareDeveloperState):
    if (
        state.developer_status is DeveloperStatus.FAILED
        or state.runtime_error_code is not None
    ):
        return END
    return "continue"


def route_after_staging(state: SoftwareDeveloperState):
    if (
        state.runtime_error_code is not None
        or state.developer_status is DeveloperStatus.FAILED
    ):
        return END
    if state.local_error:
        return "retry"
    plan = state.active_implementation_plan
    if plan is None:
        return END
    task = plan.tasks[state.current_task_idx]
    if state.current_atomic_task_idx >= len(task.atomic_tasks) - 1:
        return "commit"
    return "next_atomic"


def route_after_commit(state: SoftwareDeveloperState):
    if state.runtime_error_code is not None:
        return END
    result = state.last_edit_result
    if result is not None and result.status is EditStatus.APPLIED:
        return "advance"
    return END


def route_after_task_advance(state: SoftwareDeveloperState):
    plan = state.active_implementation_plan
    if plan is not None and state.current_task_idx < len(plan.tasks):
        return "continue"
    return "complete"


convert_tools_messages_to_ai_and_human = render_tool_messages


def failed_edit(result: EditResult) -> dict[str, Any]:
    update = {
        "last_edit_result": result,
        "developer_status": DeveloperStatus.FAILED,
        "developer_error_code": None,
        "developer_message": result.message,
    }
    if result.error_code == EditErrorCode.SENSITIVE_DATA_DETECTED:
        update.update(
            {
                "runtime_error_code": BudgetErrorCode.SENSITIVE_DATA_DETECTED,
                "runtime_message": SENSITIVE_DATA_MESSAGE,
            }
        )
    return update


def invalid_state(message: str) -> dict[str, Any]:
    return {
        "developer_status": DeveloperStatus.FAILED,
        "developer_error_code": DeveloperErrorCode.INVALID_STATE,
        "developer_message": message,
    }
