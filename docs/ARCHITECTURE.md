# 架构设计、核心不变量与工程复盘

本文档面向工程评审与技术面试，系统梳理本项目的分层架构、S1–S5/R8 确定性控制面不变量、R6/R7/R8 关键演进、真实排错复盘、消融裁决与证据边界。日常验证快照请见 [docs/STATUS.md](STATUS.md)，原生 SWE-bench 边界与 16 题逐题证据请见 [docs/NATIVE_RESEARCH.md](NATIVE_RESEARCH.md)，总路线图请见 [MASTER_PLAN.md](../MASTER_PLAN.md)。

---

## 1. 核心设计原则：模型提案，确定性代码裁决

本项目基于 `langtalks/swe-agent`（固定上游提交 `5946af4f`）演进，刻意保留 **LangGraph `Architect → Developer`** 的双角色分工，而非堆叠多 Agent 框架；核心工程投入集中在把“模型生成”与“状态变更 / 预算准入 / 验收裁决 / 资源清理”彻底隔离：

```mermaid
flowchart TD
    subgraph Core["通用 LangGraph 工作流 (agent/graph.py)"]
        Req["User Task + External RunConfig (v7 Digest)"] --> Arch["Architect Subgraph (agent/architect/)"]
        Arch -->|"ImplementationPlan (status=ready 或 status=no_changes 空计划)"| BaseVer["Baseline Verification (External argv / none)"]
        BaseVer -->|"verification_error / EVIDENCE_INSUFFICIENT"| Fail["WorkflowOutcome.FAILED"]
        BaseVer -->|"基线通过 / 无检查 (UNVERIFIED)"| Dev["Developer Subgraph (agent/developer/)"]
        Dev -->|"status=ready: Strict Single SEARCH/REPLACE -> EditProposal + task_id"| Editor["S1 WorkspaceEditor / WorkspaceTransaction (begin -> stage* -> commit)"]
        Editor -->|"Atomic Single Commit (+ WriteIntent Reconcile) / REJECTED / NOOP"| PostVer["Post Verification & Finalize (External argv / none)"]
        Dev -->|"status=no_changes (零写盘) / INVALID_PLAN"| PostVer
        PostVer -->|"regression 或可选 F2P (COMPLETED, max 2 repairs + 停滞检测)"| Repair["File-Scoped repair_plan"]
        Repair --> Dev
        PostVer -->|"verification_error / EVIDENCE_INSUFFICIENT / unfixable (优先级高于 NO_CHANGES)"| Fail
        PostVer -->|"developer FAILED (REJECTED / NOOP / INVALID_PLAN)"| Fail
        PostVer -->|"developer NO_CHANGES (无验证错误)"| NoChg["WorkflowOutcome.NO_CHANGES"]
        PostVer -->|"developer COMPLETED + 无检查配置"| Unver["WorkflowOutcome.UNVERIFIED"]
        PostVer -->|"developer COMPLETED (improved / verified / pre_existing)"| Done["WorkflowOutcome.COMPLETED"]
    end

    subgraph R8["R8 评测验收外层控制面 (agent/evaluation/，按需接入)"]
        Spend["SettledTrialTransport + External SlotLedger (16 KiB / Dynamic Reserve / UNKNOWN Fail-Closed)"]
        Docker["Pinned Docker Evaluator (13 GenericNoTls incl. XARRAY4094 pandas_root + 3 Specialized in main16 / 7 in all 20)"]
        Seal["Terminal Resource Seal (main16 16 可封口 profile: 16/16 CLEANED/owner_sealed + 13/16 checked_sha256==final_sha256)"]
    end

    Dev -.->|"R8 HTTP Admission & Spend Gate"| Spend
    BaseVer -.->|"R8 Native Runner Injection"| Docker
    PostVer -.->|"R8 Native Runner Injection"| Docker
    Docker -.->|"Finally / seal_terminal (main16 16 profiles)"| Seal
```

---

## 2. 六层确定性不变量与 R8 控制面（对应源码 Seam）

| 层级 | 公开 Seam / 核心模块 | 强制执行的不变量 | 明确不做 / 不宣称的边界 |
| :--- | :--- | :--- | :--- |
| **S1 编辑事务** | `agent/editing/`：`WorkspaceEditor.apply(proposal) -> EditResult`、`begin → stage* → commit`；`agent/developer/editing.py`：`DeveloperEditExecutor` | 严格单块 `SEARCH/REPLACE` 解析（9 类无密子码 `SearchReplaceParseErrorCode`）；单文件事务仅在全部 `stage` 成功后写盘一次；强制校验 SHA-256 基线、唯一精确匹配、UTF-8 与原换行符保留、净零 `NOOP` 显式拒绝、拒绝不推进。 | `SqliteSaver` 检查点不冒充跨文件原子事务；禁止模糊首次命中替换。 |
| **路径与工作区边界** | `agent/workspace/`：`WorkspacePathResolver`、`WorkspaceAccessPolicy` | 所有模型可调用的读写与检索工具统一经路径解析器；拒绝 `..`、越界绝对路径、符号链接、Windows junction 及祖先重解析点；POSIX 与 Windows 统一 `os.path.normcase` 规范路径身份。 | 依赖操作系统路径语义，不宣称防范同权限宿主机恶意进程并发抢占。 |
| **S2 外部验收与有限修复** | `agent/verification/`：`VerificationSpec`、`VerificationRunner`、`RepairPolicy`、`agent/outcome.py` | 验证命令仅接受外部注入的结构化 `argv`（`shell=False`、有限正超时、workspace 内 `cwd`）；基线与修改后跑同组检查；无检查显式为 `UNVERIFIED`；Windows 超时采用有界 PID 树终止 + Job Object 兜底；所有图终点封口为明确 `WorkflowOutcome`（`PENDING` 不得泄露到 END）。 | 默认与原生路径保持 `RepairPolicy.REGRESSION_ONLY`；不把 timeout / 配置缺失 / 执行错误当作通过；不宣称完全消除 OS 进程创建竞态。 |
| **S3 持久化、上下文预算与防失控账本** | `agent/runtime/`（`RunConfig`、v7 `semantic_config_digest`、`KnownSecretFilter`）、`SqliteSaver`、`WriteIntent`、`agent/evaluation/repository_runtime.py`、`pilot_spend.py`、`trial_spend.py`、`r8_controls.py` | 上下文与输入硬上限：`MAX_VALUES_BYTES=8192`、`FILE_VIEW_BYTES=2048`、`OBSERVATION_BYTES=2048`、`16 KiB`（`16,384 B`）规范 HTTP 包络（`INPUT_TOKENS=49,152`、`OUTPUT_TOKENS=2,048`）；单题上限 `TRIAL_LIMIT_MICROCNY=200,000`（`¥0.20`）与 `MAX_REQUESTS=20`；按请求上界动态预留 + `RESERVE_MICROCNY=114,688`（`¥0.114688`）启跑预留门；任何传输/审计不确定立即 `UNKNOWN` fail-closed（`STOP_ON_UNKNOWN` / `TRIAL_UNKNOWN_STOP`）；外部 `SlotLedger`（`BatchJournalLock` + `os.fsync`）成对落盘 `CLAIMED`/`FINISHED` 并执行跨批共享止损（`global_budget_microcny`）。 | 软件预算以供应商遵循公开协议与价目表为前提，峰值保守估算不等同供应商精确账单。 |
| **S4 有界检索与 R7 开关（默认全关）** | `agent/tools/`、`agent/common/tool_message_renderer.py`、`agent/architect/runtime.py`、`agent/developer/runtime.py` | 有界字面搜索 + 版本化 cursor、按行号与符号精准读段、tree-sitter 多语言符号子集、`MATCH_AMBIGUOUS` 消歧上下文、`NOOP` 非空诊断；R7 新增 `last_n_observations`、`research_round_limit`、`local_retry_limit` 与 `BOUNDED_F2P_FEEDBACK`，完整原始事件仍落盘不篡改。 | `ae5aca8` 五档与 `c222d8b` `C0/C3` 消融实证均未带来解决数净收益（`C3` 虽达 50% 自纠转化但多花 14 请求 / `¥0.075200` 且仍 `0/4`），按协议 §3.3 全部保持默认关闭。 |
| **S5 / R6 / R8 封闭原生评测** | `agent/evaluation/`：`NoTlsRunnerProfile`、`GenericNoTlsNativeRunner`、`NativeBaselineErrorPolicy`、`native_xarray4094.py`、`r8_native.py`、`r8_runner.py` | 20/20 固定 SWE-bench 任务全部接入生产图与 SQLite（全 20 题为 **13 通用执行器 + 7 专用具体执行器**，其中 `main16` 的 16 个可封口 profile 统一走 `SEALABLE_NOTLS_PROFILES` / `seal_terminal`，另 4 个历史具体执行器在 `NativeAdmission.finalize_resources` 返回 `None`，顶层 `agent/graph.py` 零单题硬编码）；R8 `main16` 为 **13 个通用执行器**（`GenericNoTlsNativeRunner`，含带 `pandas_root` `/trusted-pandas` 投影校验的 `XARRAY4094` 及 `django-15252`/`sympy-18835` 基线专属 `ErrorPolicy`）+ **3 个专用具体执行器**（`NativeFlask5063Runner`、`NativeSympy14308Runner`、`NativeXarray4493Runner`）；容器 `--network none --read-only --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges`，不含 gold patch 或凭据。 | 协作式 Docker 研究容器不冒充防伪多租户沙箱；Mock / 金补丁闭环不等同真实模型成绩；旧 Windows AppContainer 六入口保持代码级提前拒绝。 |

---

### R11 编辑和验证边界

- **验证**。基线与后置均先判执行异常，再判报告缺失。原生后置用例缺失或 ERROR 只有在执行完成、身份与源码一致、清理封口且拒收收据绑定成功时，才作为候选拒收继续批次。该题 `accepted=false`、`resolved=false`，不累计基建故障。连续相同基建故障仍停批，清理或审计缺证立即停批。
- **请求与事务**。按剩余文件的原子步数预留编辑请求。请求用尽时终止未完成计划，保留已提交文件进入后置验证。重试须有余额，单步 NOOP 未纠正则整份当前文件不提交。测试通过也不能验收失败计划。
- **上下文**。编辑提示把工具调用和证据合为一条不可信用户消息。匹配失败先找 SEARCH 中唯一的完整行，再用目标文件调研窗口或文件头。修复反馈保留局部片段，转义后最多 1,024 B。两角色均可缩减目录树，保留完整范围头和任务，总输入仍限 8,192 B。
- **解析**。只忽略标记两端的空格和制表符。仅在两侧七字符标题及七等号下划线逐字对应时排除这些下划线，歧义仍拒绝。格式纠错和 C3 按解析子码提示。C0 默认与 C0–C6 配置摘要不变，离线测试只验证机制。

### 截断与清理证据

Architect 和 Developer 将 SDK 的 `LengthFinishReasonError` 和返回消息的 `finish_reason=length` 统一记为 `model_output_truncated`。当前题失败，不执行工具、不应用截断编辑、不触发格式纠错。传输层按原请求结算一次，推理 token 已含在输出中。无法核实费用时保留预留并停止批次。

放行前按原所有者令牌、身份和期限核对磁盘租约，并将 SQLite 末条 checkpoint、RunRecord 的身份、配置、预算和终态与本次运行交叉核对。Architect 在基线前失败可以没有观察；已有一次基线观察时仍须绑定原始收据。证据一致才记录 `CLEANED/owner_sealed`。缺证或最终文件指纹读取失败时保留原失败原因，在 `audit_issues` 中记录问题并停机。已封口的受控失败仍计入分母，后续题继续执行原准入检查。离线回归见 [截断测试](../tests/evaluation/test_r8_truncation.py) 和 [终态故障注入](../tests/evaluation/test_r8_terminal.py)。

### Architect 单变量实验（默认关闭）

`scripts/r8_ablation.py --dry-run --arm C10` 可离线查看策略。默认仍为 C0。C7–C10 分别与 C6 对照，均开启思考，不增加重试。原有已结算计划格式错误仍允许一次纠正，截断不纠正。每题最多 20 请求、200000 微元，四题总上限 800000 微元。合成测试仅验证机制，真实截断率和解决率待评估。

| 档位 | 唯一变化 |
| --- | --- |
| C7 | 假设检查只判断相关性、是否重复并给简短理由。 |
| C8 | 精简计划提示，与 `extract_implementation_plan.md` 和 `PlanStatus` 契约一致：仅当目标行为已完全实现于仓库时返回 `no_changes`，不得以 `no_changes` 报告调研缺口；其余情况基于已核实文件与符号输出最小 `ready` 原子编辑计划，并保留 `validate_repository_plan` 对 `no_changes` 的不可重试拒收不变量。 |
| C9 | 仅压缩 Architect 的工具视图。搜索结果与文本镜像完全相同时保留结构化结果。读取按路径、视图、版本、总字节数分组，核对哈希和实际重叠字节，较早片段可引用较新完整页。保留调用、定位、截断和不可信标记。原始记录和 Developer 输入策略不变。 |
| C10 | 仅计划提取上限 6144，其余 4096。启跑按最坏请求预留 147456 微元。阶段由代码绑定，工厂、请求和结算按同一阶段核对。 |

新档位按 Architect 节点名报告用量，Developer 沿用 `research` 和 `edit`。历史档位保留 architect 汇总和原语义摘要。Architect 结构化节点（`plan_next_step`、`check_research_step` 及 `compact_check`）统一要求仅通过结构化工具调用返回对象，移除冲突的纯文本 Markdown 分节模板；`invoke_structured` 零隐藏重试、保留完整用量与摘要，并以固定无密原因码（`missing_tool_call`、`invalid_tool_call`、`unexpected_tool_call`、`schema_validation_error`、`empty_structured_output`）归类为 `MODEL_OUTPUT_INVALID`。截断依旧失败，费用未知仍停批。离线用例见 [图与请求](../tests/evaluation/test_r10_architect.py)、[证据投影](../tests/evaluation/test_r10_evidence.py) 和 [预算边界](../tests/evaluation/test_r10_spend.py)。

### R7 配置与 v7 语义摘要兼容性

`d4d50f2` 将四个开关统一纳入 `RunConfig`。通用持久化图、原生图、仓库图、Pilot 和 SWE-bench 图通过 `bind_graph_runtimes` 绑定 Architect 与 Developer 参数，并将 `repair_policy` 传入验证流程。原生图默认研究 1 轮，其余图默认不另设研究轮次上限。显式轮次为 1–4，局部重试为 0–2，仍受总预算约束。

`semantic_config_digest` 省略四项默认值，保持 v7 兼容：通用夹具默认 `RunConfig` v7 摘要为 `a46a98fdac455c473936eeef26b1b5bf44b5873a37256042833f26f071f4c2ba`（`tests/runtime/test_config_semantics.py`），而 R8 `C0` 实际评测配置（`deepseek-v4-flash`、`max_output_tokens=2048`、`max_steps=100`、`timeout_seconds=1100.0`、R7 全关）的 v7 摘要为 `948b5b801dfecc29209c2e2be63e833676dd701b2cf306f92f51e41548dcb4b5`（简称 `948b5b80...b4b5`）。观测窗口 `None` 保留全部，`0` 折叠全部，摘要不同。恢复校验同时核对请求与已持久化的配置身份，使用新策略重算请求摘要也无法恢复旧运行。

---

## 3. 真实工程排错、R8 演进与消融复盘（来自实际提交与失败原件）

本项目保留全部历史失败与退化原件，以下 8 个典型工程案例完整呈现“先用实证暴露根因，再用确定性约束收口，按证据决策开关”的方法论：

1. **`django__django-13768` 6,510 条目目录树导致租约超时（727.42s 失败 → 770.2s 双次通过）**
   - **现象**：首次真机 Docker 闭环在 `lease_limit_seconds=600` 下触发 `cleanup_seal_failed`（失败原件已归档）。
   - **根因**：源码树含 6,510 个条目（4,090 文件 + 2,420 目录），旧版 `capture_tree` / `_capture` 逐条解析路径并多次重扫拖垮租约窗口。
   - **修复**：`d20e3ab` 改为单次根祖先校验 + `os.scandir` + `O(#dirs)` 遍历前后目录 inode 对账 + 预/后读 `fstat` + POSIX `\` 拒绝，树哈希逐比特一致（`6f7cd7d114230413`），`3022088` 进一步绑定目录枚举身份并拒绝祖先重解析点。
2. **`django__django-15252` 与 `sympy__sympy-18835` 基线 `ERROR` 污染问题**
   - **现象**：严格二元日志契约拒绝任何 `ERROR` 状态，但两题官方基线在未修复前天然产生预期 `ERROR`（Django 15252 附带重复 traceback 标题干扰 `django` 解析器）。
   - **修复**：引入封闭白名单 `NativeBaselineErrorPolicy`（仅限两题固定 `row_sha256` 的指定 F2P 用例，在 `baseline` 允许 `ERROR`，`post` 仍须严格 `PASSED`）及 `project_django15252_baseline_log` 严格投影。在后续 `main16` 真机评测中，两题补丁落盘后失败机制各不相同：`django__django-15252`（`B3.2`）后置验证用例结果缺失/不完整（全部 `2` 项 F2P 与 `34` 项 P2P 呈 `NOT_RUN`、`checked_sha256=""`），而 `sympy__sympy-18835`（`B3.4`）后置 `test_uniq` 仍报未准入 `ERROR`（`NativeBaselineErrorPolicy` 不放行后置 `ERROR`、`f2p/p2p` 呈 `NOT_RUN`、`checked_sha256=""`）；两题均由确定性门禁判为 `native_verification_error` / `EVIDENCE_INSUFFICIENT`（`audit_issues=["native_audit_inputs_invalid"]`），实现零误收。
3. **`pydata__xarray-4094` 编译扩展与 `/tmp:noexec` 冲突**
   - **现象**：镜像内置 `pandas 1.5.3` 存在 4 项额外 categorical 兼容失败；兼容版 `pandas-1.4.4` 含 C 扩展 `.so`（1,510 文件 / 38.8 MB），不能解压到 `noexec` 的 `/tmp`，也不应放宽全局容器限制。
   - **修复**：新增封闭模块 `agent/evaluation/native_xarray4094.py`（`bd1f5c3`），仅允许 `XARRAY4094` 将经树哈希校验（`b727bc7d...`）的目录以 `readonly,bind-propagation=rprivate` 挂载到 `/trusted-pandas`，在容器 `GO` 前核验 `/proc/1/mountinfo` 与运行前后树哈希；非 `XARRAY4094` 传入即拒绝 `xarray4094_pandas_only`。
4. **`sympy__sympy-20590` 首个真实协作试点因 16 KiB 请求体守卫本地拒绝**
   - **现象**：5 次请求后第 6 次请求累积历史达 18,070 字节，触发本地 16,384 字节守卫拒绝（0/1 解决，保守估算 `¥0.023350`，原件保留）。
   - **启示**：证明无界上下文累积会直接触发本地超限拒发（pre-dispatch local limit rejection），直接推动了上下文窗口投影与确定性历史折叠机制。
5. **Windows AppContainer A3 hardlink/DACL 缺陷主动撤回**
   - **现象**：隔离矩阵实测发现 A3 hardlink/DACL 安全缺陷。
   - **决策**：不掩盖、不降级断言，在代码中对六大旧 Windows AppContainer 入口做提前拒绝，将独立 Windows 实验室恢复后置为独立专题。
6. **R8 阶段 A 固定 4 题三版迭代（`ae5aca8` 0/4 → `a74a82e` 0/4 → `6f3dcff` `1/4` 破零）**
   - **现象与修复路径**：`ae5aca8` 五档均 `0/4`（`r8_runner` 取单题上限与档内剩余的较小值，12/20 次静态预留触限中 **8 次超过单题阈值 `¥0.085312`**——并非单题硬花费上限，如 `sklearn` 已结算至 `¥0.088026` 后拒发下一请求——另 **4 次为 `C1`–`C4` 的 Astropy（分别花费 `¥0.035302`/`¥0.062790`/`¥0.067704`/`¥0.053188`）因档内余额不足触发静态预留拒发**；5/20 题 `model_output_invalid`）→ `8af5144` / `a74a82e` 改为按请求上界动态预留与单次计划格式纠错，清零 `model_output_invalid`（`2/4 → 0/4`）与固定预留早停（`1/4 → 0/4`），同时暴露出 5 项结构性瓶颈（伪工具调用空耗、冲突 prompt、仅见文件头 `2048B`、单轮研究锁错文件、`8192B` `ORIGINAL_TASK_LIMIT`）→ `6f3dcff` 离线一次性修复上述 5 项根因，在 `C0` 上实现 `4/4` 到达 S1 `WorkspaceEditor.stage`、S1 首击命中率 `57.1%`（`4/7`）并**端到端解出 `scikit-learn__scikit-learn-13142`**（12 请求、`¥0.075654`、`2/2` F2P 转绿 + `54/54` P2P 全过、`accepted=true`、`audited=true`）。
7. **R8 `c222d8b` `C0` vs `C3` 双档对照：为何 `50%` 自纠转化后仍保持 `R7a–R7d` 默认关闭**
   - **现象**：`c222d8b` 落地按行号/符号精准读段、`MATCH_AMBIGUOUS` 消歧上下文与 `NOOP` 诊断（`1,304/1,304` 双套件、CI `51744458719`）。同 4 题实跑中，`C0` 请求数由 `58 → 43`（`-25.86%`）、保守费用由 `¥0.368820 → ¥0.279236`（`-24.29%`）；`C3`（唯一差异 `local_retry_limit=2`）跑出 `50%`（`2/4`）局部编辑自纠转化率并在 Astropy 上触发 S2 拦截 2 项 P2P 回归与 1 轮修复，但同提交较 `C0` 多消耗 `+14` 请求与 `+¥0.075200` 且解决数均为 `0/4`。
   - **决策**：严格遵循消融协议 §3.3，无净收益不盲目开默认，**维持 `R7a–R7d`（含 `C3`）默认关闭**；不跨版本合并分母，也不对单次 4 题波动做统计显著性外推。
8. **R8 `34fa73d` `main16` 16 题冻结分批主评测（`B1`–`B4`，`C0`：`1/16 = 6.25%`）**
   - **实证结果**：`34fa73d`（Wave 7D 本地门禁 `1,316/1,316`、公开快照 [`1523ccb`](https://github.com/bbandcc/swe-agent-core/commit/1523ccb30c70f68adcfbff5d46633555b276be16)、双平台 CI [`51778143262`](https://github.com/bbandcc/swe-agent-core/actions/runs/51778143262)）在 R8 `C0` 同一 `semantic_config_digest`（`948b5b80...b4b5`）与跨批共享止损账本 `SlotLedger` 下顺序完跑全部 16 个未用槽：`4/4` 批 `COMPLETED`、**`1/16`（`6.25%`）解出**（`astropy__astropy-6938` 7 请求、`¥0.033738`、`2/2` F2P + `11/11` P2P、`accepted=true`、`audited=true`）、`207` 请求、保守 `¥1.288914`（批准 `¥2.40` 余 `¥1.111086`）、**`13/16` 完成 `checked_sha256 == final_sha256` 字节审计比对（`B3.2`/`B3.4`/`B4.3` 的 `checked_sha256` 为空）、`16/16 CLEANED/owner_sealed` 清理封口**、32 行 `main16-slots.jsonl` 闭合、13 通用（含带 `pandas_root` 的 `XARRAY4094`）+ 3 专用执行器（`FLASK5063`/`SYMPY14308`/`XARRAY4493`）零基建崩溃、0 误收、0 `UNKNOWN` 账本项。
   - **15 道未解题互斥分布（`8 + 3 + 2 + 1 + 1 = 15`）**：`8` 题 Developer 编辑拒收或净零 `NOOP` 未落盘（`5` 块解析拒收 + `1` `MATCH_AMBIGUOUS` + `1` `MATCH_NOT_FOUND` + `1` `NOOP`，P2P `100%` 全过）、`3` 题落盘后 P2P `100%` 全过但 F2P 未过、`2` 题落盘后置验证判 `native_verification_error` / `EVIDENCE_INSUFFICIENT`（`django-15252` 后置验证用例结果缺失/不完整、`sympy-18835` 后置仍抛未准入 `ERROR`，均零误收）、`1` 题落盘触发 `2` 项 P2P 回归经 S2 拦截修复后在满 20 请求后遇 `COMBINED_INPUT_LIMIT` 零费预拒（`flask-5063`）、`1` 题在编辑阶段触达 `20` 请求上限（`sympy-14308`）。

---

## 4. 一键零费用本地复现

```powershell
# 1. 锁定依赖安装
uv sync --locked

# 2. 零 API Key 确定性 S1 事务演示（4 场景：两阶段原子提交 / 过期哈希 / 歧义匹配 / 净零 NOOP）
uv run --locked python -m scripts.demo_s1_editor

# 3. 完整支持套件（183 目标）与静态编译门禁
uv run --locked python -m tests.test_s5d2_ci_contract --suite unittest
uv run --locked python -m tests.test_s5d2_ci_contract --suite pytest
uv run --locked python -m unittest tests.test_s5d1_installation
uv run --locked python -m compileall -q agent tests
```

R11 收紧控制面校验及编辑解析重试。R12 在修复研究阶段只传入不可信状态摘要与匿名用例 ID。局部片段放不下时整体省略，反馈转义后最多 1,024 B，模型输入值合计最多 8,192 B。行号或符号定位的 2,048 B 文件窗口最多预留四分之一给上文，显式字节读仍从指定偏移开始。

C11 仅显式启用，组合两轮 Architect 研究和重叠证据压缩，关闭思考，输出上限 2,048 tokens。C0–C11 的配置摘要保持不变。离线重叠读页样例仅验证保留线索，不能推断解题率。

针对 `feaaba3` C0 早停暴露的两项底层缺陷，离线收紧两处边界：① Windows 下 `freeze_candidate` 的 staging 目录原子重命名仅对瞬时权限/共享锁（`PermissionError`、`winerror` 为 `5`/`32`/`33`）执行有界递增短重试（默认最多 5 次、支持测试注入零延迟 sleeper），绝不对 `FileExistsError`/`FileNotFoundError`/符号链接或安全拒绝重试，耗尽后完整清理 staging，并在快照结果与 `GenericNoTlsNativeRunner` 中保留无密无路径的代码自有错误子码；② 后置或基线验证在容器创建前失败（如 `freeze_candidate` 失败）时，仅当锁定读取的已封口磁盘租约 `owner/lease.json` 证明 `closed=true`、`cleanup_complete=true`、`creation_in_flight=false`、`creation_unknown=false`、全部容器已移除、`terminal_seal.owner==owner` 且已记录容器数与已签发回执数一致时，才准确呈报 `CLEANED/owner_sealed` 与 `uncreated_terminal_verification_error`（同时保持 `accepted=false`、`resolved=false`、`infra_error=native_verification_error` 绝不误收），反向凡已创建容器缺回执、未封口或存在残留仍严格报 `native_binding_conflict` 与 `cleanup=UNKNOWN/cleanup_unsealed`。

实现与单测入口见 [scripts/demo_s1_editor.py](../scripts/demo_s1_editor.py) 与 [tests/test_s5d2_ci_contract.py](../tests/test_s5d2_ci_contract.py)。

---

## 5. 三类结论严格分界（截至 2026-12-25）

| 结论类别 | 当前可证实事实 |
| :--- | :--- |
| **源码已确认** | S1–S5 核心闭环、R6 声明式执行器收敛（20/20 固定 SWE-bench 全覆盖，零顶层单题硬编码）、R7a–R7d 四项离线机制（v7 摘要绑定、默认全关）以及 R8 分批派发器、跨批 `SlotLedger` 止损与四题特化执行适配（`34fa73d`）均已落盘并通过代码级隔离约束。 |
| **测试已验证** | 私仓基线 `34fa73d`（Wave 7D 本地双套件各 `1,316/1,316` 通过）对应的脱敏公开快照 [`1523ccb`](https://github.com/bbandcc/swe-agent-core/commit/1523ccb30c70f68adcfbff5d46633555b276be16)（Wave 7E 公开快照 418 文件）已通过 GitHub Actions `ubuntu-latest`（job `160071055356`）+ `windows-latest`（job `160071055096`）双平台托管 CI [`51778143262`](https://github.com/bbandcc/swe-agent-core/actions/runs/51778143262)（前序 `51744458719` / `51722581519` / `51634980804` / `51321975911` 亦均双端通过）。20/20 任务均通过零模型费用本地 Linux Docker 原图闭环。真实模型独立分母实证包括：Stage A 固定 4 题面板各版（`ae5aca8` 5 档 `0/4` → `a74a82e` `0/4` → `6f3dcff` `1/4` 解出 `sklearn-13142` → `c222d8b` `C0/C3` 各 `0/4`，`C3` 50% 自纠但费增未增解出数，R7 保持默认 OFF）及 `34fa73d` `main16` 16 题主评测（**`1/16 = 6.25%`** 解出 `astropy__astropy-6938`、`207` 请求、保守 `¥1.288914`、`16/16 CLEANED/owner_sealed`、零误收、零 `UNKNOWN`）；原 4 元冻结账本（SHA-256 `5d409781...080`，4 已用 / 3 实调 / 0 解决）零变动。 |
| **仍待实验 / 未完成** | ① 面向 `main16` 暴露的 `8/15` 块格式/匹配拒收瓶颈（如结构化工具调用替代自由文本分隔符）与推理型模型对照评测尚未立项实施；② 独立大样本 holdout / SWE-bench 泛化评估未执行，单次 `1/16` 与 `1/4` 观测不做统计显著性或跨模型外推；③ 独立 Windows 实验室隔离安全恢复（修复 A3 hardlink/DACL 缺陷）与物理磁盘/断电故障矩阵继续后置。 |
