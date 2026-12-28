import unittest
from decimal import Decimal

from langchain_core.messages import AIMessage

import httpx
import openai
from langchain_deepseek import ChatDeepSeek
from openai.types.chat import ChatCompletion
from openai.types.completion_usage import CompletionUsage

from agent.runtime.calls import invoke_model
from agent.runtime import (
    BudgetErrorCode,
    TokenPricing,
    UsageStatus,
    capture_model_result,
    capture_model_exception,
    measure_usage,
)


class ModelUsageTests(unittest.TestCase):
    def test_sdk_length_error_accounts_only_consistent_usage(self):
        pricing = TokenPricing(Decimal("2"), Decimal("8"), "fixture")
        for counts, expected in [
            ((2042, 4096, 6138), 36852), ((2042, 4096, 1), None), ((1, False, 1), None), (None, None),
        ]:
            with self.subTest(counts=counts):
                usage = None if counts is None else CompletionUsage.model_construct(
                    prompt_tokens=counts[0], completion_tokens=counts[1], total_tokens=counts[2])

                def call():
                    raise openai.LengthFinishReasonError(completion=ChatCompletion.model_construct(usage=usage))

                result = invoke_model(pricing, call)
                self.assertEqual(result.error_code, BudgetErrorCode.MODEL_OUTPUT_TRUNCATED)
                self.assertIsNone(result.value)
                self.assertEqual(result.usage.cost_microusd, expected)
                if expected is None:
                    self.assertNotEqual(result.usage.status, UsageStatus.KNOWN)

    def test_length_error_with_inconsistent_reasoning_is_unpriced(self):
        usage = CompletionUsage(prompt_tokens=1, completion_tokens=3, total_tokens=4,
                                completion_tokens_details={"reasoning_tokens": 4})

        def call():
            raise openai.LengthFinishReasonError(completion=ChatCompletion.model_construct(usage=usage))

        result = invoke_model(TokenPricing(Decimal("2"), Decimal("8"), "fixture"), call)
        self.assertIsNone(result.usage.cost_microusd)
        self.assertEqual(result.usage.status, UsageStatus.UNKNOWN)

    def test_deepseek_returned_usage_must_agree_before_pricing(self):
        pricing = TokenPricing(Decimal("2"), Decimal("8"), "fixture")
        valid = dict(prompt_tokens=2, completion_tokens=3, total_tokens=5,
                     completion_tokens_details={"reasoning_tokens": 2})
        for usage, expected in [
            (dict(prompt_tokens=2, total_tokens=2), None),
            (dict(valid, reasoning_tokens=4), None),
            (dict(valid, reasoning_tokens=1), None),
            (dict(valid, reasoning_tokens=2), 28),
            (dict(prompt_tokens=2, completion_tokens=0, total_tokens=2), 4),
        ]:
            def handler(request):
                return httpx.Response(200, json={
                    "id": "fixture", "model": "deepseek-v4-flash", "object": "chat.completion", "created": 1,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "partial"},
                                 "finish_reason": "length"}], "usage": usage})

            with self.subTest(usage=usage), httpx.Client(transport=httpx.MockTransport(handler)) as client:
                model = ChatDeepSeek(model="deepseek-v4-flash", api_key="fixture", max_retries=0,
                                     http_client=client, base_url="https://fixture.invalid")
                result = invoke_model(pricing, lambda: model.invoke("test"))
                self.assertEqual(result.error_code, BudgetErrorCode.MODEL_OUTPUT_TRUNCATED)
                self.assertEqual(result.usage.cost_microusd, expected)
                if expected is None:
                    self.assertNotEqual(result.usage.status, UsageStatus.KNOWN)

    def test_transport_failure_keeps_usage_unknown(self) -> None:
        result = capture_model_exception(BudgetErrorCode.MODEL_TRANSPORT_ERROR)

        self.assertEqual(result.error_code, BudgetErrorCode.MODEL_TRANSPORT_ERROR)
        self.assertEqual(result.usage.status, UsageStatus.UNKNOWN)
        self.assertIsNone(result.usage.cost_microusd)
    def test_captures_raw_usage_before_parser_without_raw_content(self) -> None:
        message = AIMessage(
            content="secret raw response",
            usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        )
        pricing = TokenPricing(Decimal("2"), Decimal("4"), "fixed")

        result = capture_model_result({"parsed": True}, message, pricing)

        self.assertEqual(result.value, {"parsed": True})
        self.assertEqual(result.usage.status, UsageStatus.KNOWN)
        self.assertEqual(result.usage.cost_microusd, 40)
        self.assertEqual(result.usage.cost_source, "configured_estimate")
        self.assertNotIn("secret raw response", repr(result))

    def test_partial_and_missing_usage_are_never_coerced_to_zero(self) -> None:
        partial = measure_usage(
            AIMessage.model_construct(
                content="", usage_metadata={"input_tokens": 3}
            ),
            None,
        )
        unknown = measure_usage(AIMessage(content=""), None)

        self.assertEqual(partial.status, UsageStatus.PARTIAL)
        self.assertIsNone(partial.output_tokens)
        self.assertIsNone(partial.cost_microusd)
        self.assertEqual(unknown.status, UsageStatus.UNKNOWN)
        self.assertIsNone(unknown.input_tokens)
        self.assertIsNone(unknown.cost_microusd)


if __name__ == "__main__":
    unittest.main()
