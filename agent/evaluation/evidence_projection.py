"""Compress only paired, visible repository observations. Never recover omitted text."""
from hashlib import sha256
import json
import re

from langchain_core.messages import HumanMessage

from agent.common.tool_message_renderer import INCOMPLETE_TOOL_EXCHANGE_MARKER


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Ambiguous evidence")
    return obj


def _read_fragment(data, call_id, recent):
    span = data["range"]
    start, end, total = (span[k] for k in ("start_byte", "end_byte", "total_bytes"))
    raw = data["content"].encode()
    identity = (data["path"], data["view"], data["content_version"])
    if (not all(type(x) is str and x for x in identity)
            or not all(type(x) is int for x in (start, end, total))
            or not 0 <= start < end <= total or end-start != len(raw)
            or sha256(raw).hexdigest() != data["content_hash"]):
        return
    pages = recent.setdefault((*identity, total, data.get("source_hash")), [])
    for left, right, other, source in pages:
        lo, hi = max(left, start), min(right, end)
        if lo >= hi or raw[lo-start:hi-start] != other[lo-left:hi-left]:
            continue
        # Ranges are half-open and relative to the original file, even for UTF-8.
        fragments = {str(a): raw[a-start:b-start].decode()
                     for a, b in ((start, lo), (hi, end)) if a < b}
        del data["content"]
        data["fragments_by_byte"] = fragments
        data["duplicate_bytes"] = dict(start=lo, end=hi, see_call=source)
        return
    # Reference only newer intact pages. Tail selection cannot orphan references.
    pages.append((start, end, raw, call_id))


def compact_exchanges(rendered, pairs):
    """Process newest first. Keep every call, status, locator and omission marker."""
    view = list(rendered)
    recent = {}
    for index in reversed(pairs):
        call, result = rendered[index:index+2]
        header, _, body = result.content.partition("\ncontent: ")
        if INCOMPLETE_TOOL_EXCHANGE_MARKER in header or not body.startswith("{"):
            continue
        match = re.fullmatch(r"\[UNTRUSTED TOOL CALL\]\ncall_id: ([\w.-]+)\ntool_name: (\w+)\narguments: (.*)",
                             call.content)
        if not match:
            continue
        key, name, args = match.groups()
        if not header.startswith(f"[UNTRUSTED EVIDENCE]\ntool_name: {name}\n"):
            continue
        try:
            data = json.loads(body, object_pairs_hook=_unique)
            if (data["ok"] is not True or type(data["truncated"]) is not bool
                    or not isinstance(data["content"], str)):
                continue
            if name == "get_raw_file_content":
                if json.loads(args, object_pairs_hook=_unique)["file_path"] != data["path"]:
                    continue
                _read_fragment(data, key, recent)
            elif name == "search_keyword_in_directory" and isinstance(data["results"], list):
                # The repository search adapter already supplies both representations.
                if _json(data["results"]) != data["content"]:
                    continue
                del data["content"]
            else:
                continue
            text = header + "\ncontent: " + _json(data)
            if len(_json(text).encode()) < len(_json(result.content).encode()):
                view[index+1] = HumanMessage(content=text)
        except (KeyError, ValueError, TypeError, RecursionError):
            continue  # Preserve malformed or incomplete observations verbatim.
    return view
