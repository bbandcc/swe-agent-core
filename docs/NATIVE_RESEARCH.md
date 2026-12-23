# 原生候选研究边界

2026-12-22 当前范围（核心与门禁基线 `f66c51a` + Windows 8.3 短路径测试修复 `7c7bcf8`／脱敏公开快照 [`3e6b457`](https://github.com/bbandcc/swe-agent-core/commit/3e6b457c8d293538ed37a1e18f6f5009d256ae08)，已通过 GitHub Actions 双平台托管 CI [`51007684212`](https://github.com/bbandcc/swe-agent-core/actions/runs/51007684212)，总耗时 `17m 13s`，不借用旧 R5 CI `49314852481`）：按 [MASTER_PLAN.md](../MASTER_PLAN.md) v3.0 R6，所有剩余 13 题已通过封闭声明式 `NoTlsRunnerProfile` + 共享 `GenericNoTlsNativeRunner` 接入生产持久所有者、原图、SQLite 检查点与终态资源封口（连同此前 7 个具体原生执行器覆盖 **20/20 固定 SWE-bench 任务**，其中 16 个封闭 NoTLS profile 统一走 `SEALABLE_NOTLS_PROFILES` / `seal_terminal`，顶层 `agent/graph.py` 零单题硬编码）。`django__django-15252` 与 `sympy__sympy-18835` 使用封闭 `NativeBaselineErrorPolicy`（仅限预设 F2P 在 baseline 阶段允许 `ERROR`，post 阶段仍须严格通过）；`pydata__xarray-4094` 通过 `agent/evaluation/native_xarray4094.py` 仅为其白名单挂载经树哈希校验（`b727bc7d...`）的只读非 `noexec` `/trusted-pandas` 目录。全部 13/13 R6.3 任务均已在本地 Docker Desktop `29.8.2 linux/x86_64` 完成零模型费用生产图闭环（详见本地私有归档 `research/continuation_20261215/R6_REAL_DOCKER_CLOSURE_REPORT.json`）；原生路径默认保持 `RepairPolicy.REGRESSION_ONLY`，且仍严格禁止任意 repo/argv/`trusted` 开关。Mock/金补丁控制不是真实模型成绩，真实模型评测（R8）另待预算授权与价格核对确认。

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
