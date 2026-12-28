"""Offline wire-policy and exact settlement boundaries."""
import json
from pathlib import Path
import tempfile
import unittest

import httpx

from agent.evaluation.model_stage import EXTRACT, ModelStage
from agent.evaluation.trial_spend import SettledTrialTransport
from agent.runtime.architect_variant import ArchitectVariant
from agent.runtime.calls import ModelRequestRejected


class ExtractionSpend(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sent = []
        self.arm = ArchitectVariant.EXTRACTION
        self.scope = ModelStage(EXTRACT, self.arm)
        self.payload = dict(model="deepseek-flash", messages=[dict(role="user", content="计划")],
                            thinking=dict(type="enabled"), response_format=dict(type="json_object"),
                            max_tokens=6144, stream=False)
        size = len(json.dumps(self.payload, ensure_ascii=False, separators=(",", ":")).encode())
        self.bound = 2*size + 512 + 4096
        self.cost = 2*self.bound + 8*6144

    def client(self, limit, name="trial"):
        def provider(request):
            self.sent.append(request)
            return httpx.Response(200, json=dict(model="deepseek-flash", usage=dict(
                prompt_tokens=self.bound, completion_tokens=6144, reasoning_tokens=6144)))
        cap = SettledTrialTransport(httpx.MockTransport(provider), self.root / name,
                                    r8_limit_microcny=limit, expected_output=4096, architect_variant=self.arm)
        client = self.enterContext(httpx.Client(transport=cap))
        return cap, lambda payload: client.post("https://api.deepseek.com/chat/completions", json=payload)

    def test_no_extraction_wire_shape_for_other_stages(self):
        cap, post = self.client(200000)
        with self.assertRaises(ModelRequestRejected):
            ModelStage("edit", self.arm).wrap(post)(dict(self.payload, max_tokens=4096))
        self.assertEqual(cap.summary()["requests"], 0)

    def test_price_exact_and_one_short(self):
        for delta in (-1, 0):
            cap, post = self.client(self.cost+delta, str(delta))
            send = self.scope.wrap(post)
            if not delta:
                self.assertEqual(send(self.payload).status_code, 200)
            with self.assertRaises(ModelRequestRejected):
                send(self.payload)
            self.assertEqual(cap.summary()["known_microcny"], self.cost if not delta else 0)
            self.assertEqual(cap.summary()["held_microcny"], 0)
        self.assertEqual(len(self.sent), 1)

    def test_mismatch_before_reservation_and_scope_reset(self):
        cap, post = self.client(200000)
        for stage in ("research", "edit", "check_research_step", "conduct_research", "plan_next_step"):
            with self.assertRaises(ModelRequestRejected):
                ModelStage(stage, self.arm).wrap(post)(self.payload)
        with self.assertRaises(ModelRequestRejected):
            ModelStage(EXTRACT, ArchitectVariant.PLAN).wrap(post)(self.payload)
        for change in (dict(tools=[]), dict(max_tokens=4096), dict(thinking=dict(type="disabled")),
                       dict(response_format=dict(type="text")), dict(max_tokens=6144.0)):
            with self.assertRaises(ModelRequestRejected):
                self.scope.wrap(post)({**self.payload, **change})
        with self.assertRaises(ModelRequestRejected):
            post(self.payload)
        self.assertFalse(self.sent)
        self.assertEqual(cap.summary()["upper_microcny"], 0)
        self.assertFalse(cap.summary()["unknown"])
