# 原生候选研究边界

2026-12-23 当前范围（基线 `ae5aca8`／脱敏公开快照 [`e263146`](https://github.com/bbandcc/swe-agent-core/commit/e2631460b2a759e6c4c58cefa2aab20f2db3358d)，已通过 GitHub Actions 双平台托管 CI [`51321975911`](https://github.com/bbandcc/swe-agent-core/actions/runs/51321975911)，`ubuntu-latest` `8m 38s` + `windows-latest` `16m 58s` 双通过；前序快照 `3eef499` 亦过 [`51296350101`](https://github.com/bbandcc/swe-agent-core/actions/runs/51296350101)）：按 [MASTER_PLAN.md](../MASTER_PLAN.md) v3.0 R6，所有剩余 13 题已通过封闭声明式 `NoTlsRunnerProfile` + 共享 `GenericNoTlsNativeRunner` 接入生产持久所有者、原图、SQLite 检查点与终态资源封口（连同此前 7 个具体原生执行器覆盖 **20/20 固定 SWE-bench 任务**，其中 16 个封闭 NoTLS profile 统一走 `SEALABLE_NOTLS_PROFILES` / `seal_terminal`，顶层 `agent/graph.py` 零单题硬编码）。`django__django-15252` 与 `sympy__sympy-18835` 使用封闭 `NativeBaselineErrorPolicy`；`pydata__xarray-4094` 仅为其白名单挂载经树哈希校验（`b727bc7d...`）的只读非 `noexec` `/trusted-pandas` 目录。全部 13/13 R6.3 任务均已在本地 Docker Desktop `29.8.2 linux/x86_64` 完成零模型费用生产图闭环。

在 2026-12-23 的 R8 阶段 A 独立 4 题真实模型五档对照实跑中（`deepseek-v4-flash`、`thinking="disabled"`、¥2.00 总硬上限，与原 4 元 20 题账本严格分账且未触碰原账本 `5d409781...`），`ae5aca8` 上的 `C0`–`C4` 全部 20/20 题均 `COMPLETED` 且 `CLEANED/owner_sealed`、零基建故障、零错误接受，连同 `e2871f3` 上保留的首轮截断 `C0`（1 题、`¥0.089410`）合计 21 题 / 206 请求 / 峰值保守估算 `¥1.378520`；但五档 `resolved` 均为 `0/4`（主因为 `TRIAL_LIMIT_MICROCNY=¥0.20` 扣除 `RESERVE_MICROCNY=¥0.114688` 后每题仅能花 `¥0.085312` 导致 12/20 题触发 `model_request_limit_exceeded`，以及 5/20 题在 4–6 请求触发 `model_output_invalid`）。据此决定继续保持 R7a–R7d 默认关闭与原生路径 `RepairPolicy.REGRESSION_ONLY`，在离线修复上述两项瓶颈前暂不启动原 4 元账本剩余 16 槽真实派发；完整摘要见本地私有归档 `research/continuation_20261223/R8_STAGE_A_REPORT.md`。

原生图默认研究 1 轮。自 `d4d50f2` 起，观测保留轮数、研究轮次、局部重试上限和修复策略均由 `RunConfig` 绑定到 v7 语义摘要。默认摘要兼容历史配置，变更策略须新开运行。自 `f66c51a` 起，双套件均执行 `tests.evaluation.test_native_xarray4094`，隔离安装测试也从 wheel 导入 `agent.evaluation.native_xarray4094`。详见[离线验收与托管 CI 边界](STATUS.md)。

2026-12-14 历史快照（私有基线 `df533d9`／公开快照 `2c0d545`）：Requests 3362、Flask 4045、Pytest 9359、Seaborn 3010、Xarray 4493、Flask 5063、SymPy 14308 共 7 个具体原生生产执行器已分别接通原图/SQLite，其中 Xarray 4493、Flask 5063、SymPy 14308 已统一接入封闭 profile 图终态资源封口（`REVIEWED_NATIVE_SEAL_PROFILES` / `seal_terminal`）；每题均受各自封闭材料、argv、owner 和候选合同限制，不接受任意 repo/argv/`trusted` 开关。对应公开快照 `2c0d545` 已通过 GitHub Actions 双平台托管 CI [`49314852481`](https://github.com/bbandcc/swe-agent-core/actions/runs/49314852481)。下一步将按 [MASTER_PLAN.md](../MASTER_PLAN.md) v3.0 R6 收敛为声明式配置 + 共享执行器，并继续推进剩余 13 题接入；逐题实测、中断回收与离线 wheel 验收见本地私有归档 `research/continuation_20261212/LOCAL_CONTINUATION.md`。

2026-12-01 历史快照：Requests3362、Flask4045、Pytest9359、Seaborn3010四个具体类型已分别接通原图/SQLite；每个均受自己的固定材料、argv、owner和候选合同限制。输入窗口修复准确源码913e4cd／公开dacd0b7自身五类Mock、双平台CI与172资源独立发行已通过，另补真实pre-GO容器死亡控制，见本地历史归档 `research/expansion-20261113/INPUT_WINDOW_DELIVERY_20261201.md`。后续研究脚本不借用该CI；下方“两执行器”为初始版本记录，不能推断任意任务准入。

两个具体原生执行器通过`native_graph_factory`复用原Architect→Developer、S1事务、S2有限repair和SQLite。仅支持分别审定的Requests3362历史配方与Flask4045固定双wheel配方；准入只接受两个精确具体类型，不接受任意repo/argv/trusted开关。Windows AppContainer撤销状态保持。

调用方先持有`native_requests.ownership.lease_owner`，再进入`tls.fixed_tls_materials`；同一所有者锁覆盖材料创建、图执行及最终清理。NativeRequestsRunner只接收固定来源树、16个固定wheel、可信测试patch和材料数据。候选挂载没有gold patch；原生日志是非可信数据，宿主固定pytest逐项断言产生真实JUnit。

Flask调用方使用独立的`native_flask.ownership.lease_owner`，不创建TLS卷。`NativeFlaskRunner`接收完整171文件视图、两个固定wheel与test patch；公开材料seam重新冻结并绑定实际实现字节。准备/容器/observer/最终源码对账共用绝对截止，阶段间不续期。独占started标记与创建前持久意图阻止中断后重放；只有明确已确认的资源身份可清理，创建结果不明永久保留UNKNOWN。

每次执行绑定原图已armed的VerificationAttempt；32位receipt UUID与64位attempt SHA分别保留。数据审计核对case、image/environment、原图结果、RunRecord、修复路径及最终源码。只有regression能进入下一repair；未知创建或清理不能接受。

已有本地真实Mock SDK→S1→原生Docker→JUnit→SQLite/receipt控制，以及父进程硬退出后的独立精确清理控制。Mock控制不是模型效果；中断恢复只清理资源，不把SQLite STARTED恢复成成功，也不自动重跑。

Flask的8次Mock响应、两个atomic步骤和179项原生日志已通过完整原图审计。父进程中断在真实shim阶段发生，未声称候选已经导入；先观察OWNER_ACTIVE，待OS锁释放后精确清理，SQL仍STARTED且4次Mock SDK账本字节不变。旧首次控制因假定锁立即释放而失败，原件保留。只在同一有界恢复期限内等待锁，不把UNKNOWN改成成功。

20题、各一次、总4元评测仍须独立满足环境、源码、精确CI和财务门。账本只在明确RELEASED且无active/UNKNOWN时手工续接，close终结；不能新建目录绕过原授权。两种受审wire ID为deepseek-flash、deepseek-v4-flash，保留原ID。旧ID的当前服务版本和价格需按[官方说明](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)记录，不能当固定旧权重。

环境摘要用于本次baseline/post同材料核对，包含本机路径的实现摘要不保证跨机器同值。Docker协作式结果不能防候选伪造日志，不等于官方harness或Windows隔离安全恢复。
