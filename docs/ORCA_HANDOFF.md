# Orca 迁移交接（2026-12-08）

存档标签：`pre-orca-20261208`；工作分支：`codex/integrated-20261112`。标签指向本次本地交接提交。

## 分工

- Codex：首席架构师、疑难排错与终审；明确切片边界、验收条件和架构约束，审查实现及执行证据。
- Antigravity：主力开发、源码阅读、测试与文档；按小切片实现，交付完整提交、验证结果与已知限制。
- 用户决定方向和重要取舍。双方遵守根目录 AGENTS.md，不以工具身份改变工程验收标准。

## Git 接力与并行

串行接力先完成测试和中文 Conventional Commit，再交接 commit SHA、改动范围、验证命令、限制和下一步；接手方先检查工作区，保留用户已有改动。

需要并行时，每个执行者使用独立 branch/worktree，约定文件范围与共同基线；不要在同一工作目录同时写文件、切换分支或提交。示例分支为 `codex/<切片>`、`antigravity/<切片>`；本轮只打存档，不创建执行 worktree。

合并或 cherry-pick 后针对整合结果重新验证。SQLite/checkpoint、运行目录和容器实验使用各自独立资源；worktree 隔离不等于容器或文件事务隔离。

## 存档内容与边界

保留迁移前尚未提交的 Xarray 图准入、deadline 桥接、材料校验/归档代码和测试，以及 Django 纯 DATA 评分 seam、研究计划和失败证据。C4 证据保留失败含义；组件测试通过不能推导真实图、恢复、作者环境或模型评测通过。

研究归档中的 SQLite 与源码快照是固定证据，不是恢复运行所需的完整环境。`.env*` 实际凭据、`.venv`、`.research-cache`、活动运行目录和缓存不进入提交；原目录迁移保留这些本地文件，重新克隆则需单独配置环境与研究材料。

## 接续入口

1. 根目录 `task_plan.md` 和 `research/C4_PLAN_20261204.md`：历史状态与待办；其中运行中表述为 12 月 4 日记录，接手时先查实际状态，不直接重放。
2. `research/xarray4493_profile/GRAPH_RECOVERY_PLAN_20261204.md` 与 `C4_MATERIAL_TRANSPORT_REFERENCE_20261204.md`：图恢复和材料传输边界。
3. `research/django15252_profile/AUTHOR_CONTROL_PLAN_20261204.md` 与 `author_data/README.md`：Django 作者控制计划及纯 DATA seam 的限制。
4. `.github/workflows/ci.yml`：项目支持的 unittest/pytest 选择和编译检查；本地结果不代表远端双平台 CI。

首个开发切片由上述现状复核后确定；本轮不新增功能，不启动付费模型或 Docker 实验，不推送远端。

## 本轮验证

- 受影响的 CI 合同、Xarray graph/runner/identity、deadline、archive、guest materials：45 项，44 通过，1 项跳过；跳过原因是 Windows 普通 symlink 创建权限不足。
- Django 纯 DATA seam：18 项全部通过。
- `python -m compileall -q agent tests` 与 5 个当前研究 Python 文件的 AST 语法检查通过；`git diff --cached --check` 通过。
- 固定证据索引 938 次 SHA256/长度校验匹配；去重后的 687 个索引文件在 Git 暂存区逐字节身份一致，包含显式暂存的 8 份 `.log`。凭据模式扫描无命中，该扫描不等于完整安全审计。
- `python -m tests.test_s5d2_ci_contract --suite unittest` 首次执行共 1,133 项：1,074 通过、18 跳过、41 失败（12 FAIL、29 ERROR），退出码 1；不能称为完整套件通过。
- 其中 40 项涉及当前 Codex/Windows 的 Git 环境：最小复现确认 `patch.dict(os.environ, ...)` 恢复后，Python mapping 仍保留空的 `GIT_CONFIG_VALUE_0/5`，但继承环境的子进程已看不到它们，Git 因缺少配置值返回 128。另一项 wheel 测试被沙箱拒绝写入默认 uv 缓存。
- 首次失败的 41 项使用每项独立新进程、保留原 Git 配置、uv 缓存置于项目内的方式复验：39 通过、2 项普通 symlink 权限跳过，0 失败；wheel 构建安装通过。不修改业务实现或降低断言来规避环境问题。该结果不等于原单进程套件通过。首次套件与复验日志保留在原目录 `.research-cache/orca-*-20261208.*`，不纳入 Git。
- 本轮不执行远端 CI、真实模型或容器实验，也不复验 12 月 4 日的历史实验结论。迁入 Orca 后先完整重跑支持套件，确认新环境的测试隔离状态。

## 2026-12-11 排错续接

- 主线起点2336030保持干净，独立codex/xarray-volume-20261210与codex/xarray-worktree-20261210验证后整合；材料卷切片70be023、可写guest切片c58baca，整合版71d6168。不把提交中后加的文档时间当成实际实验时间，原件均保留UTC。
- 材料卷实际四轮：两个profile兼容拒绝、一个探针遗漏site错误、一个完整通过，全部精确清理。修复严格匹配Desktop全路径和Moby RW零值；reader仍显式RO。原始字节、全部RPC、源码及身份索引见volume_probe/evidence/linux_20261210。
- 原guest copytree/copy2对0444文件覆盖失败已在UID65534真实重现；materialize_worktree从已验证bytes生成0700/0600完整候选树，实际覆盖266源码/写入/恢复/真实symlink拒绝和清理通过。生产运输、完整原题pytest、C4与硬退出恢复仍待。
- 新关联24项中4跳过（两个本机symlink权限、两个独立worktree缺私有材料）；不称graph通过。CI支持合同2项和材料控制器34项通过，整合复核12项/1跳过及34项通过。
- 原始全量1133项11FAIL/29ERROR/18SKIP保留；外部同源码40失败项38通过/2跳过，明确非全量/非原driver。当前宿主空Git环境继承根因及诊断边界见research/continuation_20261210/environment/README.md。
- 本轮未调用模型，账本5d409781不变；12作者/4核心/16未用不增加。公开推送此前自动审批因旧343文件授权不覆盖新350快照而拒绝，未执行新远端CI；当前source须另做具体公开payload与自身验收，不能借旧CI。
