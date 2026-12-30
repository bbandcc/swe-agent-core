"""R8 offline controls and explicitly gated native dispatch.

Use --dry-run or --fake-model without financial inputs. A paid invocation
requires --real --confirm-real, a fresh absolute --cohort-dir outside this
checkout, --budget-cny, --env-file (DEEPSEEK_API_KEY), and two trusted JSON
receipts. --price-snapshot requires date (China YYYY-MM-DD), source
https://api-docs.deepseek.com/zh-cn/quick_start/pricing/, currency CNY,
model deepseek-v4-flash, cache_hit 0.04, cache_miss 2, output 8 (peak CNY
per million tokens), and balance_cny. --ci-receipt requires an
EXACT_PUBLIC_PUSH_AND_CI_RECEIPT for the clean private_source_sha, with
public_commit_sha, target https://github.com/bbandcc/swe-agent-core, ci_run_id,
ci_status completed, ci_conclusion, ubuntu_conclusion and windows_conclusion
all success. Both receipts must be independently verified by the operator.
For --cohort main16 use C0, --batch B1 through B4, the SAME external
--ledger-dir for all four batches, and --global-budget-cny (e.g. 2.40
with --budget-cny 0.80). Each batch needs its own fresh --cohort-dir.
"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.config import ModelSettings
from agent.evaluation.native_graph import NATIVE_ARCHITECT_RESEARCH_ROUNDS
from agent.evaluation.r8_controls import ARMS, PANEL, admit, arm_config
from agent.evaluation.r8_metrics import Trial, summarize
from agent.runtime import RunConfig, semantic_config_digest
from agent.runtime.revision import detect_agent_code_revision
from agent.verification import VerificationSpec


def run(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--arm", choices=ARMS, default="C0")
    parser.add_argument("--cohort", choices=("panel4", "main16"), default="panel4")
    parser.add_argument("--batch")
    parser.add_argument("--ledger-dir", type=Path)
    parser.add_argument("--global-budget-cny")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--fake-model", action="store_true")
    modes.add_argument("--real", action="store_true", help="run a fresh authorized four-task cohort")
    parser.add_argument("--cohort-dir", type=Path)
    parser.add_argument("--price-snapshot", type=Path)
    parser.add_argument("--budget-cny")
    parser.add_argument("--confirm-real", action="store_true")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--ci-receipt", type=Path)
    args = parser.parse_args(argv)
    if args.real:
        from agent.evaluation.r8_runner import dispatch
        return dispatch(args)
    denial = admit(args)
    if denial:
        return denial

    with TemporaryDirectory(prefix="r8-offline-") as tmp:
        root = Path(tmp).resolve()
        workspace = root / "workspace"
        workspace.mkdir()
        base = RunConfig(
            workspace_root=workspace, runtime_root=root / "runtime",
            model=ModelSettings("deepseek", "r8-offline-fixture", "https://offline.invalid", None),
            model_max_output_tokens=1024, max_steps=32, timeout_seconds=60,
            verification_specs=(VerificationSpec("fixture", ("pytest", "--junitxml=fixture.xml"),
                                                 report_path="fixture.xml"),),
        )
        config = arm_config(base, args.arm)
        digest = semantic_config_digest(config)
        revision = detect_agent_code_revision(Path(__file__).resolve().parents[1])
        metadata = dict(
            arm=args.arm, agent_commit=revision.commit_sha,
            revision_issue=revision.reason.value if revision.reason else None,
            provider="fake", model=config.model.model,
            decoding="scripted", price_snapshot=None, budget_cny="0",
            max_steps=config.max_steps, timeout_seconds=config.timeout_seconds,
            policy=dict(last_n_observations=config.last_n_observations,
                        research_round_limit=config.research_round_limit,
                        local_retry_limit=config.local_retry_limit,
                        repair_policy=config.repair_policy.value),
            effective_rounds=config.research_round_limit or NATIVE_ARCHITECT_RESEARCH_ROUNDS,
        )
        if config.compact_exchanges:
            metadata["policy"].update(compact_exchanges=True, thinking_mode=config.thinking_mode,
                                      max_output_tokens=config.model_max_output_tokens)
        if config.architect_variant:
            metadata["policy"].update(config.architect_variant.metadata())
        if config.thinking_mode != "disabled":
            metadata["policy"].update(thinking_mode=config.thinking_mode,
                                      max_output_tokens=config.model_max_output_tokens)
        if config.format_retry_limit > 0:
            metadata["policy"]["format_retry_limit"] = config.format_retry_limit
        if args.dry_run:
            plan = summarize(Trial(p.task_id, digest, "scheduled") for p, _ in PANEL)
            return dict(plan, **metadata, status="DRY_RUN",
                        panel={p.task_id: {"image": p.image, "base_commit": sha}
                               for p, sha in PANEL})
        from agent.evaluation.r8_fixture import simulate

        result = simulate(config)
        return dict(result, **metadata, status="STOPPED" if result["stop_reason"] else "FAKE_MODEL")


if __name__ == "__main__":
    report = run()
    print(json.dumps(report, indent=2, allow_nan=False))
    raise SystemExit(2 if report["status"] in {"NOT_STARTED", "STOPPED"} else 0)
