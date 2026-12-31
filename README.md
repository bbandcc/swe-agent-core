# SWE Agent (LangGraph) — Deterministic Editing & Evidence-Driven Harness

An engineering evolution of [`langtalks/swe-agent`](https://github.com/langtalks/swe-agent) (pinned upstream commit `5946af4f57cba03761015837ad5f87ef5c8d99e9`, see [UPSTREAM.md](UPSTREAM.md)). Built around the core principle **LLM proposes, deterministic code validates and decides**, this repository retains the **LangGraph `Architect → Developer`** role split while replacing unconstrained file mutations and opaque outcomes with atomic single-file transactions, external verification closure, durable SQLite checkpointing, fail-closed CNY spending ledgers, and pinned no-network Docker evaluation harnesses.

![Python](https://img.shields.io/badge/python-3.12-blue) ![License](https://img.shields.io/badge/license-MIT-green)

- **Architecture, invariants & engineering postmortems**: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Current support status & validation ledger**: [docs/STATUS.md](docs/STATUS.md) · [MASTER_PLAN.md](MASTER_PLAN.md)
- **Native SWE-bench harness boundaries & per-task evidence**: [docs/NATIVE_RESEARCH.md](docs/NATIVE_RESEARCH.md) · [docs/SWEBENCH.md](docs/SWEBENCH.md)
- **Engineering rules & contribution gates**: [AGENTS.md](AGENTS.md) · [CONTRIBUTING.md](CONTRIBUTING.md)

---

## R0–R12 engineering closeout (2026-12-31)

R0–R12 extended deterministic editing and baseline/post verification with an integer spending ledger, structured run outcomes, and pinned native evaluation with owner-sealed cleanup.

- **R8** — On the fixed main16 cohort, default C0 resolved **1/16**. The accepted Astropy patch passed 2/2 previously failing tests and preserved 11/11 passing tests. The 20-task calibration below measures harness coverage separately.
- **R9** — One format retry (C5) resolved **0/4**. Bounded test feedback (C4) resolved **0/3** started, with the fourth task blocked by the reservation gate.
- **R10** — In the first C6 run, reasoning consumed the entire 4,096-token output allowance. One trial started, none finished and formal cleanup remained UNKNOWN. After classifying truncation as `model_output_truncated` and restoring failure cleanup, a separate C6 run finished all four trials with `CLEANED/owner_sealed` and **0/4** resolved.
- **C8** — Compact plan extraction resolved **0/4**. Two extractions hit the limit and two structured responses were rejected. [The offline fix](https://github.com/bbandcc/swe-agent-core/commit/c6f2c9c6461cb08f4207b72958f603126d545938) aligns the first step with the ResearchStep tool, classifies malformed returns and reserves PlanStatus `no_changes` for already implemented work. That C8 configuration has no later live retest.
- **R11** — [Ubuntu and Windows CI 52574620842](https://github.com/bbandcc/swe-agent-core/actions/runs/52574620842) passed for public snapshot `c989ad6` (source `b399bcbd`) covering control validation and edit parsing retries.
- **R12** — Bounded retries address transient Windows candidate renames. Receipt validation distinguishes pre-container failures with a sealed lease from missing receipts for created containers. One fixed four-task C11 run finished **4/4** and sealed cleanup for all four tasks. It resolved **0/4** after 53 requests at a conservative **¥0.355282**, with zero observed infrastructure failure events, response truncations, or invalid model responses. The result measures execution reliability on this panel. Candidate quality is still limited in this non-thinking configuration, and three control-plane improvements are documented. [Per-task evidence](docs/NATIVE_RESEARCH.md)

The code and tests at `12f0b95943c5` / public `3d0a055310a3` passed [Ubuntu and Windows CI 52778705609](https://github.com/bbandcc/swe-agent-core/actions/runs/52778705609). Both local suites collected **1,448 cases** across **183 explicit targets**, with **1,426 passed, 22 skipped, and 0 failed** per suite. The documentation and evidence closeout has its own hosted CI pending after publication. Main16, the frozen historical ledger, and each four-task panel use separate denominators. C0 remains the default and the only main16 arm.

## System Architecture

```mermaid
flowchart LR
    subgraph Core["Generic LangGraph Workflow (agent/graph.py)"]
        Task["Issue / Task Input (External RunConfig + v7 Digest)"] --> Arch["Architect Subgraph (agent/architect/): Bounded Search / Read / Tree-sitter"]
        Arch -->|"ImplementationPlan (status = ready or no_changes)"| BaseVer["Baseline Verification (External argv, shell=False / none)"]
        BaseVer -->|"verification_error / EVIDENCE_INSUFFICIENT"| OutFail["WorkflowOutcome.FAILED"]
        BaseVer -->|"baseline ok / no checks (UNVERIFIED)"| Dev["Developer Subgraph (agent/developer/): Single-Block SEARCH/REPLACE"]
        Dev -->|"status = ready (EditProposal + task_id)"| Editor["S1 Atomic WorkspaceEditor (begin -> stage* -> commit, SHA-256 + Unique Match)"]
        Editor -->|"Atomic Single Commit / REJECTED / NOOP"| PostVer["Post Verification & Finalize (External argv, shell=False / none)"]
        Dev -->|"status = no_changes (0 writes) / INVALID_PLAN"| PostVer
        PostVer -->|"regression (COMPLETED, max 2 repairs): File-Scoped repair_plan"| Dev
        PostVer -->|"verification_error / EVIDENCE_INSUFFICIENT / unfixable (priority over NO_CHANGES)"| OutFail
        PostVer -->|"developer FAILED (REJECTED / NOOP / INVALID_PLAN)"| OutFail
        PostVer -->|"developer NO_CHANGES (no verification failure)"| OutNoChg["WorkflowOutcome.NO_CHANGES"]
        PostVer -->|"developer COMPLETED + UNVERIFIED (no checks)"| OutUnver["WorkflowOutcome.UNVERIFIED"]
        PostVer -->|"developer COMPLETED (verified / improved / pre_existing)"| OutDone["WorkflowOutcome.COMPLETED"]
    end

    subgraph R8["R8 Evaluation Outer Control Plane (agent/evaluation/, Opt-In)"]
        Spend["SettledTrialTransport + SlotLedger (16 KiB Guard / Dynamic Reserve / UNKNOWN Fail-Closed)"]
        Docker["Pinned Docker SWE-bench Evaluator (--network none, --read-only, UID 65534: 13 GenericNoTls + 3 Specialized in main16 / 7 in All 20)"]
        Seal["Terminal Resource Seal (main16 16 Sealable Profiles: 16/16 CLEANED/owner_sealed, 13/16 checked_sha256 == final_sha256)"]
    end

    Dev -.->|"R8 HTTP Model Admission"| Spend
    BaseVer -.->|"R8 Native Runner Injection"| Docker
    PostVer -.->|"R8 Native Runner Injection"| Docker
    Docker -.->|"Finally / seal_terminal (main16 16 profiles)"| Seal
```

### Role Split & State Contracts

- **Architect (`agent/architect/`)**: Inspects the workspace through `WorkspacePathResolver`-guarded search, line/symbol ranged reads, and tree-sitter symbol summaries; emits a validated `ImplementationPlan` (`status="ready"` with file-level `ImplementationTask` / `AtomicTask` items, or `status="no_changes"` with an explicit `no_change_reason`).
- **Developer (`agent/developer/`)**: Executes `active_implementation_plan` (`repair_plan or implementation_plan`) one file transaction at a time, parses strict single-block `SEARCH/REPLACE` outputs via `DeveloperEditExecutor`, stages changes inside `WorkspaceEditor`, and halts cleanly on rejected, net-zero `NOOP`, or invalid-plan states.
- **Top-Level State (`agent/graph.py`, `agent/outcome.py`)**: Tracks `run_identity`, `run_config_digest`, `agent_revision`, `implementation_plan`, `repair_plan`, `pending_write` (`WriteIntent`), `committed_edits`, `baseline_verification` / `post_verification`, `verification_attempts`, `acceptance`, `repair_attempts`, `repair_failure_signatures`, `repair_patch_digests`, and terminal `outcome` (`WorkflowOutcome`, where `PENDING` is never allowed to reach `END`; even `status="no_changes"` empty plans traverse `Baseline Verification → Developer → Post Verification`, and verification failures take strict precedence over `NO_CHANGES`).

<details>
<summary>LangGraph visual diagrams (Main / Architect / Developer)</summary>

![Main Agent Workflow](./static/main_agent.png)
![Architect Agent](./static/architect.png)
![Developer Agent](./static/developer.png)

</details>

---

## Core Safety & Runtime Invariants

| Layer | Enforced Constant / Seam | Invariant & Failure Behavior |
| :--- | :--- | :--- |
| **Context & Prompt Bounds** | `MAX_VALUES_BYTES=8192`, `FILE_VIEW_BYTES=2048`, `OBSERVATION_BYTES=2048` (`agent/evaluation/repository_runtime.py`, `repository_context.py`) | Bounds serialized prompt values, target-file views, and tool observations deterministically before model dispatch; oversized requests are refused locally (`not_dispatched`) at zero API cost. |
| **HTTP Envelope Guard** | `16 KiB` (`16,384 B`) canonical JSON body, `INPUT_TOKENS=49,152`, `OUTPUT_TOKENS=2,048`, `MAX_RESPONSE_BYTES=128 KiB` (`agent/evaluation/pilot_spend.py`) | Enforces exact HTTPS endpoint, strict JSON schema (no duplicate keys or non-finite floats), `thinking={"type":"disabled"}`, `stream=False`, and `max_tokens=2048` before any packet leaves the host. |
| **S1 Atomic Editing** | `WorkspaceEditor.apply(proposal) -> EditResult`, `begin → stage* → commit`, `DeveloperEditExecutor` (`agent/editing/`, `agent/developer/editing.py`) | Enforces workspace path boundary (`..`, absolute paths, symlinks, Windows junctions), strict single `SEARCH/REPLACE` block parsing (`SearchReplaceParseErrorCode`), SHA-256 baseline precheck, unique exact match, UTF-8/line-ending preservation, explicit net-zero `NOOP` rejection, and atomic single-commit write only after all staged steps succeed. |
| **Spending & Cross-Batch Ledger** | `TRIAL_LIMIT_MICROCNY=200,000` (`CNY 0.20`), `MAX_REQUESTS=20`, `RESERVE_MICROCNY=114,688` (`CNY 0.114688` start-reserve gate), `SettledTrialTransport`, `SlotLedger` (`agent/evaluation/trial_spend.py`, `r8_controls.py`) | Pre-reserves each request by its exact canonical input upper bound and releases unused allowance only on known usage settlement; any transport/audit uncertainty enters `UNKNOWN` fail-closed (`STOP_ON_UNKNOWN` / `TRIAL_UNKNOWN_STOP`) and stops dispatch. External `SlotLedger` (`BatchJournalLock` + `os.fsync`) records paired `CLAIMED`/`FINISHED` rows and enforces cross-batch shared stop-loss (`global_budget_microcny`). |
| **Durable Checkpoint & Config Identity** | v7 `semantic_config_digest`, `SqliteSaver`, `WriteIntent`, `KnownSecretFilter` (`agent/runtime/`) | Disjoint runtime and workspace directories; v7 digest binds model, limits, and all four R7 switches (`last_n_observations`, `research_round_limit`, `local_retry_limit`, `repair_policy`) so resume rejects policy drift even with a recomputed digest; checkpoints provide graph durability, never cross-file transactions. |
| **Docker Isolation & Resource Seal** | `--network none --read-only --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges`, `CLEANED` / `owner_sealed` (`agent/evaluation/`) | Candidate containers carry no gold patch or API credentials; for the 16 sealable `main16` profiles (`SEALABLE_NOTLS_PROFILES`: 13 `GenericNoTlsNativeRunner` + 3 specialized `FLASK5063`/`SYMPY14308`/`XARRAY4493`, whereas `NativeAdmission.finalize_resources` returns `None` for the 4 historical concrete runners), graph-terminal cleanup closes through unified `seal_terminal` + owner lease recovery (`CLEANED/owner_sealed`) and reconciles SQLite state and final source tree SHA-256; `checked_sha256 == final_sha256` byte-level audit comparison runs whenever a valid post-verification observation completes (`13/16` in `main16`, while `B3.2`/`B3.4`/`B4.3` have empty `checked_sha256` and still close `16/16 CLEANED/owner_sealed`). |

---

## One-Command Zero-Cost Demo & Offline Gate Reproduction

### Prerequisites

- Python 3.12 (the locked development and CI baseline)
- [`uv`](https://docs.astral.sh/uv/) package manager
- DeepSeek API key only if running real model evaluations (default production model is `deepseek-v4-flash` via `langchain-deepseek`; explicit Anthropic configuration via `langchain-anthropic` is also supported)

### 1. Install Locked Dependencies

```powershell
uv sync --locked
```

### 2. Run the Zero-Cost Deterministic S1 Editor Demo

No API key, network access, or external repository is required. The demo exercises real `WorkspaceEditor` transactions inside an owned temporary directory across four fixed UTF-8 scenarios, verifies exact bytes, hashes, task IDs, and cleanup, emits path-free ASCII JSON, and leaves zero repository artifacts:

```powershell
uv run --locked python -m scripts.demo_s1_editor
```

Verified output summary (exit code `0`, implemented in [scripts/demo_s1_editor.py](scripts/demo_s1_editor.py) and tested in [tests/editing/test_s1_demo.py](tests/editing/test_s1_demo.py)):

```json
{
  "passed": true,
  "cleanup_complete": true,
  "errors": [],
  "scenarios": [
    {"scenario": "two_stage_commit", "actual_status": "APPLIED",  "actual_error_code": null,              "task_ids": ["commit.label", "commit.count"], "passed": true},
    {"scenario": "stale_hash",       "actual_status": "REJECTED", "actual_error_code": "HASH_MISMATCH",   "task_ids": ["reject.stale"],                 "passed": true},
    {"scenario": "ambiguous_match",  "actual_status": "REJECTED", "actual_error_code": "MATCH_AMBIGUOUS", "task_ids": ["reject.ambiguous"],             "passed": true},
    {"scenario": "net_zero",         "actual_status": "NOOP",     "actual_error_code": null,              "task_ids": ["noop.change", "noop.restore"],  "passed": true}
  ]
}
```

### 3. Run the Locked Offline CI Contract Gates

```bash
# Supported core and refusal suite (unittest — 183 explicit targets)
uv run --locked python -m tests.test_s5d2_ci_contract --suite unittest

# Supported suite under pytest (locked in the dev dependency group)
uv run --locked python -m tests.test_s5d2_ci_contract --suite pytest

# Bytecode compile check for production and test packages
uv run --locked python -m compileall -q agent tests
```

Both suites select **183 targets** defined in [tests/test_s5d2_ci_contract.py](tests/test_s5d2_ci_contract.py), including the `XARRAY4094` mount checks, R8 ablation/runner checks, and the wheel smoke test. Run `uv run --locked python -m unittest tests.test_s5d1_installation` separately to check source inclusion, installed module origins, and 13 prompt resources (offline runs require a populated uv cache via `S5D1_UV_CACHE_DIR` or `UV_CACHE_DIR`). GitHub Actions executes the three gates above on Python 3.12 across `ubuntu-latest` and `windows-latest`; platform or capability skips remain visible and are never counted as PASS.

The four R9 slices cover bounded verification feedback, reserving the final request for editing, detailed edit and per-stage request metrics, and one opt-in format retry (`C5`). Public snapshot [`e935cdc`](https://github.com/bbandcc/swe-agent-core/commit/e935cdc1074d722779b1cc2900b4e9d98b8ef1d1) passed the Ubuntu and Windows jobs of [CI `51894466279`](https://github.com/bbandcc/swe-agent-core/actions/runs/51894466279). The hosted receipt records job outcomes.

### 4. Optional Durable Runtime CLI & Provider Smoke Test

```powershell
Copy-Item .env.example .env
# Populate DEEPSEEK_API_KEY (or Anthropic settings), SWE_AGENT_WORKSPACE, and SWE_AGENT_RUNTIME_ROOT in .env
```

**CLI verification admission boundary** (`agent/runtime/durable.py`, `agent/verification/workflow.py`): The default `python -m agent.runtime` `start`/`resume` CLI (and default `langgraph dev` graph) does **not** inject `reviewed_inputs`, so it never directly executes host verification commands. Leave `SWE_AGENT_VERIFICATION_CHECKS` unset/empty for default CLI runs (producing `WorkflowOutcome.UNVERIFIED`); enabling `SWE_AGENT_VERIFICATION_CHECKS` without programmatic `reviewed_inputs` admission (`ReviewedVerificationInputs`, `NativeAdmission`, or pilot/repository admissions) fails closed (`EXECUTION_ERROR`, command not started). Run reviewed verification checks (`argv` JSON array, `shell=False`) through the R8 evaluation entry points (`scripts/r8_ablation.py`) or reviewed test/fixture harnesses:

```dotenv
# Schema example for reviewed fixture / programmatic admission only (do NOT set for un-admitted agent.runtime CLI runs):
SWE_AGENT_VERIFICATION_CHECKS='[{"name":"tests","argv":["python","-m","unittest"],"cwd":".","timeout_seconds":120,"max_output_bytes":20000}]'
```

```powershell
# Synchronous SQLite durable runtime (un-admitted no-check mode -> UNVERIFIED;
# SWE_AGENT_RUNTIME_ROOT must be disjoint from SWE_AGENT_WORKSPACE;
# pass --env-file .env so uv loads .env into os.environ for agent.runtime)
uv run --locked --env-file .env python -m agent.runtime start --run-id run-1 --thread-id thread-1 --task-id task-1 --task "Fix the failing behavior"
uv run --locked --env-file .env python -m agent.runtime resume --run-id run-1 --thread-id thread-1 --task-id task-1

# Local LangGraph dev server or single-provider smoke test
uv run --locked langgraph dev
uv run --locked python scripts/smoke_model.py
```

---

## Honest Multi-Version Real SWE-bench Evaluation Progression

Every cohort, commit, prompt revision, and budget cap is reported in its own denominator and is **never merged** across versions. All real SWE-bench runs below used `deepseek-v4-flash` (`thinking=disabled`, `max_output_tokens=2048`, 20-request / `CNY 0.20` per-trial budget). Peak-price conservative CNY estimates are upper bounds, not provider billing invoices.

### 1. Real SWE-bench Cohorts (Strictly Separated Denominators)

| Cohort / Version | Scope, Commit & Verified CI | Observed Result | Cost / Ledger / Seal Status | Evidence |
| :--- | :--- | :--- | :--- | :--- |
| **Legacy CNY 4 Ledger (Frozen, 4 Used Slots)** | 4 older independent commits (`psf__requests-3362`, `pallets__flask-4045`, `pytest-dev__pytest-9359`, `mwaskom__seaborn-3010`); frozen immutable ledger (`.research-cache/native-unhinted20-four-cny-v1/batch.jsonl`, SHA-256 `5d409781...080`) | **0/3 resolved** across 3 actual model tasks (4th slot locally pre-rejected with 0 API calls); remaining 16 slots never mixed into this denominator | 19 requests; CNY 0.098730 peak conservative estimate; ledger untouched | [docs/STATUS.md](docs/STATUS.md) · [docs/NATIVE_RESEARCH.md](docs/NATIVE_RESEARCH.md) |
| **Stage A Fixed 4-Task Panel — `ae5aca8` (5 Arms `C0`–`C4`)** | `ae5aca8` / public [`e263146`](https://github.com/bbandcc/swe-agent-core/commit/e2631460b2a759e6c4c58cefa2aab20f2db3358d) / dual-platform CI [`51321975911`](https://github.com/bbandcc/swe-agent-core/actions/runs/51321975911); 4-task panel (`sphinx-8435`, `sklearn-13142`, `pylint-7228`, `astropy-14995`) | **0/4 resolved** across all 5 arms (`20/20 COMPLETED`, `20/20 CLEANED/owner_sealed`, plus preserved 1-task truncated `C0` on `e2871f3`); `r8_runner` takes `min(TRIAL_LIMIT_MICROCNY, remaining)`, and of the 12/20 static-reserve pre-admission cutoffs, **8** exceeded the `CNY 0.085312` single-task settled threshold (not a hard spend cap; e.g., `sklearn` settled `CNY 0.088026`) while **4** (`C1`–`C4` Astropy spending `CNY 0.035302`/`CNY 0.062790`/`CNY 0.067704`/`CNY 0.053188`) hit static-reserve refusal due to insufficient remaining arm budget; 5/20 hit `model_output_invalid` | 206 requests; CNY 1.378520 conservative total (`C1`–`C4` cost +26%–28% over `C0` with no gain) | [docs/STATUS.md](docs/STATUS.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| **Stage A Fixed 4-Task Panel — `a74a82e` (`C0` Retest)** | `a74a82e` / public [`ddddc75`](https://github.com/bbandcc/swe-agent-core/commit/ddddc759dec75db7496510c7618cf53c147e7fe2) / dual-platform CI [`51634980804`](https://github.com/bbandcc/swe-agent-core/actions/runs/51634980804); dynamic per-request reserve + single plan-format repair | **0/4 resolved** (`4/4 COMPLETED`, `4/4 CLEANED/owner_sealed`); `model_output_invalid` `2/4 → 0/4`, fixed-reserve cutoff `1/4 → 0/4`; 3/4 rejected pre-S1 by block parsing (0 P2P regressions), 1/4 refused pre-dispatch by `8192 B` `ORIGINAL_TASK_LIMIT` | 56 requests (`143,027 / 10,322` tokens); CNY 0.368630 conservative | [docs/STATUS.md](docs/STATUS.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| **Stage A Fixed 4-Task Panel — `6f3dcff` (`C0` Breakthrough)** | `6f3dcff` / public [`cc59956`](https://github.com/bbandcc/swe-agent-core/commit/cc599564eaa6cec674427abd1b1b6d7db3a1a744) / dual-platform CI [`51722581519`](https://github.com/bbandcc/swe-agent-core/actions/runs/51722581519); 5 offline structural fixes (`1,289/1,289` dual suites) | **1/4 resolved** (`scikit-learn__scikit-learn-13142`: 12 reqs, CNY 0.075654, `2/2` F2P `FAILED→PASSED` + `54/54` P2P `PASSED`, `accepted=true`, `audited=true`); `4/4` reached S1 `WorkspaceEditor.stage` (**57.1%** `4/7` first-hit rate), 0 `model_output_invalid`, 0 `ORIGINAL_TASK_LIMIT` | 58 requests (`145,426 / 9,746` tokens, `usage_coverage=1.0`); CNY 0.368820 conservative (CNY 0.80 cap, CNY 0.431180 left) | [docs/STATUS.md](docs/STATUS.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| **Stage A Fixed 4-Task Panel — `c222d8b` (`C0` vs `C3` 2-Arm Ablation)** | `c222d8b` / public [`6020a8c`](https://github.com/bbandcc/swe-agent-core/commit/6020a8c4e7a68860783b6e41151319e583b3c96c) / dual-platform CI [`51744458719`](https://github.com/bbandcc/swe-agent-core/actions/runs/51744458719) (`1,304/1,304` dual suites); `C3` varies only `local_retry_limit: 0 → 2` | **`C0`: 0/4** (40% first-hit; observed requests `-25.86%` & conservative cost `-24.29%` vs `6f3dcff C0` in a single 4-task run; Sphinx landed first S1 edit among full C0 runs). **`C3`: 0/4** (**50%** `2/4` local self-correction conversion; Astropy S2 intercepted 2 P2P regressions + 1 repair). `C3` spent +14 reqs / +CNY 0.075200 with no resolved gain → **`R7a–R7d` stay OFF by default** | `C0`: 43 reqs, CNY 0.279236; `C3`: 57 reqs, CNY 0.354436; total CNY 0.633672 (CNY 1.20 cap); `8/8 CLEANED/owner_sealed` | [docs/STATUS.md](docs/STATUS.md) · [docs/NATIVE_RESEARCH.md](docs/NATIVE_RESEARCH.md) |
| **Primary Same-Commit 16-Task Evaluation — `34fa73d` `main16` (`B1`–`B4`, `C0`)** | `34fa73d` / public [`1523ccb`](https://github.com/bbandcc/swe-agent-core/commit/1523ccb30c70f68adcfbff5d46633555b276be16) (418 files) / dual-platform CI [`51778143262`](https://github.com/bbandcc/swe-agent-core/actions/runs/51778143262) (Ubuntu `160071055356` & Windows `160071055096`; Wave 7D local gate `1,316/1,316`); R8 `C0` (`semantic_config_digest=948b5b80...b4b5`, distinct from the generic fixture default `a46a98fd...c2ba`) across all 16 unused slots | **`1/16` (`6.25%`) resolved** (`astropy__astropy-6938` in `B2`: 7 reqs, `12,725 / 1,036` tokens, CNY 0.033738, S1 `["first"]` on `astropy/io/fits/fitsrec.py`, `2/2` F2P `FAILED→PASSED` + `11/11` P2P `PASSED`, `accepted=true`, `audited=true`); `4/4` batches `COMPLETED`, `16/16` finished, S1 `first: 11 / rejected: 13` (`45.83%` first-hit), 13 generic (`GenericNoTls`, incl. `XARRAY4094` `pandas_root`) + 3 specialized runners (`FLASK5063`, `SYMPY14308`, `XARRAY4493`) ran with 0 infra crashes, 0 false acceptances | 207 requests (`499,233 / 36,306` tokens, `usage_coverage=1.0`, `held_microcny=0`); conservative **CNY 1.288914** within CNY 2.40 cross-batch cap (CNY 1.111086 left); **`13/16` `checked_sha256 == final_sha256` byte-audit comparisons (`B3.2`/`B3.4`/`B4.3` empty `checked_sha256`), `16/16 CLEANED/owner_sealed` cleanup closure**, & 32-line `main16-slots.jsonl` closed; legacy ledger `5d409781...080` untouched | [docs/STATUS.md](docs/STATUS.md) · [docs/NATIVE_RESEARCH.md](docs/NATIVE_RESEARCH.md) |
| **R9 Fixed 4-Task Panel — `22882b8` (`C5` and `C4`)** | Two arms on the same panel and commit, each varying one setting from default `C0`. `C5` enables one format retry. `C4` enables `bounded_f2p_feedback`. | **`C5`: 0/4** resolved, all 4 planned trials finished. **`C4`: 0/3** resolved among started trials, 3 of 4 planned finished. `astropy-14995` was held at the budget gate (`CNY 0.084916 < 0.114688`). | `C5`: 47 requests, CNY 0.301976. `C4`: 48 requests, CNY 0.315084. Total peak conservative estimate CNY 0.617060 of CNY 0.80. All 7 started trials `CLEANED/owner_sealed`. | [docs/STATUS.md](docs/STATUS.md) |

`C0` remains the default. `C4`, C5–C11, and R7a–R7d remain off by default. The `C5` run recorded one `sklearn-13142` repair attempt with no `COMBINED_INPUT_LIMIT` refusal under the `1024 B` feedback projection cap. The `C4` run triggered no repairs.

### 2. Earlier Calibration & Custom Pilot Controls (Non-SWE-bench Denominators)

| Control Cohort | Scope & Conditions | Observed Result | Cost / Notes | Source |
| :--- | :--- | :--- | :--- | :--- |
| **20-Task Native Calibration (Zero LLM)** | 20 pinned Linux Docker images + 20/20 wired to production graph & SQLite (7 concrete runners + 13 R6.3 declarative profiles) | **20/20** local Docker closure (`CLEANED/owner_sealed`), zero model calls | 0 model requests | [docs/NATIVE_RESEARCH.md](docs/NATIVE_RESEARCH.md) |
| **Custom Integer-JSON Pilot (3×3)** | DeepSeek Flash, 3 fixed algorithm tasks × 3 runs, pinned Docker + separate observer | **7/9 resolved** (2 failures hit 8-request cap; preserved) | 71 requests; CNY 0.333800 conservative | [docs/evaluation.json](docs/evaluation.json) |
| **Custom Function Tasks (3×1)** | DeepSeek Flash, 3 single-file algorithm tasks, fresh credential cohort | **3/3 resolved** (prior auth-stopped cohort with 1 `UNKNOWN` row preserved) | 23 requests; CNY 0.117052 conservative | [docs/evaluation-functions.json](docs/evaluation-functions.json) |
| **SymPy 20590 Cooperative Pilot** | Fixed single-file study (`sympy/core/_print_helpers.py`) | Initial real run: **0/1** (16,384 B request guard refusal after 5 reqs); narrowed-view retest tracked independently (`1/1`) | Initial: CNY 0.023350 conservative | [docs/STATUS.md](docs/STATUS.md) · [docs/SWEBENCH.md](docs/SWEBENCH.md) |

---

## Objective Failure Taxonomy & Engineering Postmortem (`main16`, 15 Unresolved Tasks)

Under `deepseek-v4-flash` (`thinking=disabled`, `max_output_tokens=2048`) and the strict 20-request / `CNY 0.20` per-task ceiling on `34fa73d` `C0`, the 15 unresolved tasks partition cleanly into five mutually exclusive terminal classes (`8 + 3 + 2 + 1 + 1 = 15`):

| Failure Class | Count | Tasks | Observed Harness Behavior |
| :--- | ---: | :--- | :--- |
| **Developer Edit Rejection / Net-Zero `NOOP` (No Disk Write)** | `8/15` | `sphinx-8435`, `astropy-14995`, `sphinx-7975`, `matplotlib-25079`, `xarray-4493` (`5` block-parse `INVALID_MODEL_RESPONSE`); `sklearn-13142` (`MATCH_AMBIGUOUS`); `sklearn-13496` (`MATCH_NOT_FOUND`); `xarray-4094` (`NOOP`) | S1 refused malformed/ambiguous/net-zero proposals before touching disk; `100%` of post P2P checks remained green. |
| **Patch Committed, 0 Regressions, F2P Still Failing** | `3/15` | `pylint-7228`, `matplotlib-23913`, `django-13768` | Patches committed atomically and passed `100%` of P2P tests (`10/10`, `101/101`, `18/18`), but did not fix the root F2P failure (`target_not_passed`). |
| **Post-Verification Missing Results (`django-15252`) / Un-Admitted `ERROR` (`sympy-18835`)** | `2/15` | `django-15252`, `sympy-18835` | Distinct mechanisms, both rejected with 0 false acceptances (`native_verification_error`, `audit_issues=["native_audit_inputs_invalid"]`, empty `checked_sha256`): `django-15252` had incomplete/missing post-verification case results (`2` F2P and `34` P2P all `NOT_RUN`), whereas `sympy-18835` still raised an un-admitted post-edit `ERROR` on `test_uniq` (`NativeBaselineErrorPolicy` admits pinned baseline `ERROR` only). |
| **P2P Regression Intercepted by S2 → Input Guard Pre-Refusal** | `1/15` | `flask-5063` | Committed edit broke `2/55` P2P tests; S2 intercepted and ran `repairs=1`, then after 20 settled requests the next call was refused locally at zero cost by `COMBINED_INPUT_LIMIT` (`model_request_rejected`). |
| **Per-Task 20-Request Cap Before Post-Verification** | `1/15` | `sympy-14308` | Multi-file Developer execution exhausted the 20-request allowance (`model_request_limit_exceeded`) before disk commit and post-verification. |

**Why honest evaluation and fail-closed infrastructure come before score chasing**: A non-thinking lightweight model constrained to `2048` output tokens and `20` requests per issue is expected to show a low solve rate (`1/16` in `main16`, `1/4` in `6f3dcff` Stage A — single-run descriptive observations, never statistically extrapolated). What this run demonstrates is that the surrounding execution substrate did not silently corrupt workspaces, leak Docker containers, accept broken patches, or overrun budgets: across all `16/16` tasks (`207` API calls across 13 generic `GenericNoTls` runners including `XARRAY4094` `/trusted-pandas` and 3 specialized runners `FLASK5063`, `SYMPY14308` Python 3.6 carrier, `XARRAY4493`), the harness recorded `0` false acceptances, `0` `UNKNOWN` spend rows, `0` leaked containers (`16/16 CLEANED/owner_sealed` cleanup closure), and `13/16` `checked_sha256 == final_sha256` byte-level audit comparisons (with `B3.2`, `B3.4`, and `B4.3` having empty `checked_sha256` because no valid post-verification observation completed).

> **What is NOT claimed**: Passing deterministic unit tests, Mock graph controls, author environment calibrations, small custom algorithm tasks, or single-run `1/16` / `1/4` observations does **not** prove general SWE-bench performance, causal/statistical significance across commits, hostile multi-tenant sandboxing, or Windows AppContainer recovery.

---

## Current Executable Support Boundary

Current support and validation details live in [docs/STATUS.md](docs/STATUS.md). The repository ships core refusal contracts, working-copy reads, versioned search cursors, and the deterministic S1 editor demo (`uv run --locked python -m scripts.demo_s1_editor`, implemented in [scripts/demo_s1_editor.py](scripts/demo_s1_editor.py) and tested in [tests/editing/test_s1_demo.py](tests/editing/test_s1_demo.py)).

- **Windows AppContainer withdrawal**: Windows AppContainer execution is withdrawn: both low-level entries and the task/frozen/fuzzysearch/forbiddenfruit preparation entries refuse before their exclusive preparation, ACL, or spawn. Historical native success and downstream pipeline tests remain in source but are excluded from the supported test entry. The A3 hardlink/DACL FAIL remains historical evidence, not a resolved defect.
- **Host verification admission**: Host verification requires author-reviewed inputs for every baseline/post, repair, spec, and resumed dispatch. Trusted argv, explicit runner injection, and a previous approved revision do not authorize unknown repository/model code. No-check editing remains `UNVERIFIED`. Reviewed fixture/harness execution is not a sandbox and does not demonstrate real-model or benchmark success.
- **Python toolchain provenance**: Independent Python toolchain calls require a complete `reviewed_files` inventory provided by a trusted author, reviewed dependency bytes where applicable, controlled ancestors/destination parent, trusted interpreter dependency closure, and no concurrent writer. Calculating hashes of unknown files does not establish trust. This is not arbitrary Python-distribution certification or hostile same-privilege race protection; native link capability tests are owned data tests, not Windows AppContainer restoration.
- **CI contract selection**: The explicit selection in `tests/test_s5d2_ci_contract.py` is shared by unittest, pytest, and the Ubuntu/Windows CI matrix. It retains core consumers and both refusal contracts. Historical Windows pipeline tests are preserved separately; capability/platform skips remain visible and must not be counted as PASS. Changed tests/setup must be reviewed before changing this selection. CI matrix configuration is not evidence that either hosted platform has passed this tree. An existing dependency overlay is not a clean locked installation.

---

## R7 Settings & Checkpoint Compatibility (All OFF by Default)

The durable runtime loads these options from trusted configuration. Empirical ablations on `ae5aca8` (5 arms) and `c222d8b` (`C0` vs `C3`) showed higher request/token spend without resolved-count gains, so **all four R7 switches remain OFF by default**.

| Environment Variable | Default | Opt-In Behavior |
| :--- | :--- | :--- |
| `SWE_AGENT_LAST_N_OBSERVATIONS` | Keep all | Keep the latest N tool rounds in full; `0` folds all completed rounds deterministically without extra LLM calls. |
| `SWE_AGENT_RESEARCH_ROUND_LIMIT` | Graph default (1 on native) | Set an explicit cap of `1–4` Architect research rounds. |
| `SWE_AGENT_LOCAL_RETRY_LIMIT` | `0` | Allow `1` or `2` single-file local retries after a rejected edit (no disk write on failure). |
| `SWE_AGENT_REPAIR_POLICY` | `regression_only` | `bounded_f2p_feedback` also permits evidence-backed F2P repair within the 2-repair and total budget limits. |

`RunConfig` binds all four settings to v7 `semantic_config_digest`. Defaults omit the four R7 fields to preserve v7 compatibility (the generic test-fixture default `RunConfig` digest is `a46a98fdac455c473936eeef26b1b5bf44b5873a37256042833f26f071f4c2ba`, distinct from the R8 `C0` evaluation digest `948b5b801dfecc29209c2e2be63e833676dd701b2cf306f92f51e41548dcb4b5`); resume rejects a changed policy even when the caller supplies a recomputed digest.

---

## Project Structure

```text
agent/
├── architect/          # Research & planning LangGraph subgraph and prompts
├── developer/          # Implementation subgraph, strict SEARCH/REPLACE parser, prompts
├── editing/            # S1 deterministic WorkspaceEditor, transactions, WriteIntent recovery
├── verification/       # S2 external VerificationSpec runner, PID-tree/Job cleanup, RepairPolicy
├── runtime/            # S3 RunConfig, v7 digest, SqliteSaver CLI, budget, trajectory, secrets
├── workspace/          # Shared WorkspacePathResolver and WorkspaceAccessPolicy
├── tools/              # S4 bounded read/search/cursor tools and tree-sitter symbols
├── common/             # Shared Pydantic entities and deterministic observation renderer
├── evaluation/         # S5/R6/R8 Docker runners, declarative profiles, SettledTrialTransport, SlotLedger
├── graph.py            # Top-level orchestrator graph (Architect → Verification → Developer)
├── outcome.py          # Sealed WorkflowOutcome terminal enum
└── config.py           # Model factory (DeepSeek default / explicit Anthropic)
helpers/                # Prompt template loader (helpers/prompts.py)
scripts/                # Deterministic S1 demo, model smoke, pilot & R8 ablation/main16 CLI
evals/                  # Pinned evaluation task specs (s5a, swebench)
docs/                   # Architecture, status, native research boundaries, SWE-bench contracts, evaluation JSON
tests/                  # Supported 183-target suite selected by tests/test_s5d2_ci_contract.py
```

---

## Upstream Attribution & License

- **Upstream project**: [`langtalks/swe-agent`](https://github.com/langtalks/swe-agent) at commit `5946af4f57cba03761015837ad5f87ef5c8d99e9` — details in [UPSTREAM.md](UPSTREAM.md).
- **License**: MIT License — see [LICENSE](LICENSE).
