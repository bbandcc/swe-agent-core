"""Injectable and lazily constructed dependencies for the Architect graph."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
import json
from typing import Any

from langchain_core.output_parsers import JsonOutputParser
from langchain_core.tools import BaseTool

from agent.architect.models import ResearchEvaluation, ResearchStep
from agent.common.workspace_tree_evidence import render_workspace_tree_evidence
from agent.common.entities import ImplementationPlan
from agent.config import build_chat_model
from agent.config import ModelSettings
from agent.runtime.architect_variant import ArchitectVariant
from agent.runtime.budget import BudgetErrorCode
from agent.runtime.calls import (
    ModelCallResult,
    capture_model_failure,
    capture_model_result,
    invoke_model,
)
from agent.runtime.config import (
    DEFAULT_MODEL_REQUEST_TIMEOUT_SECONDS,
    ModelRetryPolicy,
    TokenPricing,
)
from agent.tools.codemap import codemap_tools
from agent.tools.search import search_tools
from agent.tools.write import get_files_structure
from helpers.prompts import markdown_to_prompt_template

RunnableInput = dict[str, Any]


class InvalidPlanFormat(ModelCallResult[None]):
    """Only a settled, structurally invalid plan may be regenerated."""

    @classmethod
    def rejected(cls, result, reason):
        return cls(None, result.usage, result.response_digest, reason, BudgetErrorCode.MODEL_OUTPUT_INVALID)


def _reject_constant(value):
    raise ValueError("Invalid JSON constant")


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return fields


def _structured_failure_reason(schema: type, result: dict[str, Any]) -> str:
    raw = result["raw"]
    tool_calls = getattr(raw, "tool_calls", None) or ()
    invalid_calls = getattr(raw, "invalid_tool_calls", None) or ()
    if invalid_calls:
        reason = "invalid_tool_call"
    elif not tool_calls:
        reason = "missing_tool_call"
    elif not any(
        isinstance(call, dict) and call.get("name") == schema.__name__
        for call in tool_calls
    ):
        reason = "unexpected_tool_call"
    elif result.get("parsing_error") is not None or result.get("parsed") is not None:
        reason = "schema_validation_error"
    else:
        reason = "empty_structured_output"
    return f"Structured output invalid: schema={schema.__name__}; reason={reason}."


@dataclass(frozen=True, slots=True)
class ArchitectRuntime:
    plan_next_step: Callable[[RunnableInput], ResearchStep]
    check_research_step: Callable[[RunnableInput], ResearchEvaluation]
    conduct_research: Callable[[RunnableInput], Any]
    extract_implementation_plan: Callable[[RunnableInput], ImplementationPlan]
    load_codebase_structure: Callable[[], str]
    research_round_limit: int | None = None
    last_n_observations: int | None = None
    architect_variant: ArchitectVariant | None = None
    compact_exchanges: bool = False


@lru_cache(maxsize=1)
def _plan_next_step_runnable():
    prompt = markdown_to_prompt_template(
        "agent/architect/prompts/plan_next_step_prompt.md"
    )
    return prompt | build_chat_model().with_structured_output(ResearchStep)


@lru_cache(maxsize=1)
def _check_research_runnable():
    prompt = markdown_to_prompt_template(
        "agent/architect/prompts/check_research_already_explored.md"
    )
    return prompt | build_chat_model().with_structured_output(ResearchEvaluation)


@lru_cache(maxsize=1)
def _conduct_research_runnable():
    prompt = markdown_to_prompt_template(
        "agent/architect/prompts/conduct_research_plan_prompt.md"
    )
    return prompt | build_chat_model().bind_tools(
        search_tools + codemap_tools
    )


@lru_cache(maxsize=1)
def _extract_implementation_runnable():
    prompt = markdown_to_prompt_template(
        "agent/architect/prompts/extract_implementation_plan.md"
    )
    return (
        prompt
        | build_chat_model()
        | JsonOutputParser(pydantic_object=ImplementationPlan)
    )


def default_architect_runtime() -> ArchitectRuntime:
    return ArchitectRuntime(
        plan_next_step=lambda values: _plan_next_step_runnable().invoke(values),
        check_research_step=lambda values: _check_research_runnable().invoke(
            values
        ),
        conduct_research=lambda values: _conduct_research_runnable().invoke(
            values
        ),
        extract_implementation_plan=lambda values: ImplementationPlan(
            **_extract_implementation_runnable().invoke(values)
        ),
        load_codebase_structure=_load_codebase_structure,
    )


def durable_architect_runtime(
    settings: ModelSettings,
    max_output_tokens: int,
    pricing: TokenPricing | None,
    *,
    model_request_timeout_seconds: float = DEFAULT_MODEL_REQUEST_TIMEOUT_SECONDS,
    model_retry_policy: ModelRetryPolicy | None = None,
    model_factory: Callable[..., Any] | None = None,
    research_tools: Sequence[BaseTool] | None = None,
    load_codebase_structure: Callable[[], str] | None = None,
    json_plan: bool = False,
    architect_variant: ArchitectVariant | None = None,
) -> ArchitectRuntime:
    """Retain raw usage; optionally inject a bounded model and matching tools.

    The caller must pass the same research tools to the graph's ToolNode.
    None preserves the production defaults; an empty sequence advertises none.
    """
    if architect_variant is not None and (
        type(architect_variant) is not ArchitectVariant or not json_plan
        or max_output_tokens != 4096 or model_factory is None
    ):
        raise ValueError("Architect experiments require a bounded JSON repository runtime.")
    plan_prompt = markdown_to_prompt_template(
        "agent/architect/prompts/plan_next_step_prompt.md"
    )
    check_prompt = markdown_to_prompt_template(
        "agent/architect/prompts/compact_check.md" if architect_variant is ArchitectVariant.CHECK
        else "agent/architect/prompts/check_research_already_explored.md"
    )
    research_prompt = markdown_to_prompt_template(
        "agent/architect/prompts/conduct_research_plan_prompt.md"
    )
    extract_prompt = markdown_to_prompt_template(
        "agent/architect/prompts/compact_plan.md" if architect_variant is ArchitectVariant.PLAN
        else "agent/architect/prompts/extract_implementation_plan.md"
    )
    parser = JsonOutputParser(pydantic_object=ImplementationPlan)
    retry_policy = model_retry_policy or ModelRetryPolicy()
    factory = build_chat_model if model_factory is None else model_factory
    tools = tuple(
        search_tools + codemap_tools if research_tools is None else research_tools
    )

    def model_for(values, *, extraction=False):
        timeout = values.get(
            "_model_request_timeout_seconds", model_request_timeout_seconds
        )
        return factory(
            settings,
            max_output_tokens=architect_variant.plan_limit if extraction and architect_variant else max_output_tokens,
            request_timeout_seconds=timeout,
            max_retries=retry_policy.max_attempts - 1,
        )

    def invoke_structured(prompt, schema, values):
        runnable = prompt | model_for(values).with_structured_output(
            schema, include_raw=True
        )
        result = invoke_model(pricing, lambda: runnable.invoke(values))
        if isinstance(result, ModelCallResult):
            return result
        parsed = result.get("parsed")
        if result.get("parsing_error") is not None or not isinstance(parsed, schema):
            return capture_model_failure(
                result["raw"],
                pricing,
                _structured_failure_reason(schema, result),
            )
        return capture_model_result(parsed, result["raw"], pricing)

    def invoke_extract(values):
        model = model_for(values, extraction=True)
        if json_plan:
            model = model.bind(response_format={"type": "json_object"})
        runnable = extract_prompt | model
        raw = invoke_model(pricing, lambda: runnable.invoke(values))
        if isinstance(raw, ModelCallResult):
            return raw
        try:
            if json_plan:
                # Never repair a partial object or accept fenced prose as a plan.
                data = json.loads(raw.content, object_pairs_hook=_unique_fields, parse_constant=_reject_constant)
                parsed = ImplementationPlan(**data)
            else:
                parsed = ImplementationPlan(**parser.invoke(raw))
        except Exception as error:
            if json_plan and isinstance(error, (TypeError, ValueError, RecursionError)):
                reason = "Invalid plan JSON or schema."
                return InvalidPlanFormat.rejected(capture_model_failure(raw, pricing, reason), reason)
            return capture_model_failure(raw, pricing, error)
        return capture_model_result(parsed, raw, pricing)

    def invoke_research(values):
        runnable = research_prompt | model_for(values).bind_tools(
            list(tools)
        )
        raw = invoke_model(pricing, lambda: runnable.invoke(values))
        if isinstance(raw, ModelCallResult):
            return raw
        return capture_model_result(raw, raw, pricing)

    return ArchitectRuntime(
        plan_next_step=lambda values: invoke_structured(
            plan_prompt, ResearchStep, values
        ),
        check_research_step=lambda values: invoke_structured(
            check_prompt, ResearchEvaluation, values
        ),
        architect_variant=architect_variant,
        conduct_research=invoke_research,
        extract_implementation_plan=invoke_extract,
        load_codebase_structure=(
            _load_codebase_structure
            if load_codebase_structure is None else load_codebase_structure
        ),
    )


def _load_codebase_structure() -> str:
    result = get_files_structure.invoke({"directory": "."})
    return render_workspace_tree_evidence(result)
