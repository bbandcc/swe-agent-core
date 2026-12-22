# SWE Agent 长期总优化方案（MASTER PLAN v3.0）

版本：3.0（2026-12-14）。本文件只维护**总目标、架构不变量、外部开源调研借鉴、分阶段优化路线（R5–R8）与验收/止损原则**；日常动态进度与逐题证据归属 私有工作记录与研究归档，公开摘要见 [验证状态](docs/STATUS.md)，不再在本文件顶部堆砌日志快照。

原 v2.9 全文（含 2026-11-12 至 2026-12-02 历史快照及 G1–G5 / B1–B8 / E1–E2 历史治理条款）逐字节保存在私有归档 `MASTER_v2_9_20261202.md`；更早原件见 `MASTER_v1.md`、`MASTER_v2_3.md` 与 `ROOT_CAUSE_AND_PLAN.md`。历史失败、UNKNOWN 与原预算账本永久保留，不追溯改写。

---

## 1. 终极目标与当前证据基线

**终极目标**：基于 `langtalks/swe-agent`（上游固定提交 `5946af4f57cba03761015837ad5f87ef5c8d99e9`，见 [UPSTREAM.md](UPSTREAM.md)），保留 **LangGraph + Architect → Developer** 基本分工，建设一个**可用于 Agent 开发求职展示、架构精简、能可靠修改代码、并用确定性执行证据闭环验证结果**的 Coding Agent 与 Harness 工程项目。

### 三类结论严格分列（截至 `6d88e43`）

| 类别 | 当前客观基线 |
| :--- | :--- |
| **源码已确认** | S1 单文件事务编辑、S2 外部 `VerificationSpec` 与有限 repair、S3 SQLite 检查点/预算/WriteIntent 对账/轨迹/秘密过滤、S4 有界读写与多语言符号子集及目标文件 working 视图均已落地。S5 已接入 7 个具体原生 Linux Docker 执行器（Requests 3362、Flask 4045、Pytest 9359、Seaborn 3010、Xarray 4493、Flask 5063、SymPy 14308）。 |
| **测试已验证** | 20/20 镜像与作者环境校准、16/16 未用槽本地三组候选通过；7/20 已过 Mock 原图+SQLite+中断清理；`cc3b8bd` 离线 wheel 冒烟（208 资源）通过；公开双平台 CI 通过记录对应历史提交 `83be0de`。既有小样本观测：3×3 算法题 7/9、3×1 函数题 3/3、固定单文件提示 SymPy 20590 复测 1/1（与 20 题无提示分母分离）。 |
| **仍待实验 / 未完成** | ① 原 4 元 20 题账本已用 4 槽（仅 3 题实际模型调用、19 请求、0/3 解决、保守估算 0.098730 元），**16 槽未运行**；② 剩 13 题未接生产原图/SQLite（含 Django 15252、SymPy 18835 两题卡 `ERROR` 基线）；③ 最新源码未推公开快照并跑通双平台 CI；④ 真实模型解决率优化策略（观测掩码、多轮定位、编辑自纠、测试反馈修复）均未做对照实验；⑤ 独立 Windows 实验室隔离安全恢复（修复 A3 hardlink/DACL 缺陷）继续后置。 |

---

## 2. 现有方案与代码的核心病灶诊断（v2.9 → v3.0 修订动因）

复核截至 2026-12-14 的源码（`agent/` 共 191 文件 / 35,257 行）与 v2.9 计划，确认五项必须纠偏的结构性问题：

1. **评测外壳严重膨胀与逐题复制**：`agent/evaluation/` 已达 118 文件 / 17,278 行（占全库 49%）。7 个原生任务对应 7 套高度同构的 `native_<task>/` 与 `native_<task>_runner.py`，且 `native_nontls_container.py` 堆积了大量按任务枚举的 `if/else`。若剩余 13 题继续复制，维护和回归成本将失控。
2. **核心图与具体评测实例耦合 + 新执行器脱离 CI**：`agent/graph.py` 的 `_bounded_native_resource_seal` 与 `NativeAdmission.finalize_resources` 硬编码只认 `xarray4493`，其余 6 个生产执行器缺少图终态资源封口；同时 `native_flask5063` 与 `native_sympy14308` 共 13 个生产源码文件在 `tests/` 中 0 测试用例，未进入 `tests/test_s5d2_ci_contract.py` 白名单（`test_native_xarray4493_archive.py` 亦漏配）。
3. **重“防作弊门禁”轻“真实解决率”**：原 20 题实测 0/3 解决，但源码仍存在三处明显制约——`NATIVE_ARCHITECT_RESEARCH_ROUNDS = 1` 锁死一轮研究、Developer 遇到 S1 `EditStatus.REJECTED` 无局部自纠直接终止、S2 repair 仅处理 `regression` 而对未修好的 F2P（`pre_existing_failure`）零反馈迭代。
4. **文档滞后与叙事割裂**：`docs/STATUS.md`、`docs/NATIVE_RESEARCH.md` 停留在 12-01/12-02；`README.md` 下半部仍残留上游 LangTalks 宣传文案；`pyproject.toml` 仍保留主流程未使用的 `gitingest`、`diff-match-patch`、`thefuzz`。
5. **Windows 恢复被误当成主线情绪包袱**：实际除 A3 隔离恢复本身外，所有架构收口、20/20 Linux 原图闭环、CI 发布与真实模型对照评测均**无需等待独立 Windows 实验室安装**。

---

## 3. GitHub 优秀开源实践调研与可移植映射

以下参考均来自成熟开源 Coding Agent / Harness 项目的真实实现与公开工程实践。**仅借鉴机制契约与边界设计，不移植其外部成绩，任何改动均须由本项目离线测试与对照实验独立验证。**

| 开源项目 / 来源 | 真实核心机制 | 本项目可移植设计 | 明确不照搬的边界 |
| :--- | :--- | :--- | :--- |
| **SWE-bench** (`SWE-bench/SWE-bench`: `swebench/harness/test_spec`, `run_evaluation.py`) | 用声明式数据结构 `TestSpec` 统一描述实例镜像、测试脚本、F2P/P2P 与解析器，所有题目复用同一执行与评分管线 | 将 `native_*` 逐题子包收敛为**封闭注册的声明式 `NativeTaskProfile` + 单一 `GenericNoTlsNativeRunner`**，消除 1 题 1 套 runner 样板 | 不放开任意非白名单 repo/argv；保留空 P2P 返回 `N/A`（不沿用空分母返回 1 的语义）与严格精确 ID 匹配 |
| **SWE-agent** (`SWE-agent/SWE-agent`: `sweagent/agent/history_processors.py`) & **The Complexity Trap** (JetBrains Research / TUM) | `last_n_observations` 历史处理器：仅保留最近 $N$ 轮工具完整输出，更早环境输出折叠为紧凑占位符；研究表明简单观测掩码可将上下文成本减半，效果不逊于昂贵的 LLM 摘要 | 在 `render_tool_messages` 层增加**零额外模型调用的确定性观测掩码**（保留近 $N$ 轮完整工具输出，旧输出折叠为路径/哈希/行数摘要），完整原始事件仍落盘 `EventSink` | 不引入独立的 LLM 摘要模型调用或外部向量/摘要服务，不篡改已持久化的完整审计轨迹 |
| **OpenHands** (`OpenHands/OpenHands`: Event Stream + Condenser + `SecretRegistry`) | 将“不可变事件流落盘”与“喂给模型的视图裁剪（Condenser）”解耦，统一在观察出口执行密钥脱敏 | 沿用现有 `EventSink` + `ArtifactStore` + `KnownSecretFilter` 架构，把上下文裁剪严格限定为模型输入视图变换，不影响 checkpoint/审计真相 | 不引入其完整多服务运行时、沙箱网关或重型事件总线框架 |
| **Agentless** (`OpenAutoCoder/Agentless`: Localization → Repair → Validation) | 无自由 Bash 下的**三层分层定位**（文件树 → 类/函数骨架 → 精确编辑位置）+ 执行驱动的补丁筛选 | 复用现有 S4 有界目录树 + tree-sitter 符号抽取，将 Architect 探索规范为“树定位 → 符号骨架 → 按需读段”，把 `research_round_limit` 从写死的 `1` 调整为可配置（如 2–4 轮） | 不改写成高成本多样本（数十个候选 patch）采样重排，先在单预算约束内验证分层定位收益 |
| **Aider** (`Aider-AI/aider`: `EditBlockCoder`) & **Anthropic** (*Raising the bar on SWE-bench Verified*) | 编辑失败时返回结构化错误与文件实际片段供模型修正；把“修改 → 跑测试 → 根据报错迭代”作为核心验证闭环 | ① Developer 收到 S1 `EditStatus.REJECTED` 时允许**最多 1–2 次局部自纠**（带实际片段与错误码，不写盘）；② 在现有 `REGRESSION_ONLY` 之外增加可选 `BOUNDED_F2P_FEEDBACK` 策略（沿用停滞检测 `repair_failure_signatures` 与总预算上限） | 严禁照搬 Aider 的首次命中替换或跨文件 fallback；绝不给模型开放无约束宿主机 Bash；S1 唯一匹配、哈希预检和单文件原子提交不可降级 |
| **mini-swe-agent** (`SWE-agent/mini-swe-agent`: `default.py`) & **Codex CLI** (`openai/codex`: `apply_patch` / sandbox) | 格式/工具错误分类型计数与有界退出；明确区分沙箱权限失败与模型任务失败，暴露清晰诊断日志 | 保持结构化终态与错误码分层，对 Windows 宿主环境差异（如空 `GIT_CONFIG_VALUE_n`）在测试基础设施层做显式隔离，不靠降低断言掩盖问题 | 不把预算耗尽或格式错误终止当作成功；不为了兼容绕过沙箱或工作区边界 |

---

## 4. 不可妥协的架构不变量（继续保留）

1. **编辑安全（S1）**：公开 seam 为 `WorkspaceEditor.apply(proposal) -> EditResult` 与 `begin → stage... → commit`；唯一匹配、SHA-256 预检、UTF-8/换行处理、净零 NOOP 拒绝、拒绝不推进与单文件原子写盘不变。
2. **路径与宿主准入（S2 / R0 / R1b）**：所有读写工具统一经 `WorkspacePathResolver` 与 `WorkspaceAccessPolicy`；默认宿主验证必须有匹配当前可执行输入的来源证明，无检查显式为 `UNVERIFIED`；旧 Windows AppContainer 六入口保持代码级提前拒绝。
3. **持久化与失败语义（S3）**：SQLite `WriteIntent` 对账、运行语义摘要（`RunConfig`）、人民币/步数/墙钟硬上限、`STOP_ON_UNKNOWN` 不重放、已知密钥脱敏与 `WorkflowOutcome` 全终态封口不变；`checkpoint` 不冒充跨文件事务，协作式 Docker 不冒充防伪 OS 沙箱。
4. **评测诚实度（S5）**：确定性单测、Mock 原图控制、作者三组校准、小样算法题与真实 SWE-bench 评测分母严格分列；失败行与 `UNKNOWN` 永久保留；新增执行器必须封闭白名单，不设通用 `trusted=True` 开关。

---

## 5. 新阶段路线（R5–R8，均明确标注 Windows 依赖关系）

> 历史阶段 **R0–R4** 已完成交付（详见私有归档 `MASTER_v2_9_20261202.md` §4）。后续开发按 **R5 → R6 → R7 → R8** 小步纵向切片推进；**R5–R7 及 R8 的 Linux 评测均无需等待 Windows 安装。**

| 阶段 | 核心交付 | 依赖外部条件 | 可执行验收与停止条件 |
| :--- | :--- | :--- | :--- |
| **R5：缺口修复、去硬编码与文档对齐** | ① 为 `native_flask5063`、`native_sympy14308` 补齐 `tests/evaluation/` 正式单测并纳入 `SUPPORTED_TARGETS`，同时补入 `test_native_xarray4493_archive` 与 `test_windows_env_compat`；② 消除 `agent/graph.py` 与 `NativeAdmission.finalize_resources` 对 `xarray4493` 的硬编码，支持通用封闭 profile 终态资源封口；③ 同步 `docs/STATUS.md`、`docs/NATIVE_RESEARCH.md` 与 `README.md`，删除死代码 `helpers/tools.py`，移除 `pyproject.toml` 中未使用的 `gitingest`/`diff-match-patch`/`thefuzz`/`fuzzysearch` 并重锁 `uv.lock`；④ 修复 Windows 测试套件对空 `GIT_CONFIG_VALUE_n` 的环境还原隔离 | **无**（纯本地代码、零费用、不等 Windows） | 全量 `SUPPORTED_TARGETS` 在 `unittest`/`pytest`、`compileall` 通过；新增 13 个生产模块 100% 纳入 CI 白名单；顶层 `agent/graph.py` 零具体实例名硬编码；文档与 `LOCAL_CONTINUATION.md` 事实一致；空 `GIT_CONFIG_VALUE_n` 还原测试与干净 wheel 安装通过。 |
| **R6：声明式执行器收敛与 20/20 原图闭环** | ① 参照 SWE-bench `TestSpec` 抽取 `NoTlsNativeProfile` + `GenericNoTlsNativeRunner`，消除 `native_*` 逐题样板复制；② 为 `NativeTaskSpec` 增加冻结的 `allowed_baseline_error_cases`（仅限预设 F2P 在 baseline 允许 `ERROR`、post 必为 `PASSED`）与 Django 重复 traceback 标题精确去重，打通 `django-15252` 与 `sympy-18835`；③ 将剩余 11 + 2 = 13 题全部接入生产持久所有者、原图、SQLite 与中断回收；④ 冻结干净公开快照并跑通 GitHub Actions 双平台 CI + 离线 wheel 验收 | 本机 Linux Docker；公开推送需用户确认快照与授权（**零模型费用、不等 Windows**） | 20/20 题均通过 Mock 原图+SQLite+中断清理；`agent/evaluation/` 重复 runner 代码显著收敛；新源码同一提交通过双平台 CI 与离线 wheel 冒烟；不借用旧 CI 成绩。 |
| **R7：核心 Agent 解决率优化（先离线、后对照实验）** | 按“一次一变量、离线先过再对比”顺序迭代 4 个独立切片：① **R7a 观测掩码**：`render_tool_messages` 增加确定性 `last_n_observations` 掩码；② **R7b 分层定位与可配置研究轮次**：取消 `NATIVE_ARCHITECT_RESEARCH_ROUNDS = 1` 硬锁，支持可配置 2–4 轮并引导“树 → 符号骨架 → 读段”；③ **R7c 编辑局部自纠**：Developer 遇到 S1 `EditStatus.REJECTED` 允许最多 1–2 次带实际文件片段的重试；④ **R7d 有界测试反馈修复**：新增可选 `RepairPolicy.BOUNDED_F2P_FEEDBACK`（默认保留 `REGRESSION_ONLY` 兼容旧合同，复用停滞检测与最多 2 轮/预算上限） | R5 + R6；离线阶段零费用；对照实验需显式预算授权（**不等 Windows**） | 每个切片先用确定性 fake-model 覆盖成功、拒绝、超限、停滞与预算结算；对照实验须在固定任务子集、同模型、同预算下对比基线与改版，如实报告解决率、编辑成功率、平均 token/费用与耗时，无收益则保持默认关闭或回退。 |
| **R8：16 槽真实模型评测与工程展示收口** | ① 使用通过双平台 CI 的准确源码，刷新官方价格/账户后，完成剩余 16 个未用槽的真实模型评测（及 R7 优胜配置独立 cohort 对照）；② 产出清晰可复现的求职展示文档（架构图、核心不变量、一键确定性 Demo、诚实评测表与失败复盘）；③ 独立评估：独占实验机上的 daemon 创建竞态/磁盘故障矩阵，以及**独立 Windows 实验室**的隔离安全恢复（单独决策，不阻塞主线交付） | 真实评测需刷新价格与预算确认；Windows 专项需独立合法 guest 环境 | 所有 scheduled 槽完整记录结果、usage、保守费用、patch/RunRecord 引用与清理状态；不混用不同策略分母；Windows 恢复须完整通过 A3 hardlink/DACL 负例与正负安全矩阵后方可重新声明支持。 |

---

## 6. 指标、验收与止损规则

### 6.1 必报评测口径（真实模型运行适用）
- 固定冻结：任务/commit/镜像摘要、Agent 准确提交 SHA、模型/provider/解码参数、工具与上下文策略、预算/价格快照。
- 必报字段：`scheduled / started / finished / excluded` 计数；`resolved / total`；F2P 与 P2P 明细；编辑首次命中率与自纠成功率；repair 触发与修复转化数；全部 API 调用次数、usage 覆盖率、保守费用（含失败试次，`UNKNOWN` 不写 `0`）；各阶段墙钟耗时与资源清理终态。
- `resolved` 充要条件：图业务成功 + acceptance 接受 + F2P 全过 + P2P 零回归 + 最终源码哈希等于受检快照 + 审计与资源清理完整。

### 6.2 止损与范围约束
1. **单切片止损**：同一技术根因连续两次非预期失败（不含 TDD 预期 RED 与正常模型未解决）即停并复盘；任何越权、错误接受、密钥泄漏或 cleanup 未知首次出现立即停止。
2. **反膨胀约束**：禁止继续为单道 SWE-bench 题目新增独立 500 行级 `native_<task>/` 复制目录或向 `agent/graph.py` 注入实例名硬编码；新增依赖或新 Agent 角色必须先有已观测痛点与对照实验预期。
3. **显式延期（本版不主动建设）**：历史 88 包环境、通用多语言语义索引/embedding 服务、整 trial 跨进程自动重跑、独立前端 UI、通用不可信恶意代码商业级沙箱。
