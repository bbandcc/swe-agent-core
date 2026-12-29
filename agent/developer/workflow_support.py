"""Deterministic validation, routing, and message adaptation for Developer."""

from bisect import bisect_right
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
import json
import re
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.constants import END

from agent.common.entities import PlanStatus
from agent.common.tool_message_renderer import render_tool_messages
from agent.developer.editing import (
    canonical_plan_path,
    extract_search_replace_old_text,
)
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
_MAX_AMBIGUOUS_MATCH_LINES = 5
_ENCLOSING_HEADER_RE = re.compile(
    r"^([ \t]*)(?:async[ \t]+def|def|class)[ \t]+\S"
)
_DEFAULT_NOOP_MESSAGE = (
    "The proposal does not change the working copy (net-zero NOOP transaction)."
)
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
        "local_retries": 0,
        "local_error": None,
        "local_error_context": None,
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
    """Keep tool evidence in one human turn, without assistant call metadata."""
    cleaned: list[AnyMessage] = []
    for message in messages:
        if getattr(message, "type", None) != "ai":
            if (cleaned and is_pseudo_tool_call_message(cleaned[-1])
                    and message.type == "human" and _message_text(message).startswith("[UNTRUSTED EVIDENCE]")):
                call = cleaned.pop()
                cleaned.append(HumanMessage(content=(
                    f"[UNTRUSTED PRIOR TOOL OBSERVATIONS]\n{call.content}\n{message.content}"
                )))
            else:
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
    search_text: str | None = None,
) -> str:
    """Prefer a unique SEARCH line, then a target-file observation or the head."""
    if not working_content or max_chars <= 0:
        return ""
    if len(working_content) <= max_chars:
        return working_content
    target_key = canonical_plan_path(target_path)
    if target_key is None:
        return working_content[:max_chars]
    if search_text:
        # Scan the source once. Keep only offsets for lines requested by SEARCH.
        positions = {line: None for line in search_text.splitlines() if line.strip()}
        offset = 0
        for raw in working_content.splitlines(keepends=True):
            line = raw.rstrip("\r\n")
            if line in positions:
                positions[line] = offset if positions[line] is None else -1
            offset += len(raw)
        unique = (line for line, pos in positions.items() if pos is not None and pos >= 0)
        anchor = max(unique, key=lambda line: len(line.strip()), default=None)
        if anchor is not None:
            center = positions[anchor] + len(anchor) // 2
            start = max(0, min(center - max_chars // 2, len(working_content) - max_chars))
            return working_content[start:start + max_chars]
    raw_start = _latest_target_window_start(
        working_content,
        target_key,
        research_messages,
        max_chars=max_chars,
    )
    if raw_start is None:
        return working_content[:max_chars]
    start = max(0, min(raw_start, len(working_content) - max_chars))
    return working_content[start : start + max_chars]


def _uniform_line_ending(text: str) -> str | None:
    without_crlf = text.replace("\r\n", "")
    has_crlf = "\r\n" in text
    has_lf = "\n" in without_crlf
    has_cr = "\r" in without_crlf
    if sum((has_crlf, has_lf, has_cr)) > 1:
        return None
    if has_crlf:
        return "\r\n"
    if has_cr:
        return "\r"
    return "\n"


def _indent_width(line: str) -> int:
    stripped = line.lstrip(" \t")
    return len(line[: len(line) - len(stripped)].expandtabs(4))


def _enclosing_scope_indices(
    raw_lines: Sequence[str], match_idx: int
) -> list[int]:
    """Return enclosing outer-to-inner class/def line indices for a match line."""
    if not raw_lines or not (0 <= match_idx < len(raw_lines)):
        return []
    anchor_indent = 0
    found_anchor = False
    for probe in range(match_idx, min(len(raw_lines), match_idx + 5)):
        if raw_lines[probe].strip():
            anchor_indent = _indent_width(raw_lines[probe])
            found_anchor = True
            break
    if not found_anchor:
        for probe in range(match_idx - 1, -1, -1):
            if raw_lines[probe].strip():
                anchor_indent = _indent_width(raw_lines[probe])
                break
    if anchor_indent == 0:
        return []

    headers: list[int] = []
    min_indent = anchor_indent
    for idx in range(match_idx - 1, -1, -1):
        line = raw_lines[idx]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if _ENCLOSING_HEADER_RE.match(line) is None:
            continue
        indent = _indent_width(line)
        if indent < min_indent:
            headers.append(idx)
            min_indent = indent
            if min_indent == 0:
                break
    headers.reverse()
    if len(headers) > 2:
        headers = [headers[0], headers[-1]]
    return headers


def _format_disambiguation_line(
    line_no: int, text: str, max_line_chars: int
) -> str:
    prefix = f"L{line_no}: "
    limit = max(max_line_chars - len(prefix), 12)
    if len(text) <= limit:
        return prefix + text
    if limit <= 3:
        return (prefix + text)[:max_line_chars]
    return prefix + text[: limit - 3] + "..."


def _render_ambiguous_match_block(
    match_ordinal: int,
    line_no: int,
    raw_lines: Sequence[str],
    budget: int,
) -> str:
    if budget <= 0:
        return ""
    title = f"[Match {match_ordinal} @ line {line_no}]"
    if len(title) >= budget:
        return title[:budget]

    idx = line_no - 1
    line_cap = min(140, max(budget - len(title) - 1, 24))
    enclosing = _enclosing_scope_indices(raw_lines, idx)
    neighbor_order = [
        candidate
        for candidate in (idx - 1, idx + 1, idx - 2, idx + 2)
        if 0 <= candidate < len(raw_lines)
    ]
    priority_indices: list[int] = []
    for candidate in (*enclosing, idx, *neighbor_order):
        if 0 <= candidate < len(raw_lines) and candidate not in priority_indices:
            priority_indices.append(candidate)

    selected: dict[int, str] = {}
    used = len(title)
    for candidate in priority_indices:
        formatted = _format_disambiguation_line(
            candidate + 1, raw_lines[candidate], line_cap
        )
        needed = 1 + len(formatted)
        if used + needed > budget:
            continue
        selected[candidate] = formatted
        used += needed

    ordered_lines = [title, *(selected[k] for k in sorted(selected))]
    return "\n".join(ordered_lines)[:budget]


def select_ambiguous_match_excerpt(
    working_content: str,
    model_output: str,
    *,
    max_chars: int = _LOCAL_EDIT_EXCERPT_MAX_CHARS,
) -> tuple[str, tuple[int, ...], int]:
    """Build a bounded disambiguation excerpt for an ambiguous SEARCH block.

    Returns ``(excerpt, match_lines, match_count)`` where ``match_lines`` lists
    up to the first five 1-indexed match start lines and ``match_count`` is the
    total exact non-overlapping occurrence count matching S1 semantics.
    """
    if not working_content or max_chars <= 0:
        return "", (), 0
    old_text = extract_search_replace_old_text(model_output)
    if not old_text:
        return "", (), 0

    line_ending = _uniform_line_ending(working_content)
    if line_ending is None:
        searchable = working_content
        needle = old_text
    else:
        searchable = working_content.replace("\r\n", "\n").replace("\r", "\n")
        needle = old_text.replace("\r\n", "\n").replace("\r", "\n")

    positions: list[int] = []
    step = len(needle)
    start = 0
    while True:
        found = searchable.find(needle, start)
        if found == -1:
            break
        positions.append(found)
        start = found + step

    match_count = len(positions)
    if match_count == 0:
        return "", (), 0

    lines_with_ends = searchable.splitlines(keepends=True)
    raw_lines = [line.rstrip("\r\n") for line in lines_with_ends]
    line_starts: list[int] = []
    offset = 0
    for line in lines_with_ends:
        line_starts.append(offset)
        offset += len(line)

    all_match_lines = [
        bisect_right(line_starts, pos) for pos in positions
    ]
    match_lines = tuple(all_match_lines[:_MAX_AMBIGUOUS_MATCH_LINES])
    lines_csv = ", ".join(str(line) for line in match_lines)
    if match_count > len(match_lines):
        header = (
            f"MATCH_AMBIGUOUS: {match_count} exact matches "
            f"(first {len(match_lines)} at lines {lines_csv}). "
            "Include unique surrounding lines:"
        )
    else:
        header = (
            f"MATCH_AMBIGUOUS: {match_count} exact matches "
            f"at lines {lines_csv}. Include unique surrounding lines:"
        )
    if len(header) >= max_chars:
        return header[:max_chars], match_lines, match_count

    distinct_lines: list[int] = []
    for line_no in match_lines:
        if line_no not in distinct_lines:
            distinct_lines.append(line_no)

    parts = [header]
    remaining = max_chars - len(header)
    total_slots = len(distinct_lines)
    for slot_index, line_no in enumerate(distinct_lines):
        slots_left = total_slots - slot_index
        # Reserve 1 char for the leading newline before this block.
        usable = remaining - 1
        if usable < 16:
            break
        block_budget = max(usable // slots_left, 16)
        block = _render_ambiguous_match_block(
            slot_index + 1, line_no, raw_lines, block_budget
        )
        if not block:
            break
        if 1 + len(block) > remaining:
            block = block[: max(remaining - 1, 0)]
        if not block:
            break
        parts.append(block)
        remaining -= 1 + len(block)

    excerpt = "\n".join(parts)[:max_chars]
    return excerpt, match_lines, match_count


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


def _line_start_char(working_content: str, line_number: int) -> int:
    lines = working_content.splitlines(keepends=True)
    if not lines:
        return 0
    index = min(max(line_number - 1, 0), len(lines) - 1)
    return sum(len(line) for line in lines[:index])


def _line_center_char(working_content: str, line_number: int) -> int:
    lines = working_content.splitlines(keepends=True)
    if not lines:
        return 0
    index = min(max(line_number - 1, 0), len(lines) - 1)
    start = sum(len(line) for line in lines[:index])
    return start + len(lines[index]) // 2


def _byte_offset_to_char(
    working_content: str,
    byte_offset: object,
) -> int | None:
    if type(byte_offset) is not int or byte_offset < 0:
        return None
    raw_bytes = working_content.encode("utf-8")
    if byte_offset > len(raw_bytes):
        return None
    return len(raw_bytes[:byte_offset].decode("utf-8", errors="ignore"))


def _latest_target_window_start(
    working_content: str,
    target_key: str,
    research_messages: Sequence[AnyMessage],
    *,
    max_chars: int,
) -> int | None:
    half = max_chars // 2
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
                    char_start = _byte_offset_to_char(
                        working_content,
                        range_info.get("start_byte"),
                    )
                    if char_start is not None:
                        return char_start
                    start_line = range_info.get("start_line")
                    if type(start_line) is int and start_line >= 1:
                        return _line_start_char(working_content, start_line)
                snippet = payload.get("content")
                if isinstance(snippet, str) and snippet:
                    found = working_content.find(snippet)
                    if found != -1:
                        return found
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
                    return _line_center_char(working_content, match_line) - half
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
                        return _line_center_char(working_content, line) - half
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
                    char_start = _byte_offset_to_char(
                        working_content,
                        symbol.get("start_byte"),
                    )
                    if char_start is not None:
                        return char_start
                    start_line = symbol.get("start_line")
                    if type(start_line) is int and start_line >= 1:
                        return _line_start_char(working_content, start_line)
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
    if result.status is EditStatus.NOOP and not result.message.strip():
        result = replace(result, message=_DEFAULT_NOOP_MESSAGE)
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
