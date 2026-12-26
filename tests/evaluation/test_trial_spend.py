"""New cohort allowance; old non-refundable trial policy stays unchanged."""
import json
from pathlib import Path
import tempfile
import unittest
import httpx
from agent.runtime.calls import ModelRequestRejected


def body():
    return {"model": "deepseek-flash", "messages": [{"role": "user", "content": "Inspect the repository"}],
            "max_tokens": 2048, "stream": False, "thinking": {"type": "disabled"}}


class TrialSpendTests(unittest.TestCase):
    def test_capped_transport_enforces_cumulative_non_refundable_reservation(self):
        from agent.evaluation.pilot_spend import CappedDeepSeekTransport

        url = "https://api.deepseek.com/chat/completions"
        for mode, output, admitted in (("enabled", 4096, 7), ("disabled", 2048, 8)):
            with self.subTest(output=output), tempfile.TemporaryDirectory() as directory:
                sent = []

                def provider(request):
                    sent.append(request)
                    return httpx.Response(200, json={"model": "deepseek-flash", "usage": {
                        "prompt_tokens": 49152, "completion_tokens": output,
                    }})

                cap = CappedDeepSeekTransport(httpx.MockTransport(provider), Path(directory) / "ledger",
                                             output_bound=output)
                payload = dict(body(), thinking={"type": mode}, max_tokens=output)
                with httpx.Client(transport=cap) as client:
                    for _ in range(admitted):
                        self.assertEqual(client.post(url, json=payload).status_code, 200)
                    before = cap.summary()
                    with self.assertRaisesRegex(ModelRequestRejected, "^PILOT_SPEND_LIMIT$") as caught:
                        client.post(url, json=payload)
                    self.assertEqual(caught.exception.error_code.value, "model_request_limit_exceeded")
                    self.assertEqual(cap.summary(), before)

                self.assertEqual(len(sent), admitted)
                self.assertEqual(before["requests"], admitted)
                self.assertEqual(before["hard_limit_microcny"], 1_000_000)
                self.assertEqual(before["reserved_microcny"], 917_504)
                self.assertEqual(before["settled_microcny"], 917_504)
                self.assertFalse(before["unknown"])

    def test_capped_transport_rejects_unfolded_thinking_history_before_dispatch(self):
        from agent.evaluation.pilot_spend import CappedDeepSeekTransport

        sent = []

        def provider(request):
            sent.append(request)
            return httpx.Response(200, json={"model": "deepseek-flash",
                "usage": {"prompt_tokens": 10, "completion_tokens": 10}})

        tools = [{"type": "function", "function": {"name": "inspect", "description": "Inspect",
                                                   "parameters": {"type": "object"}}}]
        with tempfile.TemporaryDirectory() as directory:
            cap = CappedDeepSeekTransport(httpx.MockTransport(provider), Path(directory) / "ledger",
                                         output_bound=4096)
            before = cap.summary()
            with httpx.Client(transport=cap) as client:
                for wire_tools in ({"tools": tools}, {}):
                    for role in ("assistant", "tool"):
                        with self.subTest(role=role, tools=bool(wire_tools)):
                            payload = dict(body(), thinking={"type": "enabled"}, max_tokens=4096, **wire_tools)
                            payload["messages"].extend([{"role": role, "content": "Old reply"},
                                                        {"role": "user", "content": "Continue"}])
                            with self.assertRaisesRegex(ModelRequestRejected, "PILOT_REQUEST_REJECTED:MESSAGE_SCHEMA"):
                                client.post("https://api.deepseek.com/chat/completions", json=payload)
            self.assertEqual(sent, [])
            self.assertEqual(cap.summary(), before)

    def test_r8_exact_reservation_and_one_microcny_shortfall(self):
        for mode, output in (("disabled", 2048), ("enabled", 4096)):
            with self.subTest(mode=mode):
                self.check_reserve(dict(body(), max_tokens=output, thinking={"type": mode}), output)

    def check_reserve(self, payload, output):
        from agent.evaluation.trial_spend import SettledTrialTransport
        payload["messages"][0]["content"] = "测量" * 80
        size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
        bound = 2 * size + 256 * 2 + 4096
        reserve = 2 * bound + 8 * output
        for delta in (0, -1):
            calls = []
            def provider(request):
                calls.append(request)
                return httpx.Response(200, json={"model":"deepseek-flash",
                    "usage":{"prompt_tokens":bound, "completion_tokens":output}})
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "trial"
                cap = SettledTrialTransport(httpx.MockTransport(provider), root, r8_limit_microcny=reserve+delta)
                with httpx.Client(transport=cap) as client:
                    if not delta:
                        client.post("https://api.deepseek.com/chat/completions", json=payload)
                    with self.assertRaises(ModelRequestRejected):
                        client.post("https://api.deepseek.com/chat/completions", json=payload)
                self.assertEqual(len(calls), 1 + delta)
                self.assertEqual(cap.summary()["upper_microcny"], reserve if not delta else 0)
                self.assertFalse(cap.summary()["unknown"])

    def test_r8_max_envelope_and_small_followup_share_one_hard_cap(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        data = body()
        data["messages"] = [dict(role="user", content="") for _ in range(32)]
        size = len(json.dumps(data, separators=(",", ":")).encode())
        data["messages"][0]["content"] = "x" * (16384 - size)
        def provider(request):
            count = 45312 if len(request.content) == 16384 else 100
            return httpx.Response(200, json={"model": "deepseek-flash",
                "usage": {"prompt_tokens": count, "completion_tokens": 2048}})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "trial"
            for invalid in (0, True, 200001):
                with self.assertRaises(ValueError):
                    SettledTrialTransport(httpx.MockTransport(provider), root, r8_limit_microcny=invalid)
            cap = SettledTrialTransport(httpx.MockTransport(provider), root, r8_limit_microcny=200000)
            with httpx.Client(transport=cap) as client:
                url = "https://api.deepseek.com/chat/completions"
                client.post(url, json=data)
                self.assertEqual(cap.summary()["known_microcny"], 107008)
                with self.assertRaises(ModelRequestRejected):
                    client.post(url, json=data)
                client.post(url, json=body())
            self.assertEqual(cap.summary()["upper_microcny"], 123592)
            self.assertEqual(cap.summary()["requests"], 2)

    def test_reasoning_is_included_in_completion_cost(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        usage = dict(prompt_tokens=100, completion_tokens=4000, reasoning_tokens=3500)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "trial"
            provider = httpx.MockTransport(lambda _: httpx.Response(200, json=dict(model="deepseek-flash", usage=usage)))
            cap = SettledTrialTransport(provider, root, r8_limit_microcny=200000)
            with httpx.Client(transport=cap) as client:
                payload = dict(body(), max_tokens=4096, thinking={"type": "enabled"})
                for _ in range(5):
                    client.post("https://api.deepseek.com/chat/completions", json=payload)
                with self.assertRaises(ModelRequestRejected):
                    client.post("https://api.deepseek.com/chat/completions", json=payload)
            self.assertEqual(cap.summary()["upper_microcny"], 5 * 32200)
            self.assertEqual(cap.summary()["requests"], 5)
            receipt = json.loads((root / "request-001.jsonl").read_bytes().splitlines()[-1])
            self.assertEqual(receipt["reasoning_tokens"], 3500)

    def test_inconsistent_reasoning_stops_dispatch(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        for counts in (dict(reasoning_tokens=1), dict(completion_tokens=1, reasoning_tokens=2),
                       dict(completion_tokens=1, completion_tokens_details={"reasoning_tokens": 2})):
            def provider(request):
                return httpx.Response(200, json=dict(model="deepseek-flash", usage=dict(prompt_tokens=1, **counts)))
            with tempfile.TemporaryDirectory() as directory:
                cap = SettledTrialTransport(httpx.MockTransport(provider), Path(directory)/"trial",
                                            r8_limit_microcny=200000)
                with httpx.Client(transport=cap) as client:
                    for _ in range(2):
                        with self.assertRaises(httpx.TransportError):
                            client.post("https://api.deepseek.com/chat/completions", json=body())
                self.assertTrue(cap.summary()["unknown"])
                self.assertEqual(cap.summary()["requests"], 1)
                self.assertGreater(cap.summary()["held_microcny"], 0)

    def test_r8_over_bound_is_unknown_and_never_releases_hold(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        size = len(json.dumps(body(), separators=(",", ":")).encode())
        bound = 2 * size + 512 + 4096
        calls = []
        def provider(request):
            calls.append(request)
            return httpx.Response(200, json={"model":"deepseek-flash",
                "usage":{"prompt_tokens":bound + 1, "completion_tokens":0}})
        with tempfile.TemporaryDirectory() as directory:
            cap = SettledTrialTransport(httpx.MockTransport(provider), Path(directory)/"trial",
                                        r8_limit_microcny=100000)
            with httpx.Client(transport=cap) as client:
                url = "https://api.deepseek.com/chat/completions"
                with self.assertRaises(httpx.TransportError):
                    client.post(url, json=body())
                blocked = cap.summary()
                with self.assertRaisesRegex(httpx.TransportError, "TRIAL_UNKNOWN_STOP"):
                    client.post(url, json=body())
                self.assertEqual(cap.summary(), blocked)
            self.assertEqual(len(calls), 1)
            self.assertTrue(cap.summary()["unknown"])
            self.assertEqual(cap.summary()["held_microcny"], 2 * bound + 8 * 2048)
            self.assertEqual(cap.summary()["known_microcny"], 0)


    def test_twenty_known_settlements_fit_two_tenths_without_reusing_old_policy(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        calls = []
        def provider(request):
            calls.append(request)
            return httpx.Response(200, json={"model": "deepseek-flash", "usage": {"prompt_tokens": 100, "completion_tokens": 50}})
        with tempfile.TemporaryDirectory() as directory:
            cap = SettledTrialTransport(httpx.MockTransport(provider), Path(directory)/"trial")
            with httpx.Client(transport=cap) as client:
                for _ in range(20): client.post("https://api.deepseek.com/chat/completions", json=body())
                with self.assertRaises(ModelRequestRejected):
                    client.post("https://api.deepseek.com/chat/completions", json=body())
            self.assertEqual(len(calls), 20)
            self.assertEqual(cap.summary()["known_microcny"], 12000)
            self.assertFalse(cap.summary()["unknown"])
            self.assertLessEqual(cap.summary()["upper_microcny"], 200000)

    def test_full_usage_rejects_next_dispatch_before_spending_above_trial_limit(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        calls = []
        def provider(request):
            calls.append(request)
            return httpx.Response(200, json={"model": "deepseek-flash", "usage": {"prompt_tokens": 49152, "completion_tokens": 2048}})
        with tempfile.TemporaryDirectory() as directory:
            cap = SettledTrialTransport(httpx.MockTransport(provider), Path(directory)/"trial")
            with httpx.Client(transport=cap) as client:
                client.post("https://api.deepseek.com/chat/completions", json=body())
                with self.assertRaises(ModelRequestRejected):
                    client.post("https://api.deepseek.com/chat/completions", json=body())
            self.assertEqual(len(calls), 1)
            self.assertEqual(cap.summary()["upper_microcny"], 114688)
            self.assertFalse(cap.summary()["unknown"])

    def test_missing_usage_retains_reservation_and_stops_next_request(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        calls = []
        def provider(request):
            calls.append(request)
            return httpx.Response(200, json={"model": "deepseek-flash"})
        with tempfile.TemporaryDirectory() as directory:
            cap = SettledTrialTransport(httpx.MockTransport(provider), Path(directory)/"trial")
            with httpx.Client(transport=cap) as client:
                for _ in range(2):
                    with self.assertRaises(httpx.TransportError):
                        client.post("https://api.deepseek.com/chat/completions", json=body())
            self.assertEqual(len(calls), 1)
            self.assertEqual(cap.summary()["requests"], 1)
            self.assertEqual(cap.summary()["held_microcny"], 114688)
            self.assertTrue(cap.summary()["unknown"])

    def test_invalid_envelope_and_once_only_directory_do_not_dispatch(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"trial"
            cap = SettledTrialTransport(httpx.MockTransport(lambda _: self.fail("No dispatch")), path)
            with httpx.Client(transport=cap) as client:
                with self.assertRaises(ModelRequestRejected):
                    client.post("https://api.deepseek.com/chat/completions", json={**body(), "stream": True})
            self.assertFalse(cap.summary()["unknown"])
            self.assertEqual(cap.summary()["upper_microcny"], 0)
            with self.assertRaises(FileExistsError):
                SettledTrialTransport(httpx.MockTransport(lambda _: self.fail("No dispatch")), path)

    def test_concurrent_call_is_known_zero_and_does_not_close_owner_transport(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        from agent.evaluation.trial_spend import SettledTrialTransport
        entered, release = threading.Event(), threading.Event()
        def provider(request):
            entered.set()
            self.assertTrue(release.wait(10))
            return httpx.Response(200, json={"model": "deepseek-flash", "usage": {"prompt_tokens": 100, "completion_tokens": 50}})
        with tempfile.TemporaryDirectory() as directory:
            cap = SettledTrialTransport(httpx.MockTransport(provider), Path(directory)/"trial")
            with httpx.Client(transport=cap) as client, ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(client.post, "https://api.deepseek.com/chat/completions", json=body())
                try:
                    self.assertTrue(entered.wait(10))
                    with self.assertRaises(ModelRequestRejected):
                        client.post("https://api.deepseek.com/chat/completions", json=body())
                finally:
                    release.set()
                self.assertEqual(first.result().status_code, 200)
                self.assertEqual(client.post("https://api.deepseek.com/chat/completions", json=body()).status_code, 200)
            self.assertEqual(cap.summary()["requests"], 2)
            self.assertFalse(cap.summary()["unknown"])

    def test_unwritable_request_journal_stops_without_any_dispatch(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"trial"
            cap = SettledTrialTransport(httpx.MockTransport(lambda _: self.fail("No dispatch")), path)
            (path/"request-001.jsonl").mkdir()
            with httpx.Client(transport=cap) as client:
                with self.assertRaises(httpx.TransportError):
                    client.post("https://api.deepseek.com/chat/completions", json=body())
                with self.assertRaises(httpx.TransportError):
                    client.post("https://api.deepseek.com/chat/completions", json=body())
            self.assertTrue(cap.summary()["unknown"])
            self.assertEqual(cap.summary()["requests"], 0)

    def test_provider_cannot_forge_known_zero_after_dispatch(self):
        from agent.evaluation.trial_spend import SettledTrialTransport
        from agent.runtime.budget import BudgetErrorCode
        sent = []
        def provider(request):
            sent.append(request)
            raise ModelRequestRejected(BudgetErrorCode.MODEL_REQUEST_REJECTED, "untrusted rejection")
        with tempfile.TemporaryDirectory() as directory:
            cap = SettledTrialTransport(httpx.MockTransport(provider), Path(directory)/"trial")
            with httpx.Client(transport=cap) as client:
                for _ in range(2):
                    with self.assertRaises(httpx.TransportError):
                        client.post("https://api.deepseek.com/chat/completions", json=body())
            self.assertEqual(len(sent), 1)
            self.assertTrue(cap.summary()["unknown"])
            self.assertEqual(cap.summary()["held_microcny"], 114688)

    def test_settlement_audit_failure_cannot_release_reserved_allowance(self):
        import os
        from unittest.mock import patch
        from agent.evaluation.trial_spend import SettledTrialTransport
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"trial"
            cap = SettledTrialTransport(httpx.MockTransport(lambda _: httpx.Response(200, json={
                "model": "deepseek-flash", "usage": {"prompt_tokens": 100, "completion_tokens": 50}})), path)
            original = os.fsync
            def disk_failure(fd):
                if '"event":"SETTLED"' in (path/'trial.jsonl').read_text():
                    raise OSError("Injected audit disk failure")
                return original(fd)
            with httpx.Client(transport=cap) as client, patch('os.fsync', side_effect=disk_failure):
                with self.assertRaises(OSError):
                    client.post("https://api.deepseek.com/chat/completions", json=body())
                with self.assertRaises(httpx.TransportError):
                    client.post("https://api.deepseek.com/chat/completions", json=body())
            self.assertTrue(cap.summary()["unknown"])
            self.assertEqual(cap.summary()["known_microcny"], 0)
            self.assertEqual(cap.summary()["held_microcny"], 114688)


if __name__ == "__main__": unittest.main()
