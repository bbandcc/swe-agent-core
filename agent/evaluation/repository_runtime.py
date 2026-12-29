"""Externally injected Architect/Developer dependencies for repository research."""
from dataclasses import dataclass, replace
import hashlib
import json
import math
import re
from pathlib import Path
from collections.abc import Callable

from langchain_core.messages import BaseMessage

from agent.architect.runtime import ArchitectRuntime, InvalidPlanFormat, durable_architect_runtime
from agent.developer.runtime import DeveloperRuntime, durable_developer_runtime
from agent.evaluation.model_stage import ARCHITECT_STAGES, EXTRACT, ModelStage, current_stage
from agent.evaluation.repository_candidate import CandidatePolicy
from agent.evaluation.repository_scope import MAX_SCOPE_BYTES, inject_repository_scope
from agent.evaluation.repository_plan import validate_repository_plan
from agent.evaluation.repository_context import (
    ContextBudgetError, file_window_start, load_structure, project_research_context, research_tools,
)
from agent.runtime.architect_variant import ArchitectVariant
from agent.runtime.budget import BudgetErrorCode
from agent.runtime.calls import capture_model_exception
from agent.runtime.config import ModelRetryPolicy
from agent.workspace import (
    WorkspaceAccessPolicy, workspace_root_scope,
)

MAX_VALUES_BYTES = 8192
HISTORY_BYTES = 4096
FILE_VIEW_BYTES = 2048
TREE_VIEW_BYTES = 1024
_PLAN_FORMAT = (
    'One JSON object only, no fences. Escape embedded quotes. '
    '{"status":"ready","no_change_reason":"","tasks":[{"file_path":"str","logical_task":"str",'
    '"atomic_tasks":[{"atomic_task":"str","additional_context":"str"}]}]} '
    'ready: 1-32 unique workspace-relative files within editable prefixes, one task per file, '
    '1-32 nonempty edits each. For "no_changes" use tasks=[] and a concrete no_change_reason string.'
)
_INPUT_REFUSALS = {
    "Original task exceeds the context budget.": "ORIGINAL_TASK_LIMIT",
    "Task and explicit omission metadata exceed the budget.": "TASK_METADATA_LIMIT",
    "Combined runtime inputs exceed the model-view budget.": "COMBINED_INPUT_LIMIT",
    "Model timeout must be finite and positive.": "INVALID_TIMEOUT",
    "Expected text model view.": "INVALID_VIEW_TYPE",
    "Invalid context budget.": "INVALID_CONTEXT_BUDGET",
}


@dataclass(frozen=True)
class RepositoryRuntimes:
    architect: ArchitectRuntime
    developer: DeveloperRuntime
    tools: tuple
    load_structure: Callable[[], str]
    access_policy: WorkspaceAccessPolicy


def repository_plan_allowed(plan, workspace_root: Path, policy: CandidatePolicy,
                            access_policy: WorkspaceAccessPolicy | None = None) -> bool:
    """Compatibility boolean view of the public safe-diagnostic validator."""
    return validate_repository_plan(plan, workspace_root, policy, access_policy).allowed


def _excerpt(value: str, limit: int, kind: str, *, values: dict | None = None) -> str:
    raw = value.encode("utf-8")
    if len(raw) <= limit:
        return value
    start = file_window_start(values, raw, limit) if values and kind == "FILE" else 0
    # A centered window can land inside a multi-byte code point at either edge.
    while start and raw[start] & 0xC0 == 0x80:
        start -= 1
    end = min(start + limit, len(raw))
    while end < len(raw) and raw[end] & 0xC0 == 0x80:
        end -= 1
    content = raw[start:end].decode("utf-8")
    return (f"[UNTRUSTED {kind} EXCERPT; INCOMPLETE] total_utf8_bytes={len(raw)} "
            f"sha256={hashlib.sha256(raw).hexdigest()} range={start}:{end}\n"
            + content + "\n[INCOMPLETE VIEW: use repository tools to inspect remaining byte ranges; this is not the complete file.]")


def _feedback_view(feedback: dict) -> str:
    """Budget the JSON string again as an escaped field of the outer model view."""
    def compact(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

    def size():
        return len(compact(compact(view)).encode())

    view = dict(diagnostic_data_trust="untrusted", attempt=feedback.get("attempt", 0),
                status=feedback.get("status"), truncated=True, case_ids=[])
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

    if "local_edit" in feedback:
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
    if size() > 1024:
        raise ContextBudgetError("Combined runtime inputs exceed the model-view budget.")
    before, after = states["baseline"], states["post"]
    changed = [key for key in after if key in before and before[key] != after[key]]
    failures = [key for key in after if after[key] in ("failed", "error")]
    for key in dict.fromkeys(changed + failures):
        view["case_ids"].append(key)
        if size() > 1024:
            view["case_ids"].pop()
            break
    return compact(view)


def _view(values: dict, thinking_mode: str, *, compact_evidence=False) -> dict:
    projected = dict(values)
    feedback = values.get("verification_feedback")
    if feedback and ("baseline_results" in feedback or "post_results" in feedback):
        projected["verification_feedback"] = _feedback_view(feedback)
    elif feedback and "local_edit" in feedback:
        # Keep C3's dictionary shape and excerpt within the same field allowance.
        local = dict(feedback["local_edit"])
        bounded = {**feedback, "local_edit": local}
        while len(json.dumps(bounded, ensure_ascii=False, separators=(",", ":")).encode()) > 1024:
            if not local.get("excerpt"):
                raise ContextBudgetError("Combined runtime inputs exceed the model-view budget.")
            local["excerpt"] = local["excerpt"][:len(local["excerpt"]) // 2]
            bounded["truncated"] = True
        projected["verification_feedback"] = bounded
    timeout = projected.get("_model_request_timeout_seconds", 45.0)
    if (type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0):
        raise ContextBudgetError("Model timeout must be finite and positive.")
    histories = {key: projected[key] for key in (
        "implementation_research_scratchpad", "atomic_implementation_research", "research_findings", "research"
    ) if key in projected}
    for key in histories:
        projected[key] = []
    for key, limit, kind in (("file_content", FILE_VIEW_BYTES, "FILE"),
                             ("codebase_structure", TREE_VIEW_BYTES, "TREE")):
        if key in projected:
            if not isinstance(projected[key], str):
                raise ContextBudgetError("Expected text model view.")
            projected[key] = _excerpt(projected[key], limit, kind, values=values)
    def encode(value):
        if isinstance(value, BaseMessage):
            return {"role": value.type, "content": value.content}
        if hasattr(value, "model_dump"):
            return value.model_dump()
        raise TypeError("Unsupported model-view value.")
    def encoded_size():
        return len(json.dumps(projected, default=encode, ensure_ascii=False,
                              separators=(",", ":"), allow_nan=False).encode())
    def project_history(key, messages):
        remaining = MAX_VALUES_BYTES - encoded_size() + 2
        if remaining < 2:
            raise ContextBudgetError("Combined runtime inputs exceed the model-view budget.")
        architect = key in ("implementation_research_scratchpad", "research_findings")
        return project_research_context(
            messages, max_bytes=remaining if architect else min(HISTORY_BYTES, remaining),
            thinking_mode=thinking_mode, compact_evidence=architect and compact_evidence,
            for_editing=key == "research")

    for key, messages in histories.items():
        try:
            projected[key] = project_history(key, messages)
        except ContextBudgetError:
            if "codebase_structure" not in values:
                raise
            # Preserve the full scope header, task and constraints for both roles.
            projected["codebase_structure"] = _excerpt(values["codebase_structure"], MAX_SCOPE_BYTES, "TREE")
            projected[key] = project_history(key, messages)
    if encoded_size() > MAX_VALUES_BYTES:
        raise ContextBudgetError("Combined runtime inputs exceed the model-view budget.")
    return projected


def build_repository_runtimes(settings, workspace_root: Path, *, model_factory,
                              policy: CandidatePolicy = CandidatePolicy(), pricing=None,
                              secret_filter=None, access_policy: WorkspaceAccessPolicy | None = None,
                              model_request_timeout_seconds: float = 45.0, json_plan: bool = False,
                              max_output_tokens: int = 2048, thinking_mode: str = "disabled",
                              architect_variant: ArchitectVariant | None = None) -> RepositoryRuntimes:
    """Create lazy model seams; caller supplies the final guarded HTTP client.

    Partial views affect only model inputs; S1 receives the original working
    transaction through the existing Developer graph. Complete HTTP envelopes
    still require the caller's provider/financial admission boundary.
    """
    if type(max_output_tokens) is not int or max_output_tokens not in (2048, 4096):
        raise ValueError("Invalid repository output allowance.")
    if architect_variant is not None and thinking_mode != "enabled":
        raise ValueError("Invalid repository Architect experiment.")
    if type(policy) is not CandidatePolicy:
        raise ValueError("An independent candidate policy is required.")
    if (type(model_request_timeout_seconds) not in (int, float)
            or not math.isfinite(model_request_timeout_seconds) or model_request_timeout_seconds <= 0):
        raise ValueError("Model timeout must be finite and positive.")
    configured = access_policy or WorkspaceAccessPolicy()
    access = WorkspaceAccessPolicy(hidden_paths=tuple(dict.fromkeys((*configured.hidden_paths, *policy.protected_paths))),
                                   oracle_paths=configured.oracle_paths)
    tools = research_tools()
    def structure():
        with workspace_root_scope(workspace_root, access_policy=access):
            return _excerpt(load_structure(), TREE_VIEW_BYTES, "TREE")
    def factory(*args, **kwargs):
        stage = current_stage.get()
        if stage is None or stage.variant is not architect_variant:
            raise ValueError("Missing or inconsistent repository stage")
        expected = stage.limit if architect_variant else max_output_tokens
        if kwargs.get("max_retries") != 0 or kwargs.get("max_output_tokens") != expected:
            raise ValueError("Repository research has no provider retries or changed output allowance.")
        return model_factory(*args, **kwargs)
    common = dict(model_factory=factory, research_tools=tools, load_codebase_structure=structure,
                  model_request_timeout_seconds=model_request_timeout_seconds,
                  model_retry_policy=ModelRetryPolicy(max_attempts=1))
    architect = durable_architect_runtime(settings, max_output_tokens, pricing, json_plan=json_plan,
                                          architect_variant=architect_variant, **common)
    developer = durable_developer_runtime(settings, max_output_tokens, pricing, workspace_root=workspace_root,
        secret_filter=secret_filter, access_policy=access, **common)
    def guarded(call, name):
        validate_plan = name == EXTRACT
        def invoke(values):
            try:
                if validate_plan and json_plan:
                    # Keep the graph's correction signal without carrying the generated schema.
                    retry = "\nRegenerate a valid plan." if "\nRegenerate " in values["output_format"] else ""
                    values = {**values, "output_format": _PLAN_FORMAT + retry}
                projected = _view(inject_repository_scope(values, policy, access), thinking_mode,
                                  compact_evidence=architect_variant is ArchitectVariant.EVIDENCE)
            except (ContextBudgetError, TypeError, ValueError, UnicodeError) as error:
                reason = _INPUT_REFUSALS.get(str(error), "INVALID_MODEL_VIEW")
                return replace(capture_model_exception(BudgetErrorCode.MODEL_REQUEST_REJECTED),
                               error=f"Repository model input rejected: reason={reason}.")
            with workspace_root_scope(workspace_root, access_policy=access):
                response = call(projected)
            if validate_plan and response.value is not None:
                validation = validate_repository_plan(response.value, workspace_root, policy, access)
                if not validation.allowed:
                    index = validation.task_index if validation.task_index is not None else 'none'
                    reason = f'Repository plan rejected: reason={validation.reason_code}; task_index={index}.'
                    if json_plan and validation.reason_code in {"duplicate_path", "atomic_task_count"}:
                        return InvalidPlanFormat.rejected(response, reason)
                    return replace(response, value=None, error=reason,
                        error_code=BudgetErrorCode.MODEL_OUTPUT_INVALID)
            return response
        return ModelStage(name, architect_variant).wrap(invoke)

    architect = replace(architect, **{name: guarded(getattr(architect, name), name) for name in ARCHITECT_STAGES})
    developer = replace(
        developer, research_atomic_task=guarded(developer.research_atomic_task, "research"),
        propose_existing_file_edit=guarded(developer.propose_existing_file_edit, "edit"),
        propose_new_file=guarded(developer.propose_new_file, "edit"),
    )
    return RepositoryRuntimes(architect, developer, tools, structure, access)
