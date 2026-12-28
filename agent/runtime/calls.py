"""Small model-result seam that captures usage before output parsing."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_CEILING
from typing import Callable, Generic, TypeVar

import httpx
from langchain_core.messages import AIMessage

from agent.runtime.budget import BudgetErrorCode, UsageRecord, UsageStatus
from agent.runtime.config import TokenPricing

T = TypeVar("T")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_LOCAL_REJECTIONS = frozenset({
    BudgetErrorCode.MODEL_REQUEST_LIMIT_EXCEEDED,
    BudgetErrorCode.MODEL_REQUEST_REJECTED,
})


class ModelRequestRejected(httpx.TransportError):
    """Trusted adapter proof that this attempt was refused before dispatch.

    Never raise this after calling an external transport. Provider text, HTTP
    errors and uncertain outcomes cannot establish this accounting fact.
    """

    def __init__(self, error_code: BudgetErrorCode, message: str) -> None:
        if not isinstance(error_code, BudgetErrorCode) or error_code not in _LOCAL_REJECTIONS:
            raise ValueError("Only a local pre-dispatch rejection is permitted.")
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True, slots=True)
class UsageMeasurement:
    status: UsageStatus
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cost_microusd: int | None = None
    cost_source: str | None = None

    def for_call(self, call_id: str) -> UsageRecord:
        return UsageRecord(
            call_id=call_id,
            status=self.status,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            total_tokens=self.total_tokens,
            cost_microusd=self.cost_microusd,
            cost_source=self.cost_source,
        )


@dataclass(frozen=True, slots=True)
class ModelCallResult(Generic[T]):
    value: T | None
    usage: UsageMeasurement
    response_digest: str
    error: str | None = None
    error_code: BudgetErrorCode | None = None

    def __post_init__(self) -> None:
        if not _DIGEST.fullmatch(self.response_digest):
            raise ValueError("response_digest must be a SHA-256 hex digest.")
        if self.error is not None and not self.error.strip():
            raise ValueError("error must be non-empty or None.")
        if self.error_code is not None and not isinstance(
            self.error_code, BudgetErrorCode
        ):
            raise ValueError("error_code must be BudgetErrorCode or None.")


def invoke_model(pricing: TokenPricing | None, call: Callable[[], T]) -> T | ModelCallResult[None]:
    """Handle both SDK parsing failures and returned messages before application parsing."""
    try:
        result = call()
    except Exception as error:
        import openai

        code = classify_model_exception(error)
        if code is None:
            raise
        failure = capture_model_exception(code)
        if isinstance(error, openai.LengthFinishReasonError):
            usage = error.completion.usage
            details = getattr(usage, "completion_tokens_details", None)
            measurement = _measure({
                "input_tokens": getattr(usage, "prompt_tokens", None),
                "output_tokens": getattr(usage, "completion_tokens", None),
                "total_tokens": getattr(usage, "total_tokens", None),
                "output_token_details": {"reasoning": getattr(details, "reasoning_tokens", None)},
                "reasoning_tokens": getattr(usage, "reasoning_tokens", None),
            }, pricing)
            return replace(failure, usage=measurement)
        return failure

    raw = result.get("raw") if isinstance(result, dict) else result
    if isinstance(raw, AIMessage) and (
        raw.response_metadata.get("finish_reason") == "length"
        or raw.response_metadata.get("stop_reason") == "max_tokens"
    ):
        code = BudgetErrorCode.MODEL_OUTPUT_TRUNCATED
        return ModelCallResult(None, measure_usage(raw, pricing), _response_digest(raw), code.value, code)
    return result


def capture_model_result(
    value: T,
    raw_message: AIMessage,
    pricing: TokenPricing | None,
) -> ModelCallResult[T]:
    """Keep parsed value plus bounded accounting metadata, never raw content."""
    return ModelCallResult(
        value=value,
        usage=measure_usage(raw_message, pricing),
        response_digest=_response_digest(raw_message),
    )


def capture_model_failure(
    raw_message: AIMessage,
    pricing: TokenPricing | None,
    error: object,
) -> ModelCallResult[None]:
    """Persist usage/digest for a returned response whose parsing failed."""
    return ModelCallResult(
        value=None,
        usage=measure_usage(raw_message, pricing),
        response_digest=_response_digest(raw_message),
        error=str(error) or type(error).__name__,
        error_code=BudgetErrorCode.MODEL_OUTPUT_INVALID,
    )


def capture_model_exception(
    error_code: BudgetErrorCode,
) -> ModelCallResult[None]:
    """Capture a classified failure; only proven local rejection has zero use."""
    if not isinstance(error_code, BudgetErrorCode) or error_code not in {
        BudgetErrorCode.MODEL_REQUEST_TIMEOUT,
        BudgetErrorCode.MODEL_TRANSPORT_ERROR,
        BudgetErrorCode.MODEL_OUTPUT_TRUNCATED,
    } | _LOCAL_REJECTIONS:
        raise ValueError("error_code must identify a classified model failure.")
    response_digest = hashlib.sha256(
        error_code.value.encode("utf-8")
    ).hexdigest()
    return ModelCallResult(
        value=None,
        usage=(UsageMeasurement(UsageStatus.KNOWN, 0, 0, 0, 0, "not_dispatched")
               if error_code in _LOCAL_REJECTIONS else UsageMeasurement(UsageStatus.UNKNOWN)),
        response_digest=response_digest,
        error=error_code.value,
        error_code=error_code,
    )


def classify_model_exception(error: BaseException) -> BudgetErrorCode | None:
    """Classify provider failures without raw text."""
    import anthropic
    import httpx
    import openai

    if isinstance(error, openai.LengthFinishReasonError):
        return BudgetErrorCode.MODEL_OUTPUT_TRUNCATED

    # SDKs wrap local transport exceptions with APIConnectionError from err.
    # Follow only these explicit wrappers, never arbitrary context or text.
    current = error
    seen = set()
    for _ in range(8):
        if id(current) in seen:
            break
        seen.add(id(current))
        if isinstance(current, ModelRequestRejected):
            return current.error_code
        if (isinstance(current, (openai.APITimeoutError, anthropic.APITimeoutError))
                or not isinstance(current, (openai.APIConnectionError, anthropic.APIConnectionError))):
            break
        current = current.__cause__

    if isinstance(
        error,
        (
            httpx.TimeoutException,
            openai.APITimeoutError,
            anthropic.APITimeoutError,
        ),
    ):
        return BudgetErrorCode.MODEL_REQUEST_TIMEOUT
    if isinstance(
        error,
        (
            httpx.TransportError,
            openai.APIConnectionError,
            anthropic.APIConnectionError,
            openai.APIStatusError,
            anthropic.APIStatusError,
        ),
    ):
        return BudgetErrorCode.MODEL_TRANSPORT_ERROR
    return None


def measure_usage(
    message: AIMessage,
    pricing: TokenPricing | None,
) -> UsageMeasurement:
    metadata = message.usage_metadata or {}
    if "token_usage" in message.response_metadata:
        # SDK normalization can substitute zero for a missing wire count.
        raw = message.response_metadata["token_usage"]
        if not isinstance(raw, dict) or any(
            _token_value(raw.get(wire)) is None or raw[wire] != metadata.get(normalized)
            for wire, normalized in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens"))
        ):
            return UsageMeasurement(UsageStatus.UNKNOWN)
        total = raw.get("total_tokens")
        if total is not None and (_token_value(total) is None or total != raw["prompt_tokens"] + raw["completion_tokens"]):
            return UsageMeasurement(UsageStatus.UNKNOWN)
        details = raw.get("completion_tokens_details")
        if details is not None and not isinstance(details, dict):
            return UsageMeasurement(UsageStatus.UNKNOWN)
        wire_counts = (raw.get("reasoning_tokens"), (details or {}).get("reasoning_tokens"))
        return _measure(metadata, pricing, wire_counts)
    return _measure(metadata, pricing)


def _measure(metadata: dict, pricing: TokenPricing | None, wire_counts: tuple = ()) -> UsageMeasurement:
    input_tokens = _token_value(metadata.get("input_tokens"))
    output_tokens = _token_value(metadata.get("output_tokens"))
    total_tokens = _token_value(metadata.get("total_tokens"))
    if input_tokens is None and output_tokens is None and total_tokens is None:
        return UsageMeasurement(UsageStatus.UNKNOWN)
    if metadata.get("total_tokens") is not None and total_tokens is None:
        return UsageMeasurement(UsageStatus.UNKNOWN)
    if (input_tokens is not None and output_tokens is not None
            and total_tokens not in (None, input_tokens + output_tokens)):
        return UsageMeasurement(UsageStatus.UNKNOWN)
    # Reasoning is already included in output. Conflicting subsets invalidate the estimate.
    details = metadata.get("output_token_details") or {}
    if not isinstance(details, dict):
        return UsageMeasurement(UsageStatus.UNKNOWN)
    counts = [n for n in (metadata.get("reasoning_tokens"), details.get("reasoning"), *wire_counts) if n is not None]
    if any(_token_value(n) is None or output_tokens is None or n > output_tokens or n != counts[0] for n in counts):
        return UsageMeasurement(UsageStatus.UNKNOWN)
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens
    if input_tokens is None or output_tokens is None or total_tokens is None:
        return UsageMeasurement(
            UsageStatus.PARTIAL,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )
    if pricing is None:
        return UsageMeasurement(
            UsageStatus.PARTIAL,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )
    cost = (
        Decimal(input_tokens) * pricing.input_cost_per_million_tokens
        + Decimal(output_tokens) * pricing.output_cost_per_million_tokens
    )
    return UsageMeasurement(
        UsageStatus.KNOWN,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cost_microusd=int(cost.to_integral_value(rounding=ROUND_CEILING)),
        cost_source="configured_estimate",
    )


def _token_value(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _response_digest(message: AIMessage) -> str:
    bounded_identity = {
        "id": message.id,
        "tool_call_ids": [call.get("id") for call in message.tool_calls],
        "content": message.content,
    }
    encoded = json.dumps(
        bounded_identity, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
