# 原生候选研究边界

## R12 固定四题 C11 正式封板（2026-12-31）

源码与测试 `12f0b95943c5` 对应公开 `3d0a055310a3`，已通过[双平台 CI 52778705609](https://github.com/bbandcc/swe-agent-core/actions/runs/52778705609)。本地双套件同选 183 个显式目标，各收集 1,448 项，1,426 通过、22 跳过、0 失败。文档封板归档提交自身的双平台托管 CI 待推送后核验。

| 固定题目 | 请求 | 候选与后置验证 |
| --- | ---: | --- |
| Sphinx-8435 | 19 | 修改 autodoc 类型提示逻辑；1 项 F2P 和 16 项 P2P 在候选检查中出现 `ERROR`，后置拒收 |
| sklearn-13142 | 12 | 净零编辑；2 项 F2P 仍失败、54 项 P2P 保持通过 |
| Pylint-7228 | 10 | 修改参数配置；2 项 F2P 仍失败、10 项 P2P 保持通过 |
| Astropy-14995 | 12 | 净零编辑；1 项 F2P 仍失败、179 项 P2P 保持通过 |

唯一一次 C11 计划、启动、完成均为 4，解决 0、排除 0。四份租约均封口，8 个容器均移除，前后 Docker 资源集合一致。53 请求保守结算 ¥0.355282，含预留峰值 ¥0.414582，未决预留为零。没有观察到响应截断、无效响应、编辑匹配拒绝或运行基础设施故障。Sphinx 的候选测试错误保留为拒收证据。

C11 使用 `deepseek-v4-flash` 请求 ID、关闭思考，服务端实际权重未独立验证。有效候选不足是逐题直接原因。源码和轨迹还定位了文件窗口锚点、提示与工具参数、后置拒收反馈三处控制面改进机会，单轮四题无法分离这些因素与模型能力的因果贡献。C0 保持默认且独占 main16。R12 C0 早停、C11、main16、历史冻结账本和其他面板各用独立分母。

## R9 与 R10 的独立样本（2026-12-29）

| 版本与策略 | 计划 / 启动 / 完成 | 解决 / 完成 | 请求 | 保守费用（元） | 终态证据 |
|---|---|---|---|---|---|
| R9 22882b8 C5 | 4 / 4 / 4 | 0/4 | 47 | 0.301976 | 一次格式纠错上限，四题封口 |
| R9 22882b8 C4 | 4 / 3 / 3 | 0/3 | 48 | 0.315084 | 三题封口，第四题预算不足未启动 |
| R10 f188404 C6 | 4 / 1 / 0 | 无完成样本 | 4 | 0.056398 | 推理占满 4096，正式清理 UNKNOWN |
| R10 8a3f76d C6 | 4 / 4 / 4 | 0/4 | 14 | 0.256426 | 四题末次调用均截断，均封口 |
| R10 8d14788 C8 | 4 / 4 / 4 | 0/4 | 13 | 0.210108 | 两次截断、两次结构化拒收，均封口 |

封口指 `CLEANED/owner_sealed`。两轮完整 R10 均未进入编辑或原生验收。不同策略、版本与下方 R8 主评测分列，不能据此推断思考模式优劣。[验证状态](STATUS.md) 中的 `9046828` 仅有离线契约验证。

## R8 主评测（2026-12-25，基线 `34fa73d`／公开快照 `1523ccb`／双平台 CI `51778143262`）

按 [MASTER_PLAN.md](../MASTER_PLAN.md) v3.0 R6–R8，私仓提交 `34fa73ddab4820d0ae1ae49a6ec5e79751945e4b`（Wave 7D 本地门禁 `unittest` / `pytest` 双套件各 `1,316/1,316` 通过）对应的脱敏公开快照 [`1523ccb`](https://github.com/bbandcc/swe-agent-core/commit/1523ccb30c70f68adcfbff5d46633555b276be16)（父提交 `6020a8c`，Wave 7E 公开快照 418 文件）已通过 GitHub Actions `ubuntu-latest`（job `160071055356`）+ `windows-latest`（job `160071055096`）双平台托管 CI [`51778143262`](https://github.com/bbandcc/swe-agent-core/actions/runs/51778143262)（CI 回执仅记录 CI 结果与提交绑定）。

- **20/20 固定 SWE-bench 任务执行面收敛**：全 20 题由 **13 个通用执行器**（R6.3 声明式 `NoTlsRunnerProfile` + `GenericNoTlsNativeRunner`，含带 `pandas_root` 的 `XARRAY4094`）+ **7 个专用具体执行器**覆盖（顶层 `agent/graph.py` 零单题硬编码，16 个 NoTLS profile 统一走 `SEALABLE_NOTLS_PROFILES` / `seal_terminal`）；其中 R8 `main16` 为 **13 通用执行器 + 3 专用具体执行器**（`FLASK5063`、`SYMPY14308`、`XARRAY4493`）。`django__django-15252` 与 `sympy__sympy-18835` 仅在基线阶段启用封闭 `NativeBaselineErrorPolicy`（后置阶段仍严格拒绝任何 `ERROR`）；`pydata__xarray-4094` 仅为其白名单挂载经树哈希校验（`b727bc7d...`）的只读非 `noexec` `/trusted-pandas`；`pallets__flask-5063`、`sympy__sympy-14308`（经审定 Python 3.6 载体镜像运行归档源码）与 `pydata__xarray-4493` 在 R8 `main16` 中经 `SPECIAL_ROWS` 与各自专用具体执行器闭环。
- **R7a–R7d 消融证据与默认关闭裁决**：
  - 2026-12-23 `ae5aca8` 固定 4 题五档对照（`C0`–`C4`，20/20 `COMPLETED`，`20/20 CLEANED/owner_sealed`，加首轮截断 `e2871f3` 共 21 题 / 206 请求 / `¥1.378520`）：五档均 `0/4` 且 `C1`–`C4` 费用高于 `C0` 26%–28%；
  - 2026-12-25 离线修复后在 `a74a82e`（`C0` `0/4`，56 请求 / `¥0.368630`，清零 `model_output_invalid` 与固定预留早停）→ `6f3dcff`（`C0` **`1/4`** 解出 `scikit-learn__scikit-learn-13142`，58 请求 / `¥0.368820`，`4/4` 到达 S1 且首击率 `57.1%`）→ `c222d8b`（CI [`51744458719`](https://github.com/bbandcc/swe-agent-core/actions/runs/51744458719)，`C0` `0/4` 43 请求 / `¥0.279236` vs `C3` `local_retry_limit=2` `0/4` 57 请求 / `¥0.354436`，`C3` 达成 `50%` `2/4` 局部编辑自纠转化并在 Astropy 触发 S2 拦截 2 项 P2P 回归，但同提交多耗 14 请求 / `¥0.075200` 且未提升解决数）。按消融协议 §3.3，**R7a–R7d 全部维持默认关闭（`OFF`）**，原生路径维持 `RepairPolicy.REGRESSION_ONLY`。完整私有归档见 `R8_STAGE_A_C0_6F3DCFF_REPORT.md` 与 `R8_C222D8B_C0_C3_REPORT.md`。
- **`34fa73d` `main16` `C0` 16 题主评测（独立分母 `1/16 = 6.25%`，不与原 4 元账本 4 槽或阶段 A 4 题小样合并）**：
  - 在批准跨批硬上限 `¥2.40`（单批 `--budget-cny 0.80`、单题 `¥0.20` / `20` 请求，2026-12-25 官方峰值价 `0.04/2/8`）内，使用 `deepseek-v4-flash`（`thinking="disabled"`、`max_output_tokens=2048`、R8 默认 `C0`、`semantic_config_digest=948b5b80...b4b5`，区别于通用夹具默认摘要 `a46a98fd...c2ba`）顺序跑完 `B1`–`B4` 全部 16 槽：`4/4` 批 `COMPLETED`、**`1/16` 解出**（`B2` `astropy__astropy-6938` 7 请求、`12,725 / 1,036` tokens、`¥0.033738`、S1 `["first"]` 修改 `astropy/io/fits/fitsrec.py`、`2/2` F2P `FAILED→PASSED` + `11/11` P2P `PASSED`、`accepted=true`、`audited=true`）、`207` 请求（`499,233 / 36,306` tokens、`usage_coverage=1.0`、`held_microcny=0`）、峰值保守总费用 **`¥1.288914`**、**`13/16` 完成 `checked_sha256 == final_sha256` 字节审计比对（`B3.2`/`B3.4`/`B4.3` 的 `checked_sha256` 为空）、`16/16 CLEANED/owner_sealed` 清理封口**、32 行外部占槽账本 `main16-slots.jsonl`（16 对 `CLAIMED`/`FINISHED`）完整闭合、0 误收、0 `UNKNOWN` 支出。完整私有归档见 `R8_MAIN16_34FA73D_REPORT.md`。

### `34fa73d` `main16`（`B1`–`B4`，`C0`）16 题逐题与失败分类汇总

| # | 批次 | 任务 ID | 适配路径 | 请求数 | 保守费用 (CNY) | S1 编辑序列 | 修复 | F2P / P2P (`通过/总数`) | 解决 | 终态与客观分类 |
| ---: | :--- | :--- | :--- | ---: | ---: | :--- | ---: | :--- | :---: | :--- |
| 1 | `B1.1` | `sphinx-doc__sphinx-8435` | `GenericNoTls` | 7 | `0.039392` | `["rejected"]` | 0 | `0/1` · `16/16` | 否 | 块解析拒收 `invalid_model_response`（`multiple_separators`） |
| 2 | `B1.2` | `scikit-learn__scikit-learn-13142` | `GenericNoTls` | 11 | `0.070786` | `["rejected"]` | 0 | `0/2` · `54/54` | 否 | S1 拒收 `MATCH_AMBIGUOUS`（5 处命中） |
| 3 | `B1.3` | `pylint-dev__pylint-7228` | `GenericNoTls` | 11 | `0.070954` | `["first"]` | 0 | `0/2` · `10/10` | 否 | 已落盘，P2P 全过零回归，F2P 未过 |
| 4 | `B1.4` | `astropy__astropy-14995` | `GenericNoTls` | 11 | `0.067662` | `["rejected"]` | 0 | `0/1` · `179/179` | 否 | 块解析拒收 `invalid_model_response`（`missing_markers`） |
| **5** | **`B2.1`** | **`astropy__astropy-6938`** | **`GenericNoTls`** | **7** | **`0.033738`** | **`["first"]`** | **0** | **`2/2` · `11/11`** | **是** | **`accepted=true`、`audited=true` 端到端解出** |
| 6 | `B2.2` | `sphinx-doc__sphinx-7975` | `GenericNoTls` | 11 | `0.061086` | `["rejected"]` | 0 | `0/1` · `7/7` | 否 | 块解析拒收 `invalid_model_response`（`multiple_separators`） |
| 7 | `B2.3` | `matplotlib__matplotlib-23913` | `GenericNoTls` | 18 | `0.108046` | `["first", "rejected"]` | 0 | `0/2` · `101/101` | 否 | 单事务首步暂存+次步 NOOP 后提交，P2P 全过，F2P 未过 |
| 8 | `B2.4` | `matplotlib__matplotlib-25079` | `GenericNoTls` | 9 | `0.064634` | `["rejected"]` | 0 | `0/1` · `253/253` | 否 | 块解析拒收 `invalid_model_response`（`missing_markers`） |
| 9 | `B3.1` | `pydata__xarray-4094` | `GenericNoTls`（`/trusted-pandas`） | 11 | `0.069698` | `["rejected"]` | 0 | `0/1` · `862/862` | 否 | 单步净零 `NOOP` 事务被拒，未落盘 |
| 10 | `B3.2` | `django__django-15252` | `GenericNoTls`（基线 `ErrorPolicy`） | 20 | `0.139882` | `["first", "first", "first"]` | 0 | `0/2` · `0/34` | 否 | 落盘后置结果不完整，`EVIDENCE_INSUFFICIENT`（零误收） |
| 11 | `B3.3` | `scikit-learn__scikit-learn-13496` | `GenericNoTls` | 14 | `0.083596` | `["rejected", "rejected"]` | 0 | `0/1` · `19/19` | 否 | S1 拒收 `MATCH_NOT_FOUND`，未落盘 |
| 12 | `B3.4` | `sympy__sympy-18835` | `GenericNoTls`（基线 `ErrorPolicy`） | 11 | `0.070108` | `["first"]` | 0 | `0/1` · `0/41` | 否 | 落盘后置仍抛未准入 `ERROR`，`EVIDENCE_INSUFFICIENT`（零误收） |
| 13 | `B4.1` | `django__django-13768` | `GenericNoTls` | 14 | `0.077122` | `["first", "rejected"]` | 0 | `0/1` · `18/18` | 否 | 单事务首步暂存+次步 NOOP 后提交，P2P 全过，F2P 未过 |
| 14 | `B4.2` | `pallets__flask-5063` | `NativeFlask5063Runner` | 20 | `0.132376` | `["first", "first"]` | 1 | `0/2` · `53/55` | 否 | S2 拦截 `2` 项 P2P 回归启动修复，满 20 请求后遇 `COMBINED_INPUT_LIMIT` 预拒 |
| 15 | `B4.3` | `sympy__sympy-14308` | `NativeSympy14308Runner` | 20 | `0.122928` | `["rejected", "first"]` | 0 | `0/2` · `0/113` | 否 | 触达 `20` 请求上限熔断（`model_request_limit_exceeded`），未入后置 |
| 16 | `B4.4` | `pydata__xarray-4493` | `NativeXarray4493Runner` | 12 | `0.076906` | `["rejected", "rejected"]` | 0 | `0/1` · `1,689/1,689` | 否 | 块解析拒收 `invalid_model_response`（`missing_markers`） |

15 道未解题互斥分布：`8` 题 Developer 编辑拒收/净零 `NOOP` 未落盘、`3` 题落盘零回归但 F2P 未过、`2` 题落盘后置判 `native_verification_error` / `EVIDENCE_INSUFFICIENT`（`django-15252` 后置验证结果缺失/不完整、`sympy-18835` 后置仍抛未准入 `ERROR`，均零误收）、`1` 题 P2P 回归被 S2 拦截修复后遇 `COMBINED_INPUT_LIMIT` 零费预拒、`1` 题满 20 请求熔断；`13/16` 完成 `checked_sha256 == final_sha256` 字节审计比对（`B3.2`/`B3.4`/`B4.3` 的 `checked_sha256` 为空），全 `16/16` 均 `CLEANED/owner_sealed` 清理封口。原 4 元 20 题冻结账本（`.research-cache/native-unhinted20-four-cny-v1/batch.jsonl`，SHA-256 `5d409781e5f73b905e5603c39a8e90fd32758c550e3b5264ad865160183df080`）维持 4 历史槽已占、零改动。架构细节与验收索引见 [ARCHITECTURE.md](ARCHITECTURE.md) 与 [STATUS.md](STATUS.md)。

---

## 历史快照与底层执行契约

2026-12-23 历史快照（基线 `ae5aca8`／脱敏公开快照 [`e263146`](https://github.com/bbandcc/swe-agent-core/commit/e2631460b2a759e6c4c58cefa2aab20f2db3358d)，双平台托管 CI [`51321975911`](https://github.com/bbandcc/swe-agent-core/actions/runs/51321975911)，`ubuntu-latest` `8m 38s` + `windows-latest` `16m 58s` 双通过；前序快照 `3eef499` 亦过 [`51296350101`](https://github.com/bbandcc/swe-agent-core/actions/runs/51296350101)）：全部 13/13 R6.3 任务均已在本地 Docker Desktop `29.8.2 linux/x86_64` 完成零模型费用生产图闭环；R8 阶段 A 独立 4 题五档对照（`C0`–`C4`，21 题 / 206 请求 / `¥1.378520`）达成 `21/21 CLEANED/owner_sealed` 与零基建故障，五档均 `0/4`，完整摘要见本地私有归档 `R8_STAGE_A_REPORT.md`。

原生图默认研究 1 轮。自 `d4d50f2` 起，观测保留轮数、研究轮次、局部重试上限和修复策略均由 `RunConfig` 绑定到 v7 语义摘要。默认摘要兼容历史配置，变更策略须新开运行。自 `f66c51a` 起，双套件均执行 `tests.evaluation.test_native_xarray4094`，隔离安装测试也从 wheel 导入 `agent.evaluation.native_xarray4094`。详见[离线验收与托管 CI 边界](STATUS.md)。

2026-12-14 历史快照（私有基线 `df533d9`／公开快照 `2c0d545`）：Requests 3362、Flask 4045、Pytest 9359、Seaborn 3010、Xarray 4493、Flask 5063、SymPy 14308 共 7 个具体原生生产执行器已分别接通原图/SQLite，其中 Xarray 4493、Flask 5063、SymPy 14308 已统一接入封闭 profile 图终态资源封口（`REVIEWED_NATIVE_SEAL_PROFILES` / `seal_terminal`）；每题均受各自封闭材料、argv、owner 和候选合同限制，不接受任意 repo/argv/`trusted` 开关。对应公开快照 `2c0d545` 已通过 GitHub Actions 双平台托管 CI [`49314852481`](https://github.com/bbandcc/swe-agent-core/actions/runs/49314852481)。逐题实测、中断回收与离线 wheel 验收见本地私有归档 `LOCAL_CONTINUATION.md`。

2026-12-01 历史快照：Requests3362、Flask4045、Pytest9359、Seaborn3010四个具体类型已分别接通原图/SQLite；每个均受自己的固定材料、argv、owner和候选合同限制。输入窗口修复准确源码913e4cd／公开dacd0b7自身五类Mock、双平台CI与172资源独立发行已通过，另补真实pre-GO容器死亡控制，见本地历史归档 `INPUT_WINDOW_DELIVERY_20261201.md`。后续研究脚本不借用该CI；下方“两执行器”为初始版本记录，不能推断任意任务准入。

两个具体原生执行器通过`native_graph_factory`复用原Architect→Developer、S1事务、S2有限repair和SQLite。仅支持分别审定的Requests3362历史配方与Flask4045固定双wheel配方；准入只接受两个精确具体类型，不接受任意repo/argv/trusted开关。Windows AppContainer撤销状态保持。

调用方先持有`native_requests.ownership.lease_owner`，再进入`tls.fixed_tls_materials`；同一所有者锁覆盖材料创建、图执行及最终清理。NativeRequestsRunner只接收固定来源树、16个固定wheel、可信测试patch和材料数据。候选挂载没有gold patch；原生日志是非可信数据，宿主固定pytest逐项断言产生真实JUnit。

Flask调用方使用独立的`native_flask.ownership.lease_owner`，不创建TLS卷。`NativeFlaskRunner`接收完整171文件视图、两个固定wheel与test patch；公开材料seam重新冻结并绑定实际实现字节。准备/容器/observer/最终源码对账共用绝对截止，阶段间不续期。独占started标记与创建前持久意图阻止中断后重放；只有明确已确认的资源身份可清理，创建结果不明永久保留UNKNOWN。

每次执行绑定原图已armed的VerificationAttempt；32位receipt UUID与64位attempt SHA分别保留。数据审计核对case、image/environment、原图结果、RunRecord、修复路径及最终源码。只有regression能进入下一repair；未知创建或清理不能接受。

已有本地真实Mock SDK→S1→原生Docker→JUnit→SQLite/receipt控制，以及父进程硬退出后的独立精确清理控制。Mock控制不是模型效果；中断恢复只清理资源，不把SQLite STARTED恢复成成功，也不自动重跑。

Flask的8次Mock响应、两个atomic步骤和179项原生日志已通过完整原图审计。父进程中断在真实shim阶段发生，未声称候选已经导入；先观察OWNER_ACTIVE，待OS锁释放后精确清理，SQL仍STARTED且4次Mock SDK账本字节不变。旧首次控制因假定锁立即释放而失败，原件保留。只在同一有界恢复期限内等待锁，不把UNKNOWN改成成功。

20题、各一次、总4元评测仍须独立满足环境、源码、精确CI和财务门。账本只在明确RELEASED且无active/UNKNOWN时手工续接，close终结；不能新建目录绕过原授权。两种受审wire ID为deepseek-flash、deepseek-v4-flash，保留原ID。旧ID的当前服务版本和价格需按[官方说明](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)记录，不能当固定旧权重。

环境摘要用于本次baseline/post同材料核对，包含本机路径的实现摘要不保证跨机器同值。Docker协作式结果不能防候选伪造日志，不等于官方harness或Windows隔离安全恢复。
