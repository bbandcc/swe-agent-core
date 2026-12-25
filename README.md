# SWE Agent (LangGraph) — Deterministic Editing & Evidence-Driven Harness

An engineering evolution of [`langtalks/swe-agent`](https://github.com/langtalks/swe-agent) (pinned upstream commit `5946af4f57cba03761015837ad5f87ef5c8d99e9`, see [UPSTREAM.md](UPSTREAM.md)). It preserves the **LangGraph `Architect → Developer`** split while replacing unconstrained edits and opaque outcomes with deterministic file transactions, external verification closure, durable SQLite checkpoint/budget recovery, bounded codebase inspection, and auditable evaluation harnesses.

![Python](https://img.shields.io/badge/python-3.12-blue) ![License](https://img.shields.io/badge/license-MIT-green)

- **Architecture, invariants & postmortems**: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Current status & validation**: [docs/STATUS.md](docs/STATUS.md) · [MASTER_PLAN.md](MASTER_PLAN.md)
- **Native evaluation evidence and limits**: [docs/NATIVE_RESEARCH.md](docs/NATIVE_RESEARCH.md)
- **Engineering rules & contribution gates**: [AGENTS.md](AGENTS.md) · [CONTRIBUTING.md](CONTRIBUTING.md)

---

## Current Executable Support Boundary

Current support and validation details live in [docs/STATUS.md](docs/STATUS.md). The repository ships core refusal contracts, working-copy reads, versioned search cursors, and the deterministic S1 editor demo (`uv run --locked python -m scripts.demo_s1_editor`, implemented in [scripts/demo_s1_editor.py](scripts/demo_s1_editor.py) and tested in [tests/editing/test_s1_demo.py](tests/editing/test_s1_demo.py)).

- **Windows AppContainer withdrawal**: Windows AppContainer execution is withdrawn: both low-level entries and the task/frozen/fuzzysearch/forbiddenfruit preparation entries refuse before their exclusive preparation, ACL, or spawn. Historical native success and downstream pipeline tests remain in source but are excluded from the supported test entry. The A3 hardlink/DACL FAIL remains historical evidence, not a resolved defect.
- **Host verification admission**: Host verification requires author-reviewed inputs for every baseline/post, repair, spec, and resumed dispatch. Trusted argv, explicit runner injection, and a previous approved revision do not authorize unknown repository/model code. No-check editing remains `UNVERIFIED`. Reviewed fixture/harness execution is not a sandbox and does not demonstrate real-model or benchmark success.
- **Python toolchain provenance**: Independent Python toolchain calls require a complete `reviewed_files` inventory provided by a trusted author, reviewed dependency bytes where applicable, controlled ancestors/destination parent, trusted interpreter dependency closure, and no concurrent writer. Calculating hashes of unknown files does not establish trust. This is not arbitrary Python-distribution certification or hostile same-privilege race protection; native link capability tests are owned data tests, not Windows AppContainer restoration.
- **CI contract selection**: The explicit selection in `tests/test_s5d2_ci_contract.py` is shared by unittest, pytest, and the Ubuntu/Windows CI matrix. It retains core consumers and both refusal contracts. Historical Windows pipeline tests are preserved separately; capability/platform skips remain visible and must not be counted as PASS. Changed tests/setup must be reviewed before changing this selection. CI matrix configuration is not evidence that either hosted platform has passed this tree. An existing dependency overlay is not a clean locked installation.

---

## Architecture Evolution & Core Capabilities (S1–S5)

The core design principle is **LLM proposes, deterministic code validates and decides**:

| Slice | Core Mechanism | Enforced Invariants |
| :--- | :--- | :--- |
| **S1: Deterministic Editing** | `WorkspaceEditor.apply(proposal) -> EditResult` and single-file transactions (`begin → stage... → commit`) | Workspace boundary resolution (`..`, absolute paths, symlinks/junctions), SHA-256 baseline precheck, unique `SEARCH/REPLACE` matching, UTF-8/line-ending preservation, explicit `NOOP` rejection, atomic single commit only after all staged proposals succeed. |
| **S2: Verification & Bounded Repair** | External `VerificationSpec` (`argv`, `shell=False`, workspace-scoped `cwd`, finite positive timeout); default `REGRESSION_ONLY` + opt-in `RepairPolicy.BOUNDED_F2P_FEEDBACK` | Baseline and post-edit runs execute the same checks; deterministic classification (`verified`, `improved`, `regression`, `pre_existing_failure`, `UNVERIFIED`, `execution_error`); bounded repair (max 2) with stagnation tracking; `WorkflowOutcome` closes every terminal branch. |
| **S3: Durable Runtime & Recovery** | `RunConfig`, `semantic_config_digest`, synchronous `SqliteSaver`, `WriteIntent` reconciliation, budget ledger, trajectory & secret filter | Disjoint runtime directory; preflight start/resume validation; durable step, wall-clock deadline, and cost gates; `STOP_ON_UNKNOWN` prevents replaying uncertain external calls; known secret redaction on trajectory/artifact boundaries; checkpoints are graph durability, not cross-file transactions. |
| **S4: Bounded Inspection & R7 Controls** | Literal search with versioned cursors, bounded reads, tree-sitter symbol subset (Python / JS / TS / TSX), target-file working view; opt-in `last_n_observations`, configurable `research_round_limit`, bounded single-file `local_retry_limit` | All model-facing read tools pass through `WorkspacePathResolver` and `WorkspaceAccessPolicy`; bounded output sizes and deterministic history folding preserve full event logs without extra LLM calls; S1 transaction invariants remain unchanged. |
| **S5 / R6: Auditable Evaluation Harnesses** | Fixed-image opt-in Docker pilot, official SWE-bench row/path contracts ([docs/SWEBENCH.md](docs/SWEBENCH.md)), closed declarative native Linux profiles (`NoTlsRunnerProfile` + `GenericNoTlsNativeRunner`, [docs/NATIVE_RESEARCH.md](docs/NATIVE_RESEARCH.md)) | Closed profile allowlist with no generic `trusted=True` switch; candidate containers carry no gold patch or credentials; strict separation between mock controls, author calibrations, custom tasks, and real SWE-bench model runs. |

---

## Workflow Architecture & State Model

```text
User Request
  → Architect (bounded research & hypothesis validation → ImplementationPlan)
  → Baseline Verification (external argv checks or explicit UNVERIFIED)
  → Developer (WorkspaceTransaction: begin → stage* → commit; WriteIntent reconciliation)
  → Post Verification (compare against baseline; classify improved / regression / failure)
  → Bounded Repair (max 2 on regression, file-scoped repair_plan)
  → WorkflowOutcome (sealed terminal status)
```

![Main Agent Workflow](./static/main_agent.png)

### Role Split

- **Architect (`agent/architect/`)**: Explores the workspace with bounded search/read/symbol tools and emits a validated `ImplementationPlan` (`status="ready"` with file-level `ImplementationTask` / `AtomicTask` items, or `status="no_changes"` with an explicit `no_change_reason`).
- **Developer (`agent/developer/`)**: Executes `active_implementation_plan` (`repair_plan or implementation_plan`) one file transaction at a time, converting model proposals into `EditProposal` objects validated by `WorkspaceEditor`, and halts cleanly on rejected, no-op, or invalid-plan states.

<details>
<summary>Sub-agent diagrams (Architect &amp; Developer)</summary>

![Architect Agent](./static/architect.png)
![Developer Agent](./static/developer.png)

</details>

### Key State Contracts (Pydantic)

- **`AgentState`** (`agent/graph.py`, extends `DurableBudgetState`): Tracks `run_identity`, `run_config_digest`, `agent_revision`, `implementation_plan`, `repair_plan`, `pending_write` (`WriteIntent`), `committed_edits`, `last_edit_result`, `developer_status`, `baseline_verification` / `post_verification`, `verification_attempts`, `verification_status`, `acceptance`, `repair_attempts`, `repair_failure_signatures`, `repair_patch_digests`, and terminal `outcome` (`WorkflowOutcome`).
- **`SoftwareArchitectState`** (`agent/architect/state.py`): Tracks `hypothesis_attempts`, `research_turns`, `architect_research_policy`, `research_next_step`, `is_valid_research_step`, `implementation_research_scratchpad`, and `implementation_plan`.
- **`SoftwareDeveloperState`** (`agent/developer/state.py`): Tracks `implementation_plan`, `repair_plan`, `current_task_idx`, `current_atomic_task_idx`, `current_file_snapshot`, `current_file_transaction`, `pending_write`, `committed_edits`, `last_recovery_result`, `last_edit_result`, `developer_status`, and `developer_error_code`.
- **Shared Plan & Edit Contracts** (`agent/common/entities.py`, `agent/editing/models.py`): `ImplementationPlan` (`PlanStatus`), `ImplementationTask`, `AtomicTask`, `EditProposal`, and `EditResult`.

---

## Quick Start & Deterministic S1 Demo

### Prerequisites

- Python 3.12 (the locked development and CI baseline)
- [`uv`](https://docs.astral.sh/uv/) package manager
- DeepSeek API key for real model runs (default production model is `deepseek-v4-flash` via `langchain-deepseek`; explicit Anthropic configuration via `langchain-anthropic` is also supported)

### 1. Install Locked Dependencies

```powershell
uv sync --locked
```

### 2. Run the Zero-Cost Deterministic S1 Demo

No API key or external repository is required. The demo exercises real `WorkspaceEditor` transactions across four fixed scenarios (`two_stage_commit`, `stale_hash`, `ambiguous_match`, `net_zero`) inside an isolated owned temporary directory and verifies exact bytes, hashes, task IDs, and cleanup:

```powershell
uv run --locked python -m scripts.demo_s1_editor
```

See [scripts/demo_s1_editor.py](scripts/demo_s1_editor.py) and [tests/editing/test_s1_demo.py](tests/editing/test_s1_demo.py) for the exact scenarios and evidence contract.

### 3. Configure Environment & Run the Durable Runtime

```powershell
Copy-Item .env.example .env
# Populate DEEPSEEK_API_KEY (or Anthropic settings) and SWE_AGENT_WORKSPACE in .env
```

Optional trusted verification checks (JSON array of `argv` objects; shell command strings are rejected; omitting checks explicitly produces `UNVERIFIED`):

```dotenv
SWE_AGENT_VERIFICATION_CHECKS='[{"name":"tests","argv":["python","-m","unittest"],"cwd":".","timeout_seconds":120,"max_output_bytes":20000}]'
```

Synchronous SQLite durable runtime (`SWE_AGENT_RUNTIME_DIR` must be disjoint from `SWE_AGENT_WORKSPACE`):

```powershell
uv run --locked python -m agent.runtime start --run-id run-1 --thread-id thread-1 --task-id task-1 --task "Fix the failing behavior"
uv run --locked python -m agent.runtime resume --run-id run-1 --thread-id thread-1 --task-id task-1
```

Programmatic configuration & semantic digest seam:

```python
import os
from agent.runtime import load_run_config, semantic_config_digest

config = load_run_config(os.environ)
digest = semantic_config_digest(config)
```

For non-durable LangGraph Studio / local dev compatibility (`langgraph.json:swe_agent`), or to smoke-test a real model provider key (plain text, forced tool call, and structured output):

```powershell
uv run --locked langgraph dev
uv run --locked python scripts/smoke_model.py
```

---

## R7 settings and checkpoint compatibility

The durable runtime loads these options from trusted configuration. The native graph retains its one-round research default. Other built-in graphs impose no extra research round cap by default. All runs remain subject to their budgets.

| Environment variable | Default | Opt-in behavior |
| --- | --- | --- |
| `SWE_AGENT_LAST_N_OBSERVATIONS` | Keep all | Keep the latest N tool rounds in full. Zero folds all completed rounds. |
| `SWE_AGENT_RESEARCH_ROUND_LIMIT` | Graph default | Set a limit of 1–4 research rounds. |
| `SWE_AGENT_LOCAL_RETRY_LIMIT` | 0 | Allow 1 or 2 local retries after a rejected edit. |
| `SWE_AGENT_REPAIR_POLICY` | `regression_only` | `bounded_f2p_feedback` also permits evidence-backed F2P repair within the two-repair and total budget limits. |

`RunConfig` binds all four settings to `semantic_config_digest`. Defaults preserve existing v7 digests. Resume rejects a changed policy even when the caller supplies a recomputed digest.

## Development & Testing Gates

Run the supported locked gates locally before committing:

```bash
# Supported core and refusal suite (unittest)
uv run --locked python -m tests.test_s5d2_ci_contract --suite unittest

# Supported suite under pytest (locked in the dev dependency group)
uv run --locked python -m tests.test_s5d2_ci_contract --suite pytest

# Bytecode compile check for production and test packages
uv run --locked python -m compileall -q agent tests
```

Both suites select 175 targets, including the XARRAY4094 mount checks and the wheel smoke test. Run `uv run --locked python -m unittest tests.test_s5d1_installation` separately to check source inclusion, installed module origins and 11 prompt resources. Offline runs require a populated uv cache shared with the wheel test via `S5D1_UV_CACHE_DIR` or `UV_CACHE_DIR`.

GitHub Actions executes the three gates above on Python 3.12 across Ubuntu and Windows. Platform or capability skips are reported with individual reasons and are never counted as PASS.

---

## Project Structure

```text
agent/
├── architect/          # Research & planning LangGraph subgraph and prompts
├── developer/          # Implementation subgraph, proposal adapter, and prompts
├── editing/            # S1 deterministic WorkspaceEditor, transactions, recovery
├── verification/       # S2 external VerificationSpec runner, process-tree cleanup, workflow
├── runtime/            # S3 RunConfig, SqliteSaver durable CLI, budget, trajectory, secrets
├── workspace/          # Shared WorkspacePathResolver and WorkspaceAccessPolicy
├── tools/              # S4 bounded read/search/cursor tools and tree-sitter symbols
├── common/             # Shared Pydantic entities and tool message rendering
├── evaluation/         # S5 Docker pilot, SWE-bench contracts, closed native runners
├── graph.py            # Top-level orchestrator graph (Architect → Verification → Developer)
├── outcome.py          # Sealed WorkflowOutcome terminal enum
└── config.py           # Model factory (DeepSeek default / explicit Anthropic)
helpers/                # Prompt template loader (helpers/prompts.py)
scripts/                # Deterministic S1 demo, model smoke, pilot & benchmark scripts
evals/                  # Pinned evaluation task specs (s5a, swebench)
docs/                   # Status, native research boundaries, SWE-bench contracts, evaluation JSON
tests/                  # Supported test suite selected by tests/test_s5d2_ci_contract.py
```

---

## Honest Evaluation Evidence

Different cohorts, prompts, and budgets are never merged into a single denominator. Failed trials and `UNKNOWN` budget states remain preserved in the source artifacts.

| Cohort / Control | Scope & Conditions | Observed Result | Cost / Budget Notes | Source Artifact |
| :--- | :--- | :--- | :--- | :--- |
| **S1 Deterministic Demo** | 4 fixed UTF-8 scenarios, zero LLM calls | 4/4 scenarios verified + cleanup confirmed | 0 model requests | [scripts/demo_s1_editor.py](scripts/demo_s1_editor.py) · [tests/editing/test_s1_demo.py](tests/editing/test_s1_demo.py) |
| **Custom Integer-JSON Pilot (3×3)** | DeepSeek Flash, 3 fixed tasks × 3 runs, fixed Docker image + separate observer | **7/9 resolved** (2 failures hit 8-request cap; preserved) | 71 API requests; CNY 0.333800 peak-price conservative estimate (not a billing invoice) | [docs/evaluation.json](docs/evaluation.json) |
| **Custom Function Tasks (3×1)** | DeepSeek Flash, 3 single-file algorithm tasks, fresh credential cohort | **3/3 resolved** (prior auth-stopped cohort with 1 `UNKNOWN` row preserved) | 23 API requests; CNY 0.117052 estimate; cumulative reservation CNY 2.752512 < CNY 3 cap | [docs/evaluation-functions.json](docs/evaluation-functions.json) |
| **SymPy 20590 Cooperative Pilot** | Fixed single-file collaborative study (`sympy/core/_print_helpers.py`) | Initial real run: **0/1** (local 16,384 B request guard refusal after 5 requests); separate narrowed-view retest tracked independently | Initial run: CNY 0.023350 conservative estimate | [docs/STATUS.md](docs/STATUS.md) · [docs/SWEBENCH.md](docs/SWEBENCH.md) |
| **20-Task Native SWE-bench Calibration & Ledger** | 20 pinned Linux Docker images + author calibration; 16 unused slots passed local 3-candidate controls; **20/20 wired to the production graph and SQLite with task-specific cleanup** (7 prior concrete runners + 13 R6.3 declarative profiles, all 13/13 verified on local Linux Docker 29.8.2 with zero model calls) | **Real model ledger**: 4/20 slots used (3 actual model tasks, **0/3 resolved**), **16/20 unused** | 19 provider requests; CNY 0.098730 peak-price conservative estimate (within CNY 4 ledger; unchanged) | [docs/STATUS.md](docs/STATUS.md) · [Native evidence](docs/NATIVE_RESEARCH.md) |
| **R8 Stage A 5-Arm Ablation (`C0`–`C4`)** | DeepSeek `deepseek-v4-flash` (`thinking=disabled`, `max_output_tokens=2048`), fixed 4-task panel across three strictly separate cohorts — `ae5aca8` (dual-platform CI [`51321975911`](https://github.com/bbandcc/swe-agent-core/actions/runs/51321975911)), 2026-12-25 `C0` retest on `a74a82e` (dual-platform CI [`51634980804`](https://github.com/bbandcc/swe-agent-core/actions/runs/51634980804)), and 2026-12-25 `C0` retest on `6f3dcff` after 5 offline root-cause fixes (dual-platform CI [`51722581519`](https://github.com/bbandcc/swe-agent-core/actions/runs/51722581519)) — never merged with one another or the CNY 4 ledger | **2026-12-23 (`ae5aca8`)**: **0/4 resolved across all 5 arms** (`20/20 COMPLETED`, `20/20 CLEANED/owner_sealed`, 0 infra errors, 0 false acceptances; plus preserved 1-task truncated `C0` on `e2871f3`; 12/20 hit `CNY 0.085312` fixed-reserve trial cutoff, 5/20 hit `model_output_invalid`, 3/20 rejected in Developer editing). **2026-12-25 `C0` retest (`a74a82e`, separate denominator)**: **0/4 resolved** (`4/4 COMPLETED`, `4/4 CLEANED/owner_sealed`; `model_output_invalid` `2/4 → 0/4`, reserve cutoff `1/4 → 0/4`, `3/4` rejected before `WorkspaceEditor.stage` by `editing.py` block parsing with 0 P2P regressions, `1/4` refused pre-dispatch by `8192 B` `ORIGINAL_TASK_LIMIT`). **2026-12-25 `C0` retest (`6f3dcff`, separate denominator)**: **1/4 resolved** (`scikit-learn__scikit-learn-13142` end-to-end `accepted=true` / `audited=true`, 2/2 F2P `FAILED→PASSED` + 54/54 P2P `PASSED`; `4/4 COMPLETED`, `4/4` reached S1 `WorkspaceEditor.stage` with **57.1% (`4/7`) S1 first-hit rate**, 0 `model_output_invalid`, 0 `ORIGINAL_TASK_LIMIT`, 0 reserve cutoffs, 0 P2P regressions, `4/4 CLEANED/owner_sealed`). **R7a–R7d remain OFF by default.** | 2026-12-23 (`ae5aca8`): 206 API requests, CNY 1.378520; 2026-12-25 `C0` (`a74a82e`): 56 API requests (`143,027 / 10,322` tokens), CNY 0.368630 (`<= CNY 2.00` Stage A cap); 2026-12-25 `C0` (`6f3dcff`): 58 API requests (`145,426 / 9,746` tokens, `usage_coverage=1.0`), **CNY 0.368820** (within separate CNY 0.80 approved cap, CNY 0.431180 remaining; peak-price conservative estimates, not billing invoices; CNY 4 ledger untouched) | [docs/STATUS.md](docs/STATUS.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| **R8 `c222d8b` `C0` vs `C3` 2-Arm Ablation** | DeepSeek `deepseek-v4-flash` (`thinking=disabled`, `max_output_tokens=2048`), same fixed 4-task panel on `c222d8b` (line/symbol ranged reads, `MATCH_AMBIGUOUS` disambiguation context, bounded `NOOP` retry diagnostics; 1,304/1,304 local dual suites; public snapshot [`6020a8c`](https://github.com/bbandcc/swe-agent-core/commit/6020a8c4e7a68860783b6e41151319e583b3c96c), dual-platform CI [`51744458719`](https://github.com/bbandcc/swe-agent-core/actions/runs/51744458719)); `C3` differs only by `local_retry_limit=2` vs `0`; strictly separate denominator from `6f3dcff` (`1/4`) and the CNY 4 ledger | **`C0` (`c222d8b`, separate denominator)**: **0/4 resolved** (`4/4 COMPLETED`, `edits: first 2, rejected 3`, **40% first-hit rate**, `4/4 CLEANED/owner_sealed`; observed requests `-25.86%` and conservative cost `-24.29%` vs `6f3dcff C0` in a single 4-task comparison; Sphinx landed an S1 edit — first among the four full C0 runs (ae5aca8/a74a82e/6f3dcff/c222d8b)). **`C3` (`c222d8b`, `local_retry_limit=2`, separate denominator)**: **0/4 resolved** (`4/4 COMPLETED`, `edits: first 1, corrected 2, rejected 1, retry_failed 2`, 16.67% first-hit rate, **50% (`2/4`) local self-correction conversion rate**, `4/4 CLEANED/owner_sealed`; Pylint self-corrected and landed in 8 requests with 10/10 P2P `PASSED` while 2/2 F2P remained `FAILED`; Astropy self-corrected and triggered S2 interception of 2 P2P regressions + 1 repair attempt before hitting the 20-request cap; 2/4 tasks hit 20 requests). Per protocol §3.3, `C3` consumed +14 requests and +CNY 0.075200 over same-commit `C0` without improving resolved count, so **R7a–R7d (including `C3`) remain OFF by default**; single-run 4-task observations (resolved counts fluctuating between `1/4` on `6f3dcff C0` and `0/4` here) are descriptive only and insufficient for causal attribution or statistical significance claims. | `C0`: 43 API requests (`108,074 / 7,886` tokens, `usage_coverage=1.0`, `held_microcny=0`), **CNY 0.279236**; `C3`: 57 API requests (`139,526 / 9,423` tokens, `usage_coverage=1.0`, `held_microcny=0`), **CNY 0.354436**; batch total **CNY 0.633672** within separate CNY 1.20 approved cap (CNY 0.566328 remaining; observed account balance `CNY 3.00 → 2.84 → 2.62`, delta `-CNY 0.38`, non-invoice two-decimal display; CNY 4 ledger SHA-256 `5d409781...080` untouched) | [docs/STATUS.md](docs/STATUS.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |

> **What is NOT claimed**: Passing deterministic unit tests, Mock graph controls, author environment calibrations, or small custom algorithm tasks does **not** prove general SWE-bench performance, hostile multi-tenant sandboxing, or Windows AppContainer recovery.

---

## Upstream Attribution & License

- **Upstream project**: [`langtalks/swe-agent`](https://github.com/langtalks/swe-agent) at commit `5946af4f57cba03761015837ad5f87ef5c8d99e9` — details in [UPSTREAM.md](UPSTREAM.md).
- **License**: MIT License — see [LICENSE](LICENSE).
