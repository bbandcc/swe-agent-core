# 架构设计、核心不变量与工程复盘

本文档面向工程评审与技术面试，系统梳理本项目的分层架构、确定性不变量、R6/R7 关键演进、真实排错复盘与证据边界。日常进度与历史交付快照请见 [docs/STATUS.md](STATUS.md) 与 [docs/NATIVE_RESEARCH.md](NATIVE_RESEARCH.md)。

---

## 1. 核心设计原则：模型提案，确定性代码裁决

本项目基于 `langtalks/swe-agent`（固定上游提交 `5946af4f`）演进，刻意保留 **LangGraph `Architect → Developer`** 的双角色分工，而非堆叠多 Agent 框架；核心工程投入集中在把“模型生成”与“状态变更 / 验收裁决 / 资源清理”彻底隔离：

```mermaid
flowchart TD
    Req["User Task + External RunConfig"] --> Arch["Architect Subgraph (agent/architect/)"]
    Arch -->|"ImplementationPlan (READY / NO_CHANGES)"| BaseVer["Baseline Verification (External VerificationSpec / UNVERIFIED)"]
    BaseVer --> Dev["Developer Subgraph (agent/developer/)"]
    Dev -->|"EditProposal + task_id"| Editor["S1 WorkspaceEditor / WorkspaceTransaction (begin -> stage* -> commit)"]
    Editor -->|"Atomic File Write + WriteIntent Reconcile"| PostVer["Post Verification (Same argv / shell=False)"]
    PostVer -->|"improved / verified"| Seal["Terminal Resource Seal (owner_sealed + WorkflowOutcome)"]
    PostVer -->|"regression or opt-in F2P (<= 2 repairs + stagnation check)"| Repair["File-Scoped repair_plan"]
    Repair --> Dev
    Dev -->|"REJECTED / NOOP / INVALID_PLAN"| FailSeal["Failed Terminal Seal (WorkflowOutcome.FAILED)"]
    PostVer -->|"verification_error / unfixable"| FailSeal
```

---

## 2. 六层确定性不变量（对应源码 Seam）

| 层级 | 公开 Seam / 核心模块 | 强制执行的不变量 | 明确不做 / 不宣称的边界 |
| :--- | :--- | :--- | :--- |
| **S1 编辑事务** | `agent/editing/`：`WorkspaceEditor.apply(proposal) -> EditResult`、`begin → stage* → commit` | 单文件事务仅在全部 `stage` 成功后写盘一次；强制校验 SHA-256 基线、唯一 `SEARCH/REPLACE` 匹配、UTF-8 与原换行符保留、净零 `NOOP` 显式拒绝、拒绝不推进。 | `SqliteSaver` 检查点不冒充跨文件原子事务；禁止模糊首次命中替换。 |
| **路径与工作区边界** | `agent/workspace/`：`WorkspacePathResolver`、`WorkspaceAccessPolicy` | 所有模型可调用的读写与检索工具统一经路径解析器；拒绝 `..`、越界绝对路径、符号链接、Windows junction 及祖先重解析点；POSIX 与 Windows 统一规范路径身份。 | 依赖操作系统路径语义，不宣称防范同权限宿主机恶意进程并发抢占。 |
| **S2 外部验收与有限修复** | `agent/verification/`：`VerificationSpec`、`VerificationRunner`、`RepairPolicy`、`agent/outcome.py` | 验证命令仅接受外部注入的结构化 `argv`（`shell=False`、有限正超时、workspace 内 `cwd`）；基线与修改后跑同组检查；无检查显式为 `UNVERIFIED`；Windows 超时采用有界 PID 树终止 + Job Object 兜底；所有图终点封口为明确 `WorkflowOutcome`（`PENDING` 不得泄露到 END）。 | 默认原生路径保持 `RepairPolicy.REGRESSION_ONLY`；不把 timeout / 配置缺失 / 执行错误当作通过；不宣称完全消除 OS 进程创建竞态。 |
| **S3 持久化、预算与安全** | `agent/runtime/`（`RunConfig`、`semantic_config_digest`、`KnownSecretFilter`）配合 `langgraph.checkpoint.sqlite.SqliteSaver` 与 `agent/editing/models.py:WriteIntent` | 运行目录与工作区强制不相交；启动/恢复前核验语义配置摘要并拒绝策略漂移；配置的美元费用上限、步数与墙钟限制；不确定外部结果触发 `STOP_ON_UNKNOWN` 不重放；已知凭据在轨迹与产物出口脱敏。 | 软件预算以模型供应商遵循公开协议与价目表为前提，保守估算不等同账单。 |
| **S4 有界检索与 R7 控制** | `agent/tools/`、`agent/common/tool_message_renderer.py`、`agent/architect/runtime.py`、`agent/developer/runtime.py` | 有界字面搜索 + 版本化 cursor、tree-sitter 多语言符号子集、目标文件 working 视图；R7 新增确定性历史观测折叠（`last_n_observations`）、可配置研究轮次（`research_round_limit`）、单文件事务内局部自纠（`local_retry_limit`）与可选有界 F2P 修复（`BOUNDED_F2P_FEEDBACK`），完整原始事件仍落盘不篡改。 | 默认保留全部观测、沿用图的研究轮次、局部重试为 0，仅修复回归；R8 阶段 A 实测五档均 0/4 且 `C1`–`C4` 费用高 26%–28%，按证据继续保持默认关闭，待修复离线瓶颈后复测。 |
| **S5 / R6 封闭原生评测** | `agent/evaluation/`：`NoTlsRunnerProfile`、`GenericNoTlsNativeRunner`、`NativeAdmission`、`NativeBaselineErrorPolicy`、`native_xarray4094.py` | 用封闭声明式 profile 替代逐题复制 runner，顶层 `agent/graph.py` 零单题硬编码；16 个 NoTLS profile 统一走 `SEALABLE_NOTLS_PROFILES` / `seal_terminal` 图终态封口；无通用 `trusted=True` 开关；容器 `--network none --read-only --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges`，且不含 gold patch 或凭据。 | 协作式 Docker 研究容器不冒充防伪多租户沙箱；Mock / 金补丁闭环不等同真实模型成绩；旧 Windows AppContainer 六入口保持代码级提前拒绝。 |

---

### R7 配置与恢复

`d4d50f2` 将四个开关统一纳入 `RunConfig`。通用持久化图、原生图、仓库图、Pilot 和 SWE-bench 图通过 `bind_graph_runtimes` 绑定 Architect 与 Developer 参数，并将 `repair_policy` 传入验证流程。原生图默认研究 1 轮，其余图默认不另设研究轮次上限。显式轮次为 1–4，局部重试为 0–2，仍受总预算约束。

`semantic_config_digest` 省略四项默认值，保持 v7 兼容。观测窗口 `None` 保留全部，`0` 折叠全部，摘要不同。恢复校验同时核对请求与已持久化的配置身份，使用新策略重算请求摘要也无法恢复旧运行。

## 3. 真实工程排错与架构演进复盘（来自实际提交与失败原件）

本项目保留全部历史失败与退化原件，以下 6 个典型工程案例体现了“先用实证暴露根因，再用确定性约束收口”的方法论：

1. **`django__django-13768` 6,510 条目目录树导致租约超时（727.42s 失败 → 770.2s 双次通过）**
   - **现象**：首次真机 Docker 闭环在 `lease_limit_seconds=600` 下触发 `cleanup_seal_failed`（失败原件永久保留在本地 `R6_REAL_DOCKER_CLOSURE_REPORT.json` 的 `prior_failed_control_preserved`）。
   - **根因**：`django__django-13768` 源码树含 6,510 个条目（4,090 文件 + 2,420 目录），旧版 `repository_observer.py:capture_tree` 与 `repository_candidate.py:_capture` 逐条调用 `WorkspacePathResolver._resolve`，叠加单次尝试多次重扫，拖垮了租约窗口。
   - **修复**：提交 `d20e3ab` 改为单次根祖先校验 + `os.scandir` + `O(#dirs)` 遍历前后目录 inode 对账 + 预/后读 `fstat` + POSIX `\` 拒绝，安全语义等价且树哈希逐比特一致（`6f7cd7d114230413`），配合调优后的 Django 租约窗口（1800s）以 `770.2s` 通过双次观测；随后 Codex 在 `3022088` 进一步加固目录枚举身份绑定与祖先重解析点拒绝。
2. **`django__django-15252` 与 `sympy__sympy-18835` 基线 `ERROR` 污染问题**
   - **现象**：严格二元日志契约拒绝任何 `ERROR` 状态，但两题官方基线在未修复前天然产生预期 `ERROR`（Django 15252 还附带重复 traceback 标题干扰 `django` 解析器）。
   - **修复**：不放松全局解析器，而是引入封闭白名单 `NativeBaselineErrorPolicy`（仅限两题固定 `row_sha256` 的指定 F2P 用例，在 `baseline` 阶段允许 `ERROR`，`post` 阶段仍须严格 `PASSED`）及 `project_django15252_baseline_log` 严格投影，真机 Docker 实跑通过。
3. **`pydata__xarray-4094` 编译扩展与 `/tmp:noexec` 冲突**
   - **现象**：镜像内置 `pandas 1.5.3` 存在 4 项额外 categorical 兼容失败（非 F2P/P2P，862 项 P2P 本身均通过，但触发严格解析器 `unexpected_failure` 拒绝）；兼容版 `pandas-1.4.4` 含 C 扩展 `.so`（1,510 文件 / 38.8 MB），既不能解压到 `noexec` 的 `/tmp`，也不应放宽全局容器挂载限制。
   - **修复**：新增封闭模块 `agent/evaluation/native_xarray4094.py`（`bd1f5c3`），仅允许 `XARRAY4094` 将经树哈希校验（`b727bc7d...`）的目录以 `readonly,bind-propagation=rprivate` 挂载到 `/trusted-pandas`，并在容器 `GO` 前核验 `/proc/1/mountinfo`（含 `ro`、无 `rw`/`noexec`）及运行前后树哈希；其他 profile 传入直接抛出 `xarray4094_pandas_only`。
4. **`sympy__sympy-20590` 首个真实协作试点因 16 KiB 请求体守卫本地拒绝**
   - **现象**：5 次请求后第 6 次请求累积历史达 18,070 字节，触发本地 16,384 字节预算守卫拒绝（0/1 解决，保守估算 0.023350 元，原件保留）。
   - **启示**：证明无界上下文累积会直接耗尽预算，直接促成了 R7a（`last_n_observations` 确定性观测折叠，不增加模型调用）与 R7b（分层定位）设计。
5. **Windows AppContainer A3 hardlink/DACL 缺陷主动撤回**
   - **现象**：隔离矩阵实测发现 A3 hardlink/DACL 安全缺陷。
   - **决策**：不掩盖、不降级断言，直接在代码中对六大旧 Windows AppContainer 入口做提前拒绝，将独立 Windows 实验室恢复后置为独立专题，避免污染 Linux 生产主线与 CI 信号。
6. **R8 阶段 A 真实模型五档对照（21 题、`¥1.378520`）暴露的两项实证瓶颈**
   - **现象**：首次在 `e2871f3` 实跑 `C0` 时发现单题触限误中止整档（立即停跑并保留原件 `¥0.089410`，`ae5aca8` 最小修复并通过双平台 CI `51321975911`）；完整复跑 `C0`–`C4`（20/20 `COMPLETED`、`CLEANED/owner_sealed`、零基建故障、零错误接受）后，五档 `resolved` 均为 `0/4` 且 `C1`–`C4` 费用高于 `C0` 26%–28%。
   - **根因**：① `TRIAL_LIMIT_MICROCNY`（`¥0.20`）扣除单请求保守预留 `RESERVE_MICROCNY`（`¥0.114688`）后每题仅能花 `¥0.085312`，12/20 题未进入 post 验证或 `C4` F2P 修复即熔断；② 5/20 题在 4–6 请求即因 `model_output_invalid` 提前终止；③ 3/20 题被 S1 原子编辑护栏拒收且未破坏 P2P。
   - **决策**：拒绝盲目默认开启 R7a–R7d，暂缓阶段 B 16 槽消耗，先离线攻克结构化输出稳定性和保守预留/单题额度配比两项根因。

---

## 4. 一键零费用本地复现

```powershell
# 1. 锁定依赖安装
uv sync --locked

# 2. 零 API Key 确定性 S1 事务演示（4 场景：两阶段原子提交 / 过期哈希 / 歧义匹配 / 净零 NOOP）
uv run --locked python -m scripts.demo_s1_editor

# 3. 完整支持套件与静态编译门禁
uv run --locked python -m tests.test_s5d2_ci_contract --suite unittest
uv run --locked python -m tests.test_s5d2_ci_contract --suite pytest
uv run --locked python -m unittest tests.test_s5d1_installation
uv run --locked python -m compileall -q agent tests
```

---

## 5. 三类结论严格分界（截至 2026-12-23）

| 结论类别 | 当前可证实事实 |
| :--- | :--- |
| **源码已确认** | S1–S5 核心闭环、R6 声明式执行器收敛（20/20 固定 SWE-bench 基准全覆盖，零顶层单题硬编码）、R7a–R7d 四项离线机制及 R8 单臂对照派发器（`525a8e5` / `ae5aca8`）均已落盘并通过代码级隔离约束。 |
| **测试已验证** | 脱敏公开快照 [`e263146`](https://github.com/bbandcc/swe-agent-core/commit/e2631460b2a759e6c4c58cefa2aab20f2db3358d)（对应 `ae5aca8`）已通过 GitHub Actions Ubuntu + Windows 双平台托管 CI [`51321975911`](https://github.com/bbandcc/swe-agent-core/actions/runs/51321975911)（`ubuntu-latest` `8m 38s` + `windows-latest` `16m 58s`，0 失败），前序 `51296350101` 与 `51007684212`（含原始字节日志归档）亦双平台通过，详见[验证状态](STATUS.md)。此前 7 题与 R6.3 的 13 题累计覆盖 **20/20**，R6.3 全部 **13/13 题**已在本地 Linux Docker `29.8.2` 通过真实生产图 + SQLite + `owner_sealed` 终态清理闭环（0 付费模型请求）。R8 阶段 A 独立 4 题五档真实模型对照（`C0`–`C4`，`ae5aca8` 20/20 `COMPLETED` + `e2871f3` 保留首轮 1/4，累计 21 题 / 206 请求 / 峰值保守估算 `¥1.378520`）达成 `21/21 CLEANED/owner_sealed` 与零基建故障，但五档 `resolved` 均为 `0/4`，据此继续保持 R7a–R7d 默认关闭。 |
| **仍待实验 / 未完成** | ① 离线修复阶段 A 实测暴露的两大瓶颈（12/20 题单题有效预算 `¥0.085312` 熔断、5/20 题 `model_output_invalid`）；② 原 4 元 20 题账本仍为 4 槽已占（3 题实调、0/3 解决，SHA-256 `5d409781...` 未变）、16 槽未用，待瓶颈修复并重验后再决策阶段 B；③ 独立 Windows 实验室隔离安全恢复继续后置。 |
