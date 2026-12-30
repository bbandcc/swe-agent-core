"""Small unhinted research views; no model I/O or durable-state mutation."""
from collections.abc import Sequence
import hashlib
import json
from pathlib import PurePath
import re
from typing import Annotated, Any

from langchain_core.messages import AnyMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from pydantic import PlainSerializer, SkipValidation

from agent.common.tool_message_renderer import (
    INCOMPLETE_TOOL_EXCHANGE_MARKER, UNTRUSTED_EVIDENCE_MARKER, render_tool_messages,
)
from agent.evaluation.evidence_projection import compact_exchanges
from agent.tools.codemap import _SYMBOL_ADAPTERS, get_raw_file_content
from agent.tools.read_contract import clip_utf8, tool_failure
from agent.tools.symbol_contract import MAX_SYMBOL_INPUT_BYTES, SourceSymbol
from agent.tools.search import search_keyword_in_directory
from agent.tools.write import get_files_structure
from agent.workspace import canonical_workspace_relative_path

OBSERVATION_BYTES = 2048
_MATCHED_SYMBOL_BYTES = 128

# Preserve raw JSON types until the tool can return a structured range error.
_RawArgument = PlainSerializer(lambda value: value, return_type=Any)
_IntegerArgument = Annotated[int | None, SkipValidation(), _RawArgument]
_Symbol = Annotated[str | None, SkipValidation(), _RawArgument]


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _locate_line(request: dict, page: dict, line: int) -> int | dict:
    """Scan version-bound S4 pages, retaining only a possible split CRLF."""
    carry = ""
    while page["ok"]:
        span = page["range"]
        text = carry + page["content"]
        base = span["start_byte"] - len(carry)
        carry = "\r" if page["continuation"] and text.endswith("\r") else ""
        # A sentinel makes splitlines count the last, unfinished line separately.
        lines = (text.removesuffix(carry) + "x").splitlines(keepends=True)
        if line <= len(lines):
            offset = base + len("".join(lines[:line - 1]).encode())
            if offset < span["total_bytes"]:
                return offset
            break
        if not page["continuation"]:
            break
        line -= len(lines) - 1
        page = get_raw_file_content.invoke({**request, "cursor": page["continuation"]})
    if not page["ok"]:
        return page
    return tool_failure(page["path"], "invalid_range", "Line exceeds file length.")


def _ambiguous(path: str, matches: list[SourceSymbol]) -> dict:
    result = tool_failure(path, "ambiguous_symbol", "Use a qualified name or start_line.")
    candidates = []
    result.update(candidates=candidates, truncated=True, omitted_items=len(matches))
    if len(json.dumps(result)) > OBSERVATION_BYTES:
        result["path"] = None
    for symbol in matches:
        candidates.append(dict(qualified_symbol=symbol.qualified_symbol, kind=symbol.kind,
            start_line=symbol.start_line, end_line=symbol.end_line,
            start_byte=symbol.start_byte, end_byte=symbol.end_byte))
        omitted = len(matches) - len(candidates)
        trial = dict(result, truncated=bool(omitted), omitted_items=omitted)
        # ASCII-escaped JSON also bounds the UTF-8 ToolMessage serialization.
        if len(json.dumps(trial)) > OBSERVATION_BYTES:
            candidates.pop()
            break
        result = trial
    return result


def _locate_symbol(request: dict, page: dict, name: str) -> SourceSymbol | dict:
    path = page["path"]
    adapter = _SYMBOL_ADAPTERS.get(PurePath(path).suffix.lower())
    if adapter is None:
        return tool_failure(path, "unsupported_file_type", "No symbol extractor for this file.")
    if page["range"]["total_bytes"] > MAX_SYMBOL_INPUT_BYTES:
        return tool_failure(path, "source_too_large", "Symbol input exceeds the size limit.")
    # Use codemap._extract_file's adapter directly on authorized pages so disk
    # and staged reads cannot diverge or select different workspace identities.
    source = bytearray(page["content"], "utf-8")
    while page["continuation"]:
        page = get_raw_file_content.invoke({**request, "cursor": page["continuation"]})
        if not page["ok"]:
            return page
        source.extend(page["content"].encode())
    # A lookup needs more than the S4 listing's 128 entries; class and method
    # spans overlap. Keep the index bounded and never infer uniqueness on a prefix.
    extract, _ = adapter
    index = extract(path, bytes(source), max_entries=1024, max_source_bytes=2 * MAX_SYMBOL_INPUT_BYTES)
    if index.issue:
        return tool_failure(path, index.issue.error_code, "Cannot extract symbols from this source.")
    if index.truncated:
        return tool_failure(path, "symbol_index_truncated", "Incomplete symbol index; use start_line.")
    matches = [s for s in index.symbols if s.kind in {"class", "function", "method"}
               and (s.qualified_symbol == name or s.qualified_symbol.rsplit(".", 1)[-1] == name)]
    if not matches:
        return tool_failure(path, "definition_not_found", "No matching class, function or method.")
    return matches[0] if len(matches) == 1 else _ambiguous(path, matches)


def _located_page(request: dict, line: int | None, name: str | None) -> dict:
    first = get_raw_file_content.invoke(request)
    if not first["ok"]:
        return first
    if name is not None:
        match = _locate_symbol(request, first, name)
        if isinstance(match, dict):
            return match
        start, line = match.start_byte, match.start_line
    else:
        assert line is not None
        start = _locate_line(request, first, line)
        if isinstance(start, dict):
            return start
    page = first if start == 0 else get_raw_file_content.invoke({**request, "start_byte": start})
    if not page["ok"]:
        return page
    if (page["path"], page["view"], page["content_version"]) != (
            first["path"], first["view"], first["content_version"]):
        return tool_failure(first["path"], "stale_cursor", "Source changed during lookup.", stale=True)
    page["range"]["start_line"] = line
    if name is not None:
        label, clipped = clip_utf8(match.qualified_symbol, _MATCHED_SYMBOL_BYTES)
        page["matched_symbol"] = label
        if clipped:
            page["matched_symbol_truncated"] = True
    return page


def _raw_observation(result: dict, content: str, *, truncated: bool) -> dict:
    span = dict(result["range"])
    span["end_byte"] = span["start_byte"] + len(content.encode("utf-8"))
    if "start_line" in span:
        span["end_line"] = span["start_line"] + len(content.splitlines()) - 1
    warnings = list(result["warnings"])
    if truncated:
        warnings.append("Independent page; use end_byte as next start and compare content_version.")
    return {**result, "content": content, "source_page_hash": result["content_hash"],
        "content_hash": _hash(content), "range": span, "truncated": truncated, "continuation": None,
        "limits": {"max_bytes": OBSERVATION_BYTES}, "warnings": warnings}


def _fits_observation(page: dict) -> bool:
    return len(json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= OBSERVATION_BYTES


def _bounded_raw_observation(result: dict, *, located: bool) -> dict:
    content, clipped = clip_utf8(result["content"], OBSERVATION_BYTES)
    page = _raw_observation(result, content, truncated=clipped or result["truncated"])
    if not located or _fits_observation(page):
        return page

    # With truncation metadata fixed, JSON size grows monotonically with the
    # character prefix. Measure each candidate to account for escaping and offsets.
    low, high = 1, len(content) - 1
    best = None
    while low <= high:
        count = (low + high) // 2
        candidate = _raw_observation(result, content[:count], truncated=True)
        if _fits_observation(candidate):
            best = candidate
            low = count + 1
        else:
            high = count - 1
    if best is None:
        return tool_failure(None, "repository_observation_limit", "File metadata leaves no room for a read page.")
    return best


@tool("get_raw_file_content", parse_docstring=True)
def repository_raw_file(file_path: str, start_byte: _IntegerArgument = None, end_byte: _IntegerArgument = None,
                        cursor: str | None = None,
                        state: Annotated[Any, InjectedState] = None,
                        start_line: _IntegerArgument = None, symbol_name: _Symbol = None) -> dict[str, object]:
    """Read up to 2048 UTF-8 bytes by byte range, or a 2048-byte JSON page by line or symbol.

    Args:
        file_path: Workspace path.
        start_byte: Inclusive offset, defaults to zero for byte reads.
        end_byte: Exclusive offset.
        cursor: Unsupported; compare content_version.
        state: Trusted graph state injected by ToolNode, never model supplied.
        start_line: One-based line.
        symbol_name: Bare or qualified class, function or method.
    """
    located = start_line is not None or symbol_name is not None
    if located:
        if (start_byte is not None or end_byte is not None
                or (start_line is not None and (type(start_line) is not int or start_line <= 0))
                or (symbol_name is not None and (start_line is not None or type(symbol_name) is not str
                                                 or not symbol_name.strip()))):
            return tool_failure(None, "repository_read_range", "Use one positive line, symbol or byte range.")
    else:
        start_byte = 0 if start_byte is None else start_byte
        if (type(start_byte) is not int or start_byte < 0 or (end_byte is not None and
                (type(end_byte) is not int or not start_byte <= end_byte <= start_byte + OBSERVATION_BYTES))):
            return tool_failure(None, "repository_read_range", "Requested range exceeds the 2048-byte page.")
    if cursor is not None:
        return tool_failure(None, "repository_cursor_unsupported", "Use independent byte ranges and check version metadata.")

    request = {"file_path": file_path, "state": state}
    result = (_located_page(request, start_line, symbol_name) if located else
              get_raw_file_content.invoke({**request, "start_byte": start_byte, "end_byte": end_byte}))
    if not result.get("ok"):
        return result
    return _bounded_raw_observation(result, located=located)


def _small_view(result: dict[str, object], *, list_key: str, max_items: int):
    if not result.get("ok"):
        return result
    # Source cursor advances over the original S4 result, not this projection.
    # Therefore it must never be returned after projection drops an item.
    items = result.get(list_key, [])
    retained = []
    for item in items[:max_items]:
        trial = json.dumps(retained + [item], ensure_ascii=False, separators=(",", ":"))
        if len(trial.encode()) > OBSERVATION_BYTES:
            break
        retained.append(item)
    text = json.dumps(retained, ensure_ascii=False, separators=(",", ":"))
    omitted = len(items) - len(retained)
    return {"ok": True, "path": result["path"], list_key: retained, "content": text,
        "content_hash": _hash(text), "source_content_hash": result.get("content_hash"),
        "omitted_items": omitted, "source_item_count": len(items),
        "truncated": bool(result["truncated"] or omitted), "continuation": None,
        "warnings": list(result.get("warnings", [])) + ["View-only page; narrow the query to inspect omitted material. Cursors are not exposed."]}


@tool("search_keyword_in_directory", parse_docstring=True)
def repository_search(directory: str, search_term: str, cursor: str | None = None) -> dict[str, object]:
    """Find a literal term with at most five matches and 2048 bytes of evidence.

    Args:
        directory: Permitted workspace directory to search.
        search_term: Literal term of at least three characters; narrow if truncated.
        cursor: Unsupported because projected results have different page bounds.
    """
    if cursor is not None:
        return tool_failure(None, "repository_cursor_unsupported", "Narrow the search instead of using a projected cursor.")
    return _small_view(search_keyword_in_directory.invoke({"directory": directory,
        "search_term": search_term, "context": 0}), list_key="results", max_items=5)


@tool("get_files_structure", parse_docstring=True)
def repository_tree(directory: str = ".", cursor: str | None = None) -> dict[str, object]:
    """List a small repository tree without providing answer-location hints.

    Args:
        directory: Permitted workspace directory; inspect children with another call.
        cursor: Unsupported; descend into a narrower directory when truncated.
    """
    if cursor is not None:
        return tool_failure(None, "repository_cursor_unsupported", "Inspect a narrower directory instead of a projected cursor.")
    result = get_files_structure.invoke({"directory": directory, "max_depth": 2, "max_entries": 12})
    if not result.get("ok"):
        return result
    text, clipped = clip_utf8(result["content"], OBSERVATION_BYTES)
    return {"ok": True, "path": result["path"], "content": text, "content_hash": _hash(text),
        "source_content_hash": result["content_hash"], "content_version": result["content_version"],
        "source_range": result["range"], "content_truncated": clipped,
        "truncated": bool(clipped or result["truncated"]), "continuation": None,
        "warnings": list(result["warnings"]) + ["View-only page; descend into a narrower directory to inspect omitted entries."]}


def research_tools() -> tuple:
    return repository_raw_file, repository_search, repository_tree


def load_structure() -> str:
    """Use within the externally supplied workspace/access scope."""
    return "[UNTRUSTED EVIDENCE]\n" + json.dumps(repository_tree.invoke({}), ensure_ascii=False)


class ContextBudgetError(ValueError):
    """The original task cannot fit without silently truncating user input."""


def _observations(messages):
    """Read paired results in reverse order, including already rendered graph inputs."""
    rendered = render_tool_messages(messages)
    for index in reversed(range(len(rendered))):
        result = rendered[index]
        if result.type != "human" or not isinstance(result.content, str):
            continue
        prefix = "[UNTRUSTED PRIOR TOOL OBSERVATIONS]\n"
        if result.content.startswith(prefix):
            call, _, evidence = result.content[len(prefix):].partition("\n" + UNTRUSTED_EVIDENCE_MARKER)
        elif index and rendered[index - 1].type == "ai" and result.content.startswith(UNTRUSTED_EVIDENCE_MARKER + "\n"):
            call, evidence = rendered[index - 1].content, result.content
        else:
            continue
        if not isinstance(call, str) or not call.startswith("[UNTRUSTED TOOL CALL]\n"):
            continue
        header, _, body = evidence.partition("\ncontent: ")
        if INCOMPLETE_TOOL_EXCHANGE_MARKER in header or not body.startswith("{"):
            continue
        name = call.partition("\ntool_name: ")[2].partition("\n")[0]
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            continue
        if isinstance(payload, dict) and payload.get("ok") is True:
            yield name, payload


def _line_offset(source: bytes, line: int) -> int | None:
    # Match search.py's one-based splitlines(), retaining CRLF in the byte count.
    lines = source.decode().splitlines(keepends=True)
    if 1 <= line <= len(lines):
        return len("".join(lines[:line - 1]).encode())
    return None


def _search_offset(result: dict, path: str, source: bytes) -> int | None:
    hits = result.get("results")
    if not isinstance(hits, list):
        return None
    for hit in hits:
        if not isinstance(hit, dict) or canonical_workspace_relative_path(hit.get("path")) != path:
            continue
        span = hit.get("range", {})
        if not isinstance(span, dict):
            continue
        offset = hit.get("start_byte", span.get("start_byte"))
        if type(offset) is int and 0 <= offset < len(source):
            return offset
        line = hit.get("match_line", span.get("start_line"))
        if type(line) is int and (offset := _line_offset(source, line)) is not None:
            return offset
    return None


def _task_offset(values: dict, source: bytes) -> int | None:
    hints = "\n".join(values[key] for key in ("additional_context", "task", "development_task")
                      if isinstance(values.get(key), str))
    location = r"\b(lines?|L|bytes?(?: offset)?)\s*[:=]?\s*(\d{1,10})\b"
    for match in re.finditer(location, hints, re.I):
        number = int(match[2])
        if match[1].lower().startswith("b"):
            if number < len(source):
                return number
        elif (offset := _line_offset(source, number)) is not None:
            return offset

    # Prefer declarations to incidental mentions. Avoid guessing between overloads.
    symbols = set(re.findall(r"\b[A-Za-z_]\w*\b", hints))
    declarations = [m.start() for m in re.finditer(
        rb"(?m)^[ \t]*(?:async\s+)?(?:def|class)\s+(\w+)\b", source)
        if m[1].decode() in symbols]
    if len(declarations) == 1:
        return declarations[0]
    for symbol in re.findall(r"`([A-Za-z_]\w*)`", hints):
        matches = list(re.finditer(rb"\b" + re.escape(symbol.encode()) + rb"\b", source))
        if len(matches) == 1:
            return matches[0].start()
    return None


def file_window_start(values: dict, source: bytes, limit: int) -> int:
    """Keep the offset-only API for callers that do not render an excerpt."""
    return file_window_bounds(values, source, limit)[0]


def file_window_bounds(values: dict, source: bytes, limit: int) -> tuple[int, int]:
    """Select offsets only. Evidence never supplies the actual source text."""
    path = canonical_workspace_relative_path(values.get("file_path") or values.get("target_file"),
                                             allow_root=False)
    if not path:
        return 0, limit
    anchor = None
    for key in ("research", "atomic_implementation_research"):
        for name, result in _observations(values.get(key, ())):
            if name == "search_keyword_in_directory" and anchor is None:
                anchor = _search_offset(result, path, source)
            if (name == "get_raw_file_content"
                    and canonical_workspace_relative_path(result.get("path")) == path
                    and isinstance(result.get("range"), dict)):
                start = result["range"].get("start_byte")
                if type(start) is int and 0 <= start < len(source):
                    # A locator marks the target itself. Legacy byte reads select
                    # a page whose left edge must remain exactly as requested.
                    if type(result["range"].get("start_line")) is int:
                        # Reserve at least three quarters for the located body.
                        left = max(0, start - limit // 4)
                        if left and source[left - 1] != 10:
                            newline = source.find(b"\n", left, start)
                            left = newline + 1 if newline >= 0 else start
                        right = min(len(source), left + limit)
                        if right < len(source):
                            # Fall back to UTF-8 truncation for an oversized target line.
                            newline = source.rfind(b"\n", start, right)
                            if newline >= 0:
                                right = newline + 1
                        return left, right
                    return start, min(len(source), start + limit)
    if anchor is None:
        anchor = _task_offset(values, source)
    left = max(0, anchor - limit // 2) if anchor is not None else 0
    return left, min(len(source), left + limit)


def _human_history(rendered: list[AnyMessage], *, pairs_only: bool) -> list[AnyMessage]:
    """Keep each rendered exchange atomic without replaying assistant reasoning."""
    history = []
    index = 0
    while index < len(rendered):
        item = rendered[index]
        index += 1
        if item.type != "ai":
            history.append(item)
            continue
        content = item.content
        if _is_exchange(rendered, index - 1):
            content = f"[UNTRUSTED PRIOR TOOL OBSERVATIONS]\n{content}\n{rendered[index].content}"
            index += 1
        elif pairs_only:
            history.append(item)
            continue
        else:
            content = f"[UNTRUSTED PRIOR ASSISTANT TEXT]\n{content}"
        history.append(HumanMessage(content=content))
    return history


def _is_exchange(rendered, index):
    current = rendered[index]
    return (current.type == "ai" and isinstance(current.content, str)
            and current.content.startswith("[UNTRUSTED TOOL CALL]")
            and index + 1 < len(rendered) and rendered[index + 1].type == "human"
            and isinstance(rendered[index + 1].content, str)
            and rendered[index + 1].content.startswith(UNTRUSTED_EVIDENCE_MARKER))


def project_research_context(messages: Sequence[AnyMessage], *, max_bytes: int = 8192,
                             max_messages: int = 14, thinking_mode: str = "disabled",
                             compact_evidence: bool = False, for_editing: bool = False) -> list[AnyMessage]:
    """Render a bounded view, retaining the first task and recent complete pairs.

    Budget covers serialized role/content only; callers must still validate the
    complete provider envelope (prompts, tools and other model inputs included).
    Omission markers are evidence metadata, never a substitute model response.
    """
    if type(max_bytes) is not int or max_bytes <= 0 or type(max_messages) is not int or max_messages < 2:
        raise ContextBudgetError("Invalid context budget.")
    if not messages:
        return []
    rendered = render_tool_messages(messages)
    if compact_evidence:
        pairs = [i for i in range(max(0, len(rendered)-2*max_messages), len(rendered))
                 if _is_exchange(rendered, i)]
        rendered = compact_exchanges(rendered, pairs)
    if thinking_mode == "enabled" or for_editing:
        rendered = _human_history(rendered, pairs_only=thinking_mode != "enabled")
    def encoded(items):
        return json.dumps([{"role": item.type, "content": item.content} for item in items],
                          ensure_ascii=False, separators=(",", ":")).encode()
    # The edit task is a separate field. A folded tool pair is never a pinned task.
    head = rendered[:1] if not for_editing and messages[0].type == "human" else []
    start = len(head)
    if head and len(encoded(head)) > max_bytes:
        raise ContextBudgetError("Original task exceeds the context budget.")
    if len(rendered) <= max_messages and len(encoded(rendered)) <= max_bytes:
        return rendered
    groups, index = [], start
    while index < len(rendered):
        if _is_exchange(rendered, index):
            groups.append(rendered[index:index + 2]); index += 2
        else:
            groups.append([rendered[index]]); index += 1
    tail = []
    for group in reversed(groups):
        proposed = group + tail
        omitted = rendered[start:len(rendered) - len(proposed)]
        marker = HumanMessage(content=f"[CONTEXT OMITTED] messages={len(omitted)} sha256={hashlib.sha256(encoded(omitted)).hexdigest()}")
        view = [*head, marker, *proposed]
        if len(view) > max_messages or len(encoded(view)) > max_bytes:
            break
        tail = proposed
    omitted = rendered[start:len(rendered) - len(tail)]
    marker = HumanMessage(content=f"[CONTEXT OMITTED] messages={len(omitted)} sha256={hashlib.sha256(encoded(omitted)).hexdigest()}")
    view = [*head, marker, *tail]
    if len(encoded(view)) > max_bytes:
        raise ContextBudgetError("Task and explicit omission metadata exceed the budget.")
    return view
