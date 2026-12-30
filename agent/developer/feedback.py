"""Anonymous verification summaries for Developer model inputs."""
import json
import re


def feedback_view(feedback: dict, *, include_local: bool = False) -> str:
    """Budget the JSON string again as an escaped field of the outer model view."""
    def compact(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

    def render():
        # Research shares a prompt section with the task context. Count its separator too.
        return ("" if include_local else "\n\n") + compact(view)

    def size():
        return len(compact(render()).encode())

    attempt = feedback.get("attempt")
    status = feedback.get("status")
    view = dict(diagnostic_data_trust="untrusted",
                attempt=attempt if type(attempt) is int and 0 <= attempt <= 2 else 0,
                status=status if status in ("regression", "pre_existing_failure", "improved") else None,
                truncated=True, case_ids=[])
    states = {}
    aliases = {}
    statuses = {"pass": "passed", "fail": "failed", "timeout": "error", "execution_error": "error"}
    for phase in ("baseline", "post"):
        counts = dict(passed=0, failed=0, error=0, not_run=0)
        states[phase] = {}
        for result in feedback.get(phase + "_results", []):
            for case in result.get("cases") or [result]:
                status = statuses.get(case["status"], case["status"])
                status = status if status in counts else "not_run"
                counts[status] += 1
                if "case_id" in case:
                    key = case["case_id"]
                    # Native observer IDs are already anonymous. Never forward arbitrary test names.
                    match = re.fullmatch(r"(?:test_observer::test_case\[)?(c[0-9]{4,8})\]?", key)
                    alias = match[1] if match else aliases.setdefault(key, f"anon{len(aliases)}")
                    states[phase][alias] = status
        view[phase] = counts

    if include_local and "local_edit" in feedback:
        local = feedback["local_edit"]
        view["local_edit"] = {k: local[k] for k in ("code", "attempt", "message", "parse_subcode",
                                                     "match_count", "match_lines") if k in local}
        excerpt = local.get("excerpt")
        if isinstance(excerpt, str) and excerpt:
            # Leave room for changed case IDs as well as the local source window.
            limit = min(992, size() + 448)
            width = min(448, len(excerpt))
            while width:
                start = (len(excerpt) - width) // 2 if local.get("code") == "match_not_found" else 0
                view["local_edit"]["excerpt"] = excerpt[start:start + width]
                if size() <= limit:
                    break
                width //= 2
            else:
                del view["local_edit"]["excerpt"]
    if size() > 1024:
        raise ValueError("Combined runtime inputs exceed the model-view budget.")
    before, after = states["baseline"], states["post"]
    changed = [key for key in after if key in before and before[key] != after[key]]
    failures = [key for key in after if after[key] in ("failed", "error")]
    for key in dict.fromkeys(changed + failures):
        view["case_ids"].append(key)
        if size() > 1024:
            view["case_ids"].pop()
            break
    return render()
