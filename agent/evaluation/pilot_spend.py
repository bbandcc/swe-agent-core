"""One-trial HTTP spending admission under the frozen DeepSeek CNY contract.

This is a non-refundable request allowance, not a resumable financial ledger.
Assumes the provider follows its published V4.1 template, token and CNY prices;
the derivation and scope are in research/remaining-20261111/BUDGET_RESEARCH.md.
"""

import hashlib
import json
import os
from pathlib import Path
import threading

import httpx

from agent.evaluation.model_stage import EXTRACT, ModelStage, current_stage
from agent.runtime.calls import ModelRequestRejected
from agent.runtime.budget import BudgetErrorCode
MAX_REQUESTS = 8
INPUT_TOKENS = 49152
OUTPUT_TOKENS = 2048
RESERVE_MICROCNY = 2 * INPUT_TOKENS + 8 * OUTPUT_TOKENS
HARD_LIMIT_MICROCNY = 1_000_000
MAX_RESPONSE_BYTES = 128 * 1024
# Reviewed 2026-11-26: official pricing footnote keeps this legacy wire ID
# callable at the same Flash rates. Preserve the requested ID; never rewrite it.
# https://api-docs.deepseek.com/zh-cn/quick_start/pricing/
FLASH_WIRE_IDS = frozenset({"deepseek-flash", "deepseek-v4-flash"})
# Only code-owned literals may enter diagnostics; never exception/provider text.
_REFUSAL_REASONS = {
    "oversized": "RAW_SIZE", "fields": "PAYLOAD_SCHEMA", "policy": "MODEL_POLICY",
    "temperature": "TEMPERATURE", "parallel": "PARALLEL_POLICY",
    "messages": "MESSAGE_COUNT", "message": "MESSAGE_SCHEMA",
    "tools": "TOOL_SCHEMA", "tool": "TOOL_SCHEMA", "function": "TOOL_SCHEMA",
    "duplicate tools": "TOOL_NAMES", "choice": "TOOL_CHOICE",
    "format": "RESPONSE_FORMAT", "input bound": "INPUT_BOUND",
    "duplicate": "DUPLICATE_JSON_KEY", "nonfinite": "NONFINITE_JSON",
}


def _reject(code: str) -> None:
    raise httpx.TransportError(code) from None


def _constant(value: str) -> None:
    raise ValueError("nonfinite")


def _object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


def _schema(value: object, depth: int = 0) -> bool:
    if depth > 24:
        return False
    if type(value) is int:
        return -(2**63) <= value < 2**63
    if value is None or type(value) in (str, bool):
        return True
    if type(value) is list:
        return all(_schema(item, depth + 1) for item in value)
    if type(value) is dict:
        return all(type(key) is str and _schema(item, depth + 1) for key, item in value.items())
    return False


def _admit(request: httpx.Request, stage: ModelStage | None = None) -> tuple[httpx.Request, str, int, int]:
    url = request.url
    if (request.method != "POST" or url.scheme != "https" or url.host != "api.deepseek.com"
            or url.port not in (None, 443) or url.raw_path != b"/chat/completions" or url.userinfo):
        raise ModelRequestRejected(BudgetErrorCode.MODEL_REQUEST_REJECTED,
                                   "PILOT_REQUEST_REJECTED:HTTP_TARGET") from None
    try:
        raw = request.content
        if len(raw) > 64 * 1024:
            raise ValueError("oversized")
        body = json.loads(raw, object_pairs_hook=_object, parse_constant=_constant)
        allowed = {"model", "messages", "max_tokens", "stream", "thinking", "n", "temperature",
                   "tools", "tool_choice", "parallel_tool_calls", "response_format"}
        if type(body) is not dict or set(body) - allowed:
            raise ValueError("fields")
        policies = ((OUTPUT_TOKENS, {"type": "disabled"}), (4096, {"type": "enabled"}))
        if stage is not None:
            if type(stage) is not ModelStage or stage is not current_stage.get() or not stage.variant:
                raise ValueError("policy")
            policies = ((stage.limit, {"type": "enabled"}),)
            if stage.name != EXTRACT and body.get("response_format") == {"type": "json_object"}:
                raise ValueError("policy")
            if stage.name == EXTRACT and (
                body.get("response_format") != {"type": "json_object"}
                or any(k in body for k in ("tools", "tool_choice", "parallel_tool_calls"))
            ):
                raise ValueError("policy")
        if (body.get("model") not in FLASH_WIRE_IDS or body.get("stream") is not False
                or type(body.get("max_tokens")) is not int
                or (body["max_tokens"], body.get("thinking")) not in policies
                or type(body.get("n", 1)) is not int or body.get("n", 1) != 1):
            raise ValueError("policy")
        if ("temperature" in body and (type(body["temperature"]) not in (int, float)
                                      or body["temperature"] not in (0, 1))):
            raise ValueError("temperature")
        if "parallel_tool_calls" in body and body["parallel_tool_calls"] is not False:
            raise ValueError("parallel")
        messages = body.get("messages")
        if type(messages) is not list or not 1 <= len(messages) <= 32:
            raise ValueError("messages")
        roles = ("system", "user", "assistant")
        if body["thinking"]["type"] == "enabled":
            roles = ("system", "user")
        for message in messages:
            if (type(message) is not dict or set(message) != {"role", "content"}
                    or message["role"] not in roles
                    or type(message["content"]) is not str):
                raise ValueError("message")
        tools = body.get("tools", [])
        if type(tools) is not list or len(tools) > 8:
            raise ValueError("tools")
        names = []
        for tool in tools:
            if type(tool) is not dict or set(tool) != {"type", "function"} or tool["type"] != "function":
                raise ValueError("tool")
            function = tool["function"]
            if (type(function) is not dict or set(function) - {"name", "description", "parameters", "strict"}
                    or type(function.get("name")) is not str or not function["name"]
                    or type(function.get("description")) is not str
                    or type(function.get("parameters")) is not dict
                    or not _schema(function["parameters"])
                    or ("strict" in function and type(function["strict"]) is not bool)):
                raise ValueError("function")
            names.append(function["name"])
        if len(set(names)) != len(names):
            raise ValueError("duplicate tools")
        choice = body.get("tool_choice", "auto")
        if type(choice) is dict:
            if (set(choice) != {"type", "function"} or choice["type"] != "function"
                    or type(choice["function"]) is not dict or set(choice["function"]) != {"name"}
                    or len(names) != 1 or choice["function"]["name"] != names[0]):
                raise ValueError("choice")
            body["tool_choice"] = "required"
        elif choice not in ("auto", "none", "required"):
            raise ValueError("choice")
        if "response_format" in body and body["response_format"] not in ({"type": "text"}, {"type": "json_object"}):
            raise ValueError("format")
        canonical = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        # Frozen renderer: spaced JSON <=2B; role/normalization <=256/message;
        # fixed tool instructions and format headers <4096 bytes. No raw calls.
        input_bound = 2 * len(canonical) + 256 * (len(messages) + 1) + 4096
        if len(canonical) > 16384 or input_bound > INPUT_TOKENS:
            raise ValueError("input bound")
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, httpx.RequestNotRead) as error:
        reason = (_REFUSAL_REASONS.get(str(error), "MALFORMED_INPUT")
                  if type(error) is ValueError else "MALFORMED_INPUT")
        raise ModelRequestRejected(BudgetErrorCode.MODEL_REQUEST_REJECTED,
                                   "PILOT_REQUEST_REJECTED:" + reason) from None
    headers = [(key, value) for key, value in request.headers.raw if key.lower() != b"content-length"]
    normalized = httpx.Request(request.method, request.url, content=canonical,
                               headers=headers, extensions=request.extensions)
    return normalized, hashlib.sha256(canonical).hexdigest(), input_bound, body["max_tokens"]


def request_input_bound(request: httpx.Request) -> int:
    """Price the same final envelope that the dispatch guard independently checks."""
    return request_bounds(request)[0]


def request_bounds(request: httpx.Request, *, stage: ModelStage | None = None) -> tuple[int, int]:
    return _admit(request, stage)[2:]


def reasoning_tokens(usage: dict) -> int:
    """Reasoning is a subset of completion, never an extra charge."""
    details = usage.get("completion_tokens_details")
    if details is not None and type(details) is not dict:
        raise ValueError("usage details")
    values = [source["reasoning_tokens"] for source in (usage, details or {}) if "reasoning_tokens" in source]
    if any(type(n) is not int or not 0 <= n <= usage["completion_tokens"] or n != values[0] for n in values):
        raise ValueError("reasoning usage")
    return values[0] if values else 0


def reservation_microcny(input_bound: int, output_bound: int = OUTPUT_TOKENS) -> int:
    if type(output_bound) is not int or output_bound not in (OUTPUT_TOKENS, 4096, 6144):
        raise ValueError("Invalid output bound")
    if type(input_bound) is not int or not 1 <= input_bound <= INPUT_TOKENS:
        raise ValueError("Invalid input bound")
    return 2 * input_bound + 8 * output_bound


class CappedDeepSeekTransport(httpx.BaseTransport):
    """Gate every final HTTP dispatch; each instance owns a new trial ledger."""

    def __init__(self, inner_transport: httpx.BaseTransport, ledger_path: str | Path, *,
                 input_bound: int = INPUT_TOKENS, output_bound: int = OUTPUT_TOKENS,
                 stage: ModelStage | None = None):
        if stage is not None and (stage is not current_stage.get() or not stage.variant or output_bound != stage.limit):
            raise ValueError("Inconsistent model stage")
        if output_bound == 6144 and stage is None:
            raise ValueError("Missing extraction stage")
        self._stage = stage
        self._reserve = reservation_microcny(input_bound, output_bound)
        self._output_bound = output_bound
        self._input_bound = input_bound
        self._inner = inner_transport
        self._lock = threading.Lock()
        self._requests = self._settled = 0
        self._unknown = self._blocked = self._closed = False
        path = Path(ledger_path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._writer = path.open("x", encoding="utf-8")
            self._record("POLICY", max_requests=MAX_REQUESTS, reserve_microcny=self._reserve,
                         max_input_tokens=self._input_bound, max_output_tokens=self._output_bound)
        except OSError:
            if hasattr(self, "_writer"):
                self._writer.close()
            _reject("PILOT_LEDGER_UNAVAILABLE")

    def _record(self, event: str, **metadata) -> None:
        if self._stage:
            metadata.update(self._stage.audit())
        self._writer.write(json.dumps({"event": event, **metadata}, separators=(",", ":")) + "\n")
        self._writer.flush()
        os.fsync(self._writer.fileno())

    def summary(self) -> dict:
        """Return metadata only; settled cost is a conservative known subtotal."""
        return {"currency": "CNY", "requests": self._requests,
                "reserved_microcny": self._requests * self._reserve,
                "settled_microcny": self._settled, "unknown": self._unknown,
                "blocked": self._blocked, "max_requests": MAX_REQUESTS,
                "hard_limit_microcny": HARD_LIMIT_MICROCNY}

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if not self._lock.acquire(blocking=False):
            _reject("PILOT_REQUEST_IN_FLIGHT")
        try:
            if self._closed or self._blocked:
                _reject("PILOT_SPEND_BLOCKED")
            next_reserved_microcny = (self._requests + 1) * self._reserve
            if self._requests >= MAX_REQUESTS or next_reserved_microcny > HARD_LIMIT_MICROCNY:
                raise ModelRequestRejected(
                    BudgetErrorCode.MODEL_REQUEST_LIMIT_EXCEEDED, "PILOT_SPEND_LIMIT"
                ) from None
            try:
                request, digest, required, output = _admit(request, self._stage)
                if output != self._output_bound:
                    raise ModelRequestRejected(BudgetErrorCode.MODEL_REQUEST_REJECTED,
                                               "PILOT_REQUEST_REJECTED:MODEL_POLICY")
                if required > self._input_bound:
                    raise ModelRequestRejected(BudgetErrorCode.MODEL_REQUEST_REJECTED,
                                               "PILOT_REQUEST_REJECTED:INPUT_BOUND")
            except ModelRequestRejected as error:
                reason = str(error).removeprefix("PILOT_REQUEST_REJECTED:")
                if reason not in {*_REFUSAL_REASONS.values(), "HTTP_TARGET", "MALFORMED_INPUT"}:
                    reason = "MALFORMED_INPUT"
                try:
                    self._record("REJECTED_NOT_DISPATCHED", reason_code=reason)
                except OSError:
                    self._blocked = True
                    raise ModelRequestRejected(BudgetErrorCode.MODEL_REQUEST_REJECTED,
                                               "PILOT_REJECTION_AUDIT_UNAVAILABLE") from None
                raise
            self._requests += 1
            try:
                self._record("RESERVED", ordinal=self._requests, digest=digest,
                             reserve_microcny=self._reserve)
                response = self._inner.handle_request(request)
                try:
                    if not 200 <= response.status_code < 300:
                        raise ValueError("status")
                    if response.is_stream_consumed:
                        content = response.content
                        if len(content) > MAX_RESPONSE_BYTES:
                            raise ValueError("size")
                    else:
                        chunks, size = [], 0
                        for chunk in response.iter_bytes(chunk_size=16384):
                            size += len(chunk)
                            if size > MAX_RESPONSE_BYTES:
                                raise ValueError("size")
                            chunks.append(chunk)
                        content = b"".join(chunks)
                    data = json.loads(content, object_pairs_hook=_object, parse_constant=_constant)
                    usage = data.get("usage")
                    if data.get("model") not in FLASH_WIRE_IDS or type(usage) is not dict:
                        raise ValueError("usage")
                    incoming, outgoing = usage.get("prompt_tokens"), usage.get("completion_tokens")
                    if (type(incoming) is not int or not 0 <= incoming <= self._input_bound
                            or type(outgoing) is not int or not 0 <= outgoing <= self._output_bound):
                        raise ValueError("usage bounds")
                    if "total_tokens" in usage and (type(usage["total_tokens"]) is not int
                                                    or usage["total_tokens"] != incoming + outgoing):
                        raise ValueError("usage total")
                    reasoning = reasoning_tokens(usage)
                    cost = incoming * 2 + outgoing * 8
                    self._record("SETTLED", ordinal=self._requests, prompt_tokens=incoming,
                                 completion_tokens=outgoing, reasoning_tokens=reasoning, cost_microcny=cost)
                    self._settled += cost
                    headers = [(key, value) for key, value in response.headers.raw
                               if key.lower() not in (b"content-encoding", b"content-length")]
                    return httpx.Response(response.status_code, headers=headers,
                                          content=content, request=request, extensions=response.extensions)
                finally:
                    response.close()
            except BaseException as error:
                self._unknown = self._blocked = True
                try:
                    self._record("UNKNOWN", ordinal=self._requests)
                except OSError:
                    pass  # Memory remains blocked even when the disk can no longer record.
                if not isinstance(error, Exception):
                    raise
                _reject("PILOT_DISPATCH_UNKNOWN")
        finally:
            self._lock.release()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                try:
                    self._inner.close()
                finally:
                    self._writer.close()
