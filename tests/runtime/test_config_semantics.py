import json
import tempfile
import unittest
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path

from agent.config import ModelSettings
from agent.runtime import semantic_config_digest
from agent.runtime.semantics import SEMANTIC_CONFIG_SCHEMA_VERSION
from tests.runtime._config_support import (
    RunConfigTestCase,
    model_settings,
)


class SemanticConfigDigestTests(RunConfigTestCase):
    def test_r8_v7_arm_identities(self):
        from agent.evaluation.r8_controls import ARMS, arm_config, start_reserve
        from agent.runtime import RunConfig
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "src"
            workspace.mkdir()
            model = ModelSettings("deepseek", "deepseek-v4-flash", "https://api.deepseek.com", None)
            base = RunConfig(workspace, root / "runtime", model, 2048, (), timeout_seconds=1100, max_steps=100)
            configs = [arm_config(base, arm) for arm in ARMS]
            digests = list(map(semantic_config_digest, configs))
            self.assertEqual(digests[:11], [
                "948b5b801dfecc29209c2e2be63e833676dd701b2cf306f92f51e41548dcb4b5",
                "28a9c9d015ef13b484059e59ca691bbfee4901f9a2fcc1e1484df41317148d6b",
                "906d346a6b024490e859b2764b5b74cb0511c285fb190d10c5da8c986a73155f",
                "ec478d887c3f9ac8970eb85797e6bf28938652d36f4d0d91e9a66495404a4bb3",
                "083ea5cb7eab383b3b5daa28bf57ff14f02c1106e6da9ee0890144da06a6e237",
                "32d18b03d6d3057fc7398afe4dfbbf572db4e6f6339250664d1d949c449fe741",
                "b0c22b8bdd09552db6b12d6e22c7845a811faf5ea5196ba900ffb1e61c6378bf",
                "414cefb2f520445d2716af813ee7d912af6c733523a921d6d075e8573cc55ae4",
                "4d94394de4d658866fadbc5cabc345d19127d61619924cfc728013afd6b447f0",
                "47f5399fce8b00f4a8e212a3a7a622f55aa46d0088e54253388b71f94496e875",
                "90b421177cb1732c7d6112c23eb93f92c14d8cc91a4b5dbb026d5dee6a6fedbf",
            ])
            self.assertEqual(configs[11], replace(configs[0], research_round_limit=2, compact_exchanges=True))
            self.assertNotEqual(digests[11], semantic_config_digest(replace(configs[0], research_round_limit=2)))
            self.assertEqual(len(set(digests)), len(ARMS))
            for override in (dict(research_round_limit=1), dict(thinking_mode="enabled"),
                             dict(model_max_output_tokens=4096), dict(compact_exchanges=1)):
                with self.assertRaises(ValueError):
                    replace(configs[11], **override)
            for config in configs[7:11]:
                self.assertEqual(replace(config, architect_variant=None), configs[6])
            self.assertEqual(start_reserve("C10"), 147456)
            for override in (dict(model_max_output_tokens=6144), dict(thinking_mode="disabled"),
                             dict(format_retry_limit=1), dict(local_retry_limit=1), dict(architect_variant="C10")):
                with self.assertRaises(ValueError):
                    replace(configs[10], **override)

    def test_opt_in_graph_policies_are_bound_to_resume_identity(self):
        from agent.verification import RepairPolicy
        with tempfile.TemporaryDirectory() as directory:
            config = self.make_config(Path(directory))
            # Captured before observation masking and local retries entered v7.
            self.assertEqual(semantic_config_digest(config),
                             "a46a98fdac455c473936eeef26b1b5bf44b5873a37256042833f26f071f4c2ba")
            for field, invalid in (("thinking_mode", ("auto", "", True, None, 1)),
                                   ("last_n_observations", (True, -1, 1.5, "1")),
                                   ("format_retry_limit", (True, False, -1, 2, 1.0, None)),
                                   ("local_retry_limit", (True, -1, 3, 1.5, None))):
                for value in invalid:
                    with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                        replace(config, **{field: value})
            variants = [config, replace(config, thinking_mode="enabled"),
                        replace(config, format_retry_limit=1), *(replace(config, last_n_observations=n) for n in (0, 1, 2)),
                        *(replace(config, local_retry_limit=n) for n in (1, 2)),
                        *(replace(config, research_round_limit=n) for n in range(1, 5)),
                        replace(config, repair_policy=RepairPolicy.BOUNDED_F2P_FEEDBACK)]
            self.assertEqual(len({semantic_config_digest(c) for c in variants}), len(variants))
            for invalid in (True, 0, 5, 1.5):
                with self.assertRaises(ValueError):
                    replace(config, research_round_limit=invalid)
            with self.assertRaises(ValueError):
                replace(config, repair_policy="untrusted")

    def test_graph_runtimes_inherit_config_and_reject_unhashed_overrides(self):
        from agent.architect.runtime import default_architect_runtime
        from agent.developer.runtime import (
            DEFAULT_MAX_RESEARCH_TURNS,
            default_developer_runtime,
        )
        from agent.runtime.graph_policy import bind_graph_runtimes

        with tempfile.TemporaryDirectory() as directory:
            base = self.make_config(Path(directory))
            a, d = default_architect_runtime(), default_developer_runtime()
            self.assertEqual(DEFAULT_MAX_RESEARCH_TURNS, 6)
            self.assertEqual(d.max_research_turns, DEFAULT_MAX_RESEARCH_TURNS)
            self.assertEqual(bind_graph_runtimes(base, a, d), (a, d))
            native, _ = bind_graph_runtimes(base, a, d, default_rounds=1)
            self.assertEqual(native.research_round_limit, 1)
            config = replace(base, last_n_observations=0, local_retry_limit=1,
                             research_round_limit=3)
            architect, developer = bind_graph_runtimes(config, a, d, default_rounds=1)
            self.assertEqual(architect, replace(a, last_n_observations=0, research_round_limit=3))
            self.assertEqual(developer, replace(d, local_retry_limit=1, last_n_observations=0))
            for left, right in (
                (replace(a, last_n_observations=1), d),
                (a, replace(d, last_n_observations=1)),
                (replace(a, research_round_limit=2), d),
                (a, replace(d, format_retry_limit=1)),
                (a, replace(d, format_retry_limit=True)),
                (a, replace(d, local_retry_limit=2)),
                (a, replace(d, local_retry_limit=True)),
                (a, replace(d, max_research_turns=None)),
                (a, replace(d, max_research_turns=0)),
                (a, replace(d, max_research_turns=4)),
                (a, replace(d, max_research_turns=DEFAULT_MAX_RESEARCH_TURNS - 1)),
                (a, replace(d, max_research_turns=DEFAULT_MAX_RESEARCH_TURNS + 1)),
                (a, replace(d, max_research_turns=True)),
                (a, replace(d, max_research_turns=float(DEFAULT_MAX_RESEARCH_TURNS))),
            ):
                with self.subTest(left=left, right=right), self.assertRaises(ValueError):
                    bind_graph_runtimes(config, left, right)
            self.assertEqual(
                semantic_config_digest(base),
                "a46a98fdac455c473936eeef26b1b5bf44b5873a37256042833f26f071f4c2ba",
            )

    def test_digest_schema_version_is_bumped_for_workspace_policy_semantics(self) -> None:
        self.assertEqual(SEMANTIC_CONFIG_SCHEMA_VERSION, 7)

    def test_digest_excludes_paths_and_api_key(self) -> None:
        with (
            tempfile.TemporaryDirectory() as first_directory,
            tempfile.TemporaryDirectory() as second_directory,
        ):
            first = self.make_config(Path(first_directory))
            rotated_key = replace(first, model=model_settings("rotated-secret"))
            moved_roots = self.make_config(Path(second_directory))

            self.assertEqual(
                semantic_config_digest(first),
                semantic_config_digest(rotated_key),
            )
            self.assertEqual(
                semantic_config_digest(first),
                semantic_config_digest(moved_roots),
            )
            self.assertNotIn(
                "secret-one", repr(semantic_config_digest(first))
            )
            serialized = json.dumps(
                asdict(first),
                default=str,
            )
            self.assertNotIn("secret-one", serialized)

    def test_digest_canonicalizes_equivalent_numeric_and_url_spelling(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = self.make_config(Path(directory))
            equivalent = replace(
                config,
                model=replace(
                    config.model,
                    base_url="https://API.DEEPSEEK.COM:443/",
                ),
                timeout_seconds=900,
                max_cost_usd=Decimal("2.5000"),
            )

            self.assertEqual(
                semantic_config_digest(config),
                semantic_config_digest(equivalent),
            )

    def test_every_semantic_change_changes_digest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self.make_config(root)
            assert config.pricing is not None
            changed_specs = tuple(reversed(config.verification_specs))
            first_spec = config.verification_specs[0]
            second_spec = config.verification_specs[1]
            changes = {
                "provider": replace(
                    config,
                    model=ModelSettings(
                        "anthropic", "claude-sonnet-4-6", None, None
                    ),
                ),
                "model": replace(
                    config, model=replace(config.model, model="other")
                ),
                "endpoint": replace(
                    config,
                    model=replace(
                        config.model,
                        base_url="https://api.deepseek.com/v2",
                    ),
                ),
                "output_limit": replace(
                    config, model_max_output_tokens=8192
                ),
                "verification_order": replace(
                    config, verification_specs=changed_specs
                ),
                "verification_name": replace(
                    config,
                    verification_specs=(
                        replace(first_spec, name="renamed"),
                        second_spec,
                    ),
                ),
                "verification_argv": replace(
                    config,
                    verification_specs=(
                        replace(first_spec, argv=("python", "-V")),
                        second_spec,
                    ),
                ),
                "verification_cwd": replace(
                    config,
                    verification_specs=(
                        replace(first_spec, cwd="src"),
                        second_spec,
                    ),
                ),
                "verification_timeout": replace(
                    config,
                    verification_specs=(
                        replace(first_spec, timeout_seconds=31),
                        second_spec,
                    ),
                ),
                "verification_output_limit": replace(
                    config,
                    verification_specs=(
                        replace(first_spec, max_output_bytes=4097),
                        second_spec,
                    ),
                ),
                "verification_report_path": replace(
                    config,
                    verification_specs=(
                        replace(
                            first_spec,
                            argv=("python", "-m", "pytest", "--junitxml=report.xml"),
                            report_path="report.xml",
                        ),
                        second_spec,
                    ),
                ),
                "verification_allowed_failures": replace(
                    config,
                    verification_specs=(
                        replace(
                            first_spec,
                            allowed_failure_case_ids=("legacy",),
                        ),
                        second_spec,
                    ),
                ),
                "run_timeout": replace(config, timeout_seconds=901),
                "model_request_timeout": replace(
                    config, model_request_timeout_seconds=46
                ),
                "max_steps": replace(config, max_steps=41),
                "max_cost": replace(
                    config, max_cost_usd=Decimal("2.51")
                ),
                "pricing_source": replace(
                    config,
                    pricing=replace(config.pricing, source="new-source"),
                ),
                "input_pricing": replace(
                    config,
                    pricing=replace(
                        config.pricing,
                        input_cost_per_million_tokens=Decimal("0.26"),
                    ),
                ),
                "output_pricing": replace(
                    config,
                    pricing=replace(
                        config.pricing,
                        output_cost_per_million_tokens=Decimal("0.51"),
                    ),
                ),
                "pricing_presence": replace(config, pricing=None),
                "repair_scope": replace(
                    config,
                    repair_scope_policy="committed_plan_files",
                ),
            }
            original = semantic_config_digest(config)

            for field, changed in changes.items():
                with self.subTest(field=field):
                    self.assertNotEqual(
                        semantic_config_digest(changed), original
                    )


if __name__ == "__main__":
    unittest.main()
