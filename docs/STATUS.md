# 支持范围与验证状态

## R12 正式工程封板（2026-12-31）

- 代码与测试集 `12f0b95943c5` 对应[公开快照 `3d0a055310a3`](https://github.com/bbandcc/swe-agent-core/commit/3d0a055310a3588a5f557dadc678e63eb5a270ed)，已通过[双平台 CI 52778705609](https://github.com/bbandcc/swe-agent-core/actions/runs/52778705609)（Ubuntu `163361762891`、Windows `163361763890`）。429 项来源中 428 项逐字节相同，`docs/STATUS.md` 经过核准的四行财务脱敏。正式封板归档只更新文档和脱敏证据，零代码改动。该归档提交自身的双平台托管 CI 待推送后核验。
- 当前支持选择为 **183 个显式目标**。在上述代码基线，本地 `unittest` 和 `pytest` 各收集 **1,448** 项，均为 **1,426 通过 / 22 跳过 / 0 失败**。下方保留历史基线和当时的待验证记录。
- `12f0b95943c5` 唯一一轮固定四题 `C11` 为 `COMPLETED`（退出码 0），**4/4 完成并 `CLEANED/owner_sealed`，0/4 解决，0 排除**。53 请求保守结算 **¥0.355282**，无模型截断、无效响应、编辑匹配拒绝或运行基础设施故障事件。8 个已登记容器均移除，前后 Docker 资源集合一致。Sphinx 候选在后置测试出现错误并被拒收，另见[逐题结果](NATIVE_RESEARCH.md)。
- 由 R0–R12 的确定性编辑、双阶段验证和预算门禁延伸到 Windows 瞬时重命名有界重试，以及容器创建前失败与已封口租约解耦。本轮支持对工程执行闭环的判断。四题结果显示非思考配置的候选能力仍有限，已定位三项控制面改进，模型贡献待对照实验区分。主评测 16 题、历史冻结账本和各四题面板独立计数。C0 保持默认且独占 main16，实验档保持关闭。

## 当前验证基线（2026-12-30）

- R12 源码 `feaaba3` 对应[公开提交 d8290aa](https://github.com/bbandcc/swe-agent-core/commit/d8290aae553b21bca8e8366a005fa1b0aa7a0a54)，唯一父提交 `c989ad6`，来源清单 429 项（428 项逐字节一致，`docs/STATUS.md:18` 核准 52 字节脱敏变换）。[main push CI 52675434945](https://github.com/bbandcc/swe-agent-core/actions/runs/52675434945) 成功，Ubuntu `163016502646`、Windows `163016503103` 均通过。该回执仅覆盖 `feaaba3`。
- `feaaba3` 固定四题 C0 早停实证（独立分母，不与历史轮次混用）：计划 4、启动 2、完成 2、解决 0、排除 0，状态 `STOPPED / cleanup_unsealed`（退出码 2）；C11 零启动（仅零请求预检）。Sphinx-8435 15 请求保守结算 ¥0.093408、`CLEANED/owner_sealed`；sklearn-13142 12 请求保守结算 ¥0.080286，post 阶段 `freeze_candidate` 失败且未创建 post 容器，触发 `native_binding_conflict` 致正式清理标为 `UNKNOWN`，底层租约已封口且唯一 baseline 容器已移除。合计 27 请求保守结算 ¥0.173694、含预留峰值 ¥0.235758、`held=0`、`unknown=false`，Docker 零残留，原 4 元冻结账本未变。
- 本次离线修复 Windows `freeze_candidate` 瞬时重命名重试与无路径错误子码保留，以及容器创建前验证失败的已封口租约绑定语义（保持 `accepted=false`、`resolved=false`、`infra_error=native_verification_error`，反向已创建容器缺回执或未封口仍严报 `native_binding_conflict` 与 `cleanup_unsealed`）。本修复提交待独立复审、全量双套件及自身双平台 CI 核验，不沿用 `52675434945`；C0 默认，R7 与 C5–C11 关闭，main16 仅接受 C0。
- 前序 R11 源码 `b399bcbd` 对应[公开提交 c989ad6](https://github.com/bbandcc/swe-agent-core/commit/c989ad644b8f8d3b08e513171e253c86a5fbf85b)，唯一父提交 `d18931b`，来源清单 428 项。[main push CI 52574620842](https://github.com/bbandcc/swe-agent-core/actions/runs/52574620842) 第 1 次运行成功，Ubuntu `162675384280`、Windows `162675383843` 均通过。该回执仅覆盖 R11。

## 历史验证基线（2026-12-29）

- 源码 `9046828` 对应[公开提交 c6f2c9c](https://github.com/bbandcc/swe-agent-core/commit/c6f2c9c6461cb08f4207b72958f603126d545938)，父提交 `98f0c9e`，清单 427 项。[main push CI 52457613142](https://github.com/bbandcc/swe-agent-core/actions/runs/52457613142) 首次运行成功，Ubuntu `162278529215`、Windows `162278528814` 均通过 unittest、pytest 和编译门禁。两套件覆盖同一选择（182 个显式目标，1,391+ 用例），跳过项单列。
- 已离线对齐 ResearchStep 工具提示、结构化失败分类和 compact_plan 的 PlanStatus 约束。没有修复后的实跑数据。C0 默认，R7 与 C5–C10 关闭。
- 本次展示文档、提示文件 LF 规范化和 P2 防御分支测试待自身双平台 CI 独立核验。

## 历史快照（2026-12-29，R10 `8d14788` C8 固定四题）

- [公开快照 98f0c9e](https://github.com/bbandcc/swe-agent-core/commit/98f0c9ec03101bcda7baba02da856bb37362160f) 的 main push [CI 52339679056](https://github.com/bbandcc/swe-agent-core/actions/runs/52339679056) 在 Ubuntu 和 Windows 均成功。
- 唯一 C8 开启思考并应用 `compact_plan_v1`，输出上限 4096。计划、启动、完成各 4 题，**解决 0/4，排除 0**。两题计划提取截断，两题结构化输出拒收，均停在 Architect。四题均 `CLEANED/owner_sealed`，无编辑或原生验收。
- 13 请求保守结算 ¥0.210108，含预留峰值 ¥0.245698，未决 0。本轮与下列历史快照及其他评测各用独立分母。C0 保持默认，C6–C10 关闭。

## 历史快照（2026-12-28，R10 C6 固定四题）

- [公开快照 d0d0369](https://github.com/bbandcc/swe-agent-core/commit/d0d03691f9f1acfcdf365af3cec23f0853eb604c) 的 main push [CI 52199531681](https://github.com/bbandcc/swe-agent-core/actions/runs/52199531681) 在 Ubuntu 和 Windows 均成功。
- C6 开启思考，输出上限 4096。计划、启动、完成各 4 题，**解决 0/4，排除 0**。四题末次 Architect 输出均触顶，记录 `model_output_truncated`，无编辑或原生验收。四题均 `CLEANED/owner_sealed`，批次能在单题失败后继续。
- 14 请求保守结算 ¥0.256426，未决为零。截断仍存在，无同提交对照，不能推断模型或思考模式优劣。C0 保持默认，C6 默认关闭。与下列中断批次及其他评测分列。

## 历史快照（2026-12-27，R10 `f188404` C6 首题中断）

- [公开快照 03bb344](https://github.com/bbandcc/swe-agent-core/commit/03bb3440f869e27a51871ca4d47adcb21eef9d80) 的 [CI 51968535485](https://github.com/bbandcc/swe-agent-core/actions/runs/51968535485) 在 Ubuntu 和 Windows 均成功。
- 唯一 C6（思考开启，输出上限 4096）计划 4 题，启动 1、完成 0、解决 0、排除 0。Sphinx-8435 第四次 Architect 调用的 4096 个输出 token 全为推理，记录到 `length` 和 `LengthFinishReasonError`，批次 `STOPPED / native_execution_failed`。其余三题未启动，无完成样本，不计算解决率或推断思考模式优劣。
- 4 请求保守结算 ¥0.056398，未决为零。正式清理 `UNKNOWN`、未封口，独立租约已关闭并完成清理，后检未见 Docker 新增残留。保持 C0 默认、C6 关闭，与既有评测分列。

## 历史快照（2026-12-26，R9 `22882b8` 离线门禁与固定 4 题对照）

- **离线切片与托管 CI**：`22882b8` 完成验证反馈模型视图压缩、末次编辑请求预留、拒收及阶段用量细分、`C5` 一次格式纠错。Wave 9/R9 官方本地 `unittest` / `pytest` 双套件 `1,326/1,326`。公开快照 [`e935cdc`](https://github.com/bbandcc/swe-agent-core/commit/e935cdc1074d722779b1cc2900b4e9d98b8ef1d1) 通过 [CI `51894466279`](https://github.com/bbandcc/swe-agent-core/actions/runs/51894466279)（Ubuntu `160443266119`、Windows `160443266451`）。测试数量来自本地门禁交接，托管回执记录双平台运行结论。
- **固定面板单变量对照**：`C5`（`format_retry_limit=1`）4 题计划、启动并完成，解出 `0/4`，47 请求，保守 `¥0.301976`。`sklearn-13142` 触发一次修复，反馈模型视图在 `1024 B` 上限内，无 `COMBINED_INPUT_LIMIT` 拒发。`C4`（`bounded_f2p_feedback`）计划 4 题，启动并完成 3 题，解出 `0/3`，48 请求，保守 `¥0.315084`。`astropy-14995` 因档内余额 `¥0.084916` 低于启跑预留 `¥0.114688` 未启动，终态 `STOPPED / budget_exhausted`。七份已启动试次均为 `CLEANED/owner_sealed`。
- **预算与策略**：总批准 `¥0.80`，保守费用 `¥0.617060`，余 `¥0.182940`。`C0` 仍为默认，`C5`、`C4` 和 R7a–R7d 继续默认关闭。两档各用独立分母，与 `main16` `1/16`、历史 4 槽及阶段 A 各轮分列。私有归档见 `R9_22882B8_C5_C4_REPORT.md`。

## 历史快照（2026-12-25，双平台 CI `51778143262` 与 R8 `34fa73d` `main16` `C0` 16 题主评测实证归档，基线 `34fa73d`）

- **双平台托管 CI 已验证（`34fa73d`／公开快照 `1523ccb`）**：扩展 16 槽冻结分批主评测入口、跨批止损账本与 `main16` 13 通用执行器（含带 `pandas_root` `/trusted-pandas` 投影校验的 `XARRAY4094`）+ 3 专用具体执行器（`FLASK5063`、`SYMPY14308`、`XARRAY4493`；全 20 题共 13 通用 + 7 专用）的私仓提交 `34fa73ddab4820d0ae1ae49a6ec5e79751945e4b`（Wave 7D 本地门禁 `unittest` / `pytest` 双套件各 `1,316/1,316` 通过）对应的脱敏公开快照 [`1523ccb`](https://github.com/bbandcc/swe-agent-core/commit/1523ccb30c70f68adcfbff5d46633555b276be16)（父提交 `6020a8c`，Wave 7E 公开快照发布记录共 418 文件）已通过 GitHub Actions `ubuntu-latest` + `windows-latest` 双平台托管 CI [`51778143262`](https://github.com/bbandcc/swe-agent-core/actions/runs/51778143262)（双端 `success`，`ubuntu-latest` job `160071055356`、`windows-latest` job `160071055096`，经 `orca_github_app_webhook_verified` 认证，回执归档于 `PUBLIC_PUSH_RECEIPT.json` 及 `ci-receipt-34fa73d-jobs.json`；CI 回执仅记录 CI 结果与提交绑定，不含全量测试明细日志与文件清单）。
- **R8 `34fa73d` `main16` `C0` 16 题分批主评测实证（独立分母 `1/16`，不混历史槽与阶段 A 小样）**：按 2026-12-25 官方峰值价 `0.04 / 2 / 8` CNY/1M tokens，在专项批准跨批总上限 **`¥2.40`**（每批 `--budget-cny 0.80`、单题上限 `¥0.20` 或 `20` 请求）内，使用 `deepseek-v4-flash`（`thinking="disabled"`、`max_output_tokens=2048`、R7a–R7d 全关的 R8 默认 `C0`，`semantic_config_digest=948b5b80...b4b5`，区别于通用夹具默认摘要 `a46a98fd...c2ba`）在干净 `34fa73d` 上顺序跑完 `B1`–`B4` 全部 16 个槽：
  - **四批与整批核心结果**：`4/4` 批全部 `COMPLETED`（`16/16` 完成、**`resolved=1/16 = 6.25%`**、`207` 次 API 请求、`usage_coverage=1.0`、输入 `499,233` / 输出 `36,306` tokens、峰值保守总费用 **`¥1.288914`**、批准 `¥2.40` 跨批余 **`¥1.111086`**、`held_microcny=0`、`unknown=false`、**`13/16` 完成 `checked_sha256 == final_sha256` 字节审计比对（`B3.2`/`B3.4`/`B4.3` 的 `checked_sha256` 为空）、`16/16 CLEANED/owner_sealed` 清理封口**、32 行 `main16-slots.jsonl` `16` 对 `CLAIMED`/`FINISHED` 完整闭合）。分批明细：`B1` `0/4`（`40` reqs，`97,461 / 6,734` tokens，`¥0.248794`）；`B2` **`1/4`**（`45` reqs，`105,028 / 7,181` tokens，`¥0.267504`；其中 **`astropy__astropy-6938` 端到端解出**，`7` 请求、`12,725 / 1,036` tokens、`¥0.033738`、S1 `["first"]` 修改 `astropy/io/fits/fitsrec.py`、`2/2` F2P `FAILED→PASSED` + `11/11` P2P `PASSED`、`accepted=true`、`audited=true`）；`B3` `0/4`（`56` reqs，`133,618 / 12,006` tokens，`¥0.363284`）；`B4` `0/4`（`66` reqs，`163,126 / 10,385` tokens，`¥0.409332`）。
  - **15 道未解题客观分布（单次实测观测，不做超出数据的因果或显著性断言）**：原子编辑总计 `first: 11 / rejected: 13`（首击率 `45.83%`）；15 道未解题中，`8` 题在 Developer 编辑阶段被拒收或净零 `NOOP` 未落盘（`5` 题 `invalid_model_response` 块解析拒收 + `1` 题 `MATCH_AMBIGUOUS` + `1` 题 `MATCH_NOT_FOUND` + `1` 题单步 `NOOP`，后置 P2P 均 `100%` 全过）、`3` 题补丁落盘且后置 P2P `100%` 全过零回归但 F2P 仍失败（`pylint-7228`、`matplotlib-23913`、`django-13768`）、`2` 题落盘后置验证判 `EVIDENCE_INSUFFICIENT` / `native_verification_error` 零误收（机制各异：`django-15252` 后置验证用例结果缺失/不完整、`2` F2P 与 `34` P2P 均 `NOT_RUN`；`sympy-18835` 后置 `test_uniq` 仍抛未准入 `ERROR`）、`1` 题落盘引发 `2` 项 P2P 回归被 S2 精确拦截触发 `repairs=1` 并在用满 20 请求后下一步被本地 `COMBINED_INPUT_LIMIT` 零费预拒（`flask-5063`，`reason="model_request_rejected"`）、`1` 题在多文件编辑阶段触达 `20` 请求上限熔断（`sympy-14308`，`reason="model_request_limit_exceeded"`）。
  - **严格分母隔离与 R7 开关裁决**：本 `34fa73d` `main16` `C0` 16 题主评测（`1/16`）与原 4 元冻结账本历史 4 槽（`requests-3362` / `flask-4045` / `pytest-9359` / `seaborn-3010`，跑在早期 4 个旧提交，原账本 `.research-cache/native-unhinted20-four-cny-v1/batch.jsonl` SHA-256 `5d409781e5f73b905e5603c39a8e90fd32758c550e3b5264ad865160183df080` 未动）及前序阶段 A 固定 4 题小样各轮次（`ae5aca8`、`a74a82e`、`6f3dcff` `1/4`、`c222d8b` `C0`/`C3`）全部独立单列、永不混用分母；结合 `ae5aca8` 五档与 `c222d8b` `C0`/`C3` 消融证据，**R7a–R7d 继续保持默认关闭（`OFF`）**。逐题明细与架构复盘见 [原生研究边界](NATIVE_RESEARCH.md) 与 [架构与不变量](ARCHITECTURE.md)，完整逐题实证见本地归档 `R8_MAIN16_34FA73D_REPORT.md`。

| 批次 | 状态 | 完成 / 解决 | 请求数 (`usage=1.0`) | 峰值保守费用 (CNY) | S1 编辑 (`first / rejected`) | F2P / P2P (`通过/总数`) | 清理与封口 |
| :--- | :--- | ---: | ---: | ---: | :--- | :--- | :--- |
| **`B1`** | `COMPLETED` | `4/4` / `0/4` | `40` | `0.248794` | `1 / 3` (`25.00%`) | `0/6` · `259/259` | `4/4 CLEANED/owner_sealed` |
| **`B2`** | `COMPLETED` | `4/4` / **`1/4`** | `45` | `0.267504` | `2 / 3` (`40.00%`) | `2/6` · `372/372` | `4/4 CLEANED/owner_sealed` |
| **`B3`** | `COMPLETED` | `4/4` / `0/4` | `56` | `0.363284` | `4 / 3` (`57.14%`) | `0/5` · `881/956` | `4/4 CLEANED/owner_sealed` |
| **`B4`** | `COMPLETED` | `4/4` / `0/4` | `66` | `0.409332` | `4 / 4` (`50.00%`) | `0/6` · `1,760/1,875` | `4/4 CLEANED/owner_sealed` |
| **总计** | **`4/4 COMPLETED`** | **`16/16` / `1/16`** | **`207`** | **`1.288914`** | **`11 / 13` (`45.83%`)** | **`2/23` · `3,272/3,462`** | **`16/16 CLEANED/owner_sealed`** |

## 历史快照（2026-12-25，双平台 CI `51744458719` 与 R8 `c222d8b` `C0` / `C3` 双档对照实证收口，基线 `c222d8b`）

- **双平台托管 CI 已验证（`c222d8b`／公开快照 `6020a8c`）**：落地 3 项定向离线提效（按行号与符号精准读段、`MATCH_AMBIGUOUS` 消歧上下文、`NOOP` 有界重试与非空诊断）的私仓提交 `c222d8b6e783e2a6a97643a605aa17172547e367`（本地双套件 `1,304/1,304` 通过 + 独立高配复审 `GO`）对应的脱敏公开快照 [`6020a8c`](https://github.com/bbandcc/swe-agent-core/commit/6020a8c4e7a68860783b6e41151319e583b3c96c)（父提交 `cc59956`，418 文件）已通过 GitHub Actions `ubuntu-latest` + `windows-latest` 双平台托管 CI [`51744458719`](https://github.com/bbandcc/swe-agent-core/actions/runs/51744458719)（双端 `success`，jobs `159962738598` / `159962738939`，经 `orca_github_app_webhook_verified` 认证，回执归档于 `PUBLIC_PUSH_RECEIPT.json`）。
- **R8 `c222d8b` 固定 4 题 `C0` / `C3` 双档对照实证与收口裁决（独立归档，不混分母）**：按 2026-12-25 官方峰值价 `0.04 / 2 / 8` CNY/1M tokens 在专项批准 **`¥1.20` 硬上限**（每档 `--budget-cny 0.60`，预检 `ready_for_r8_gates=true`、`real_model_requests=0`、`issues=[]`）内，使用 `deepseek-v4-flash`（`thinking="disabled"`）依次在干净 `c222d8b` 上实跑固定 4 题 `C0` 与 `C3`（唯一变化 `local_retry_limit: 0 → 2`）：
  - **`C0`（默认基线）**：`COMPLETED`、**`0/4 resolved`**、`edits: first 2 / rejected 3`（首击率 **`40%`**）、`43` 请求、`100%` usage、`108,074 / 7,886` tokens、峰值保守费用 **`¥0.279236`**、`held_microcny=0`、`4/4 CLEANED/owner_sealed`（单次 4 题对比中观测到请求数较 `6f3dcff C0` 降 `25.86%`、保守费用降 `24.29%`，每题 `10–11` 请求零触限，且 `sphinx-8435` 在近四个完整 C0 轮次（`ae5aca8` / `a74a82e` / `6f3dcff` / `c222d8b`）中首次在 S1 落盘第一处编辑；单次小样本不做跨版本因果归因）；
  - **`C3`（`local_retry_limit=2`）**：`COMPLETED`、**`0/4 resolved`**、`edits: first 1 / corrected 2 / rejected 1 / retry_failed 2`（首击率 `16.67%`、**局部自纠转化 `2` 次 / `50%`**）、`57` 请求、`100%` usage、`139,526 / 9,423` tokens、峰值保守费用 **`¥0.354436`**、`held_microcny=0`、`4/4 CLEANED/owner_sealed`（`pylint-7228` 8 请求自纠落盘，后置验证 P2P 10/10 通过，但 F2P 两项仍失败；`astropy-14995` 自纠落盘后被 S2 精确拦截 2 项 P2P 回归并触发 1 轮有界修复，`sphinx-8435` 与 `astropy-14995` 2 题触达 20 请求上限）；
  - **预算、账本与协议 §3.3 裁决**：本批累计峰值保守费用 **`¥0.633672`**；原 4 元 20 题冻结账本（SHA-256 `5d409781e5f73b905e5603c39a8e90fd32758c550e3b5264ad865160183df080`，4 已用 / 16 未用）零变动。按协议 §3.3，`C3` 虽观测到 `50%` 编辑自纠转化率，但同提交较 `C0` 多消耗 `14` 请求与 `¥0.075200` 且未提升解决率（`0/4` vs `0/4`），故**继续保持 R7a–R7d（含 `C3`）默认关闭**；不同版本单次 4 题解出率在 `1/4`（`6f3dcff C0`）与 `0/4`（`c222d8b C0/C3`）间存在波动，单次小样本不足以分离因果或做统计显著性结论，同 4 题继续微调信息增益有限，建议由主人拍板切入 R8 原 4 元剩余 16 槽正式评测或求职展示收口；详见本地归档 `R8_C222D8B_C0_C3_REPORT.md`。

## 历史快照（2026-12-25，双平台 CI `51722581519` 与 R8 阶段 A `C0` `6f3dcff` 破零实证归档，基线 `6f3dcff`）

- **双平台托管 CI 已验证（`6f3dcff`／公开快照 `cc59956`）**：修复 `a74a82e` `C0` 暴露的 5 项离线核心根因提交 `6f3dcff3574de1737ffcd78ec772cfa8e7b9018f`（本地双套件 `1,289/1,289` 通过 + 独立高配复审 GO）对应的脱敏公开快照 [`cc59956`](https://github.com/bbandcc/swe-agent-core/commit/cc599564eaa6cec674427abd1b1b6d7db3a1a744)（父提交 `ddddc75`，418 文件）已通过 GitHub Actions `ubuntu-latest` + `windows-latest` 双平台托管 CI [`51722581519`](https://github.com/bbandcc/swe-agent-core/actions/runs/51722581519)（双端 `success`，经 `orca_github_app_webhook_verified` 认证，回执归档于 `PUBLIC_PUSH_RECEIPT.json`）。
- **R8 阶段 A `C0`（`6f3dcff`）固定 4 题实跑破零实证（独立归档，不混分母）**：按 2026-12-25 官方峰值价 `0.04 / 2 / 8` CNY/1M tokens（专项批准上限 `--budget-cny 0.80`）在 `6f3dcff` 上实跑默认 `C0` 固定 4 题面板，整档 `COMPLETED`（`4/4` 完成、**`resolved=1/4`**、S1 编辑首击命中率 **`57.1%`** 即 `4/7`、`58` 请求、`usage_coverage=1.0`、输入 `145,426` / 输出 `9,746` tokens、峰值保守费用 **`¥0.368820`**、`held_microcny=0`、`4/4 CLEANED/owner_sealed`，非供应商扣款账单）。其中 **`scikit-learn__scikit-learn-13142` 端到端解出**（`12` 请求、`¥0.075654`、S1 `1/1` 首击命中，仅修改 `sklearn/mixture/base.py:276` 恢复最佳参数后 `return self.predict(X)`，2/2 F2P `FAILED→PASSED` + 54/54 P2P `PASSED`、`accepted=true`、`audited=true`）。相比 `ae5aca8`（`0/4`、`¥0.211102`、`0%` 首击、2 `model_output_invalid` + 1 预算截断）与 `a74a82e`（`0/4`、`¥0.368630`、`0%` 首击、3 pre-S1 解析拒收 + 1 `ORIGINAL_TASK_LIMIT`），`6f3dcff` 实现 **`0` `model_output_invalid`、`0` `ORIGINAL_TASK_LIMIT`、`0` 预算截断、`4/4` 全部到达 S1 `WorkspaceEditor.stage` 并完成双端验证（P2P 全绿零回归）**。Codex（`gpt-6.3-astra high`）只读深度诊断确认其余 3 题根因：`sphinx-8435`（`8` reqs）到达 S1 报 `MATCH_AMBIGUOUS`（只读 `70000–72048B`，错过 `69555/84890B` 两处目标且计划误判单入口）；`astropy-14995`（`18` reqs）已准确定位 `_arithmetic_mask` 但未读到第 `523` 行，两步均为 `NOOP`（`graph.py:328-350` 不重试 `NOOP`）；`pylint-7228`（`20` reqs）打通 `ORIGINAL_TASK_LIMIT` 且 `3/3` S1 首击落盘，但 4 规划 + 13 研究 + 3 编辑耗满 20 请求（无第 21 请求可供 `C4` 修复）且补丁未覆盖 `regexp` 映射。工程决策**暂缓盲跑 `C3`**（仅 Sphinx 可触发且 `1200` 字符回显仍错过两处），**保持 R7a–R7d 默认关闭**，原 4 元 20 题冻结账本（SHA-256 `5d409781...080`，4 已用 / 16 未用）零变动；详见本地归档 `R8_STAGE_A_C0_6F3DCFF_REPORT.md`。

## 历史快照（2026-12-25，双平台 CI `51634980804` 与 R8 阶段 A `C0` 复测归档，基线 `a74a82e`）

- **双平台托管 CI 已验证（`a74a82e`／公开快照 `ddddc75`）**：离线修复收口提交 `a74a82edf5e0653771191bc6cdac8c7d13aaa130` 对应的脱敏公开快照 [`ddddc75`](https://github.com/bbandcc/swe-agent-core/commit/ddddc759dec75db7496510c7618cf53c147e7fe2)（父提交 `e263146`，418 文件）已通过 GitHub Actions `ubuntu-latest` + `windows-latest` 双平台托管 CI [`51634980804`](https://github.com/bbandcc/swe-agent-core/actions/runs/51634980804)（双端 `success`，经 `orca_github_app_webhook_verified` 核验，回执归档于 `PUBLIC_PUSH_RECEIPT.json`）。
- **R8 阶段 A `C0` 固定 4 题复测实证（独立归档，不混分母）**：按 2026-12-25 官方峰值价 `0.04 / 2 / 8` CNY/1M tokens（`--budget-cny 0.60`）在 `a74a82e` 上复测默认 `C0` 4 题面板，整档 `COMPLETED`（`56` 请求、`usage_coverage=1.0`、输入 `143,027` / 输出 `10,322` tokens、峰值保守费用 **`¥0.368630`**、`held_microcny=0`、`0/4 resolved`、`4/4 CLEANED/owner_sealed`）；阶段 A 累计保守费用 **`¥1.747150`**（严守 `<= ¥2.00` 总授权硬上限，非供应商扣款账单）。相比 2026-12-23 旧 `C0`（`ae5aca8`），`model_output_invalid` 从 `2/4` 降至 **`0/4`**、单题预算预留早停从 `1/4` 降至 **`0/4`**，进入 Developer 编辑阶段并完成基线+后置验证的题目从 `1/4` 增至 **`3/4`**；轨迹与 SQLite writes 诊断确认这 3 题并非到达 `WorkspaceEditor.stage` 后匹配失败，而是全在 `agent/developer/editing.py:99-121` 先于 `WorkspaceEditor.stage` 被块解析前置拒收（`rejected / invalid_model_response`，未构造 `EditProposal`，零 P2P 回归；由 Developer 研究末条纯文本 `[UNTRUSTED TOOL CALL]`/`tool_calls=[]` 空耗 `¥0.254164`、`workflow_support.py:91` 转入编辑、`create_diff_prompt.md` 残留 `First conduct the research`、编辑仅见文件前 `2048B` 且丢弃 80%+ 历史，以及 Architect 单轮研究在 `sklearn-13142`/`astropy-14995` 锁错文件共同导致），另 `pylint-7228` 在第 4 次调用 `extract_implementation_plan` 时触发 `repository_runtime.py` `8192B` 联合投影 `ORIGINAL_TASK_LIMIT` 本地零费拒绝（`not_dispatched`）。工程决策**暂缓盲跑 `C3`**，优先离线修复上述 5 项结构性缺陷；按协议**保持 R7a–R7d 默认关闭**，原 4 元 20 题账本（SHA-256 `5d409781...`，4 已用 / 16 未用）零变动，暂不开启阶段 B 16 槽派发；详见本地归档 `R8_STAGE_A_C0_RETEST_REPORT.md`。

## 历史快照（2026-12-24，R8 阶段 A 离线修复收口）

- `8af5144` 将计划格式纠错限制为一次，并按请求上界动态预留费用。本轮补齐 UNKNOWN 支出锁定、纠错遇预算或 deadline、严格 JSON 拒绝、原生审计失败四类离线回归。
- 新版准确源码尚未推送公开快照，待跑 Windows/Linux 双平台 CI。`51321975911` 仅验证 2026-12-23 的 `ae5aca8` 对应公开快照。阶段 A 冻结实证仍以当日归档为准，后续复测及阶段 B 派发待定。

## 历史快照（2026-12-23，R8 阶段 A 五档实跑与双平台 CI `51321975911`，基线 `ae5aca8`）

- **源码已确认**：
  - **R6 声明式执行器收敛**：`NoTlsRunnerProfile` + `GenericNoTlsNativeRunner` 与封闭 `NativeBaselineErrorPolicy`（仅限 `django__django-15252` 与 `sympy__sympy-18835` 基线，含严格重复 traceback 标题投影）已接入剩余全部 13 题，连同此前 7 个具体原生执行器覆盖 **20/20 固定 SWE-bench 基准任务**；`agent/evaluation/native_xarray4094.py` 仅为 `XARRAY4094` 提供经树哈希校验（`b727bc7d...`）的 `/trusted-pandas` 只读非 `noexec` 绑定挂载；`repository_observer.py` / `repository_candidate.py` 已支持受控 `max_entries`（4096/8192）并绑定目录枚举身份、拒绝祖先重解析点。顶层 `agent/graph.py` 保持零单题硬编码。
  - **R7a–R7d 核心引擎与 R8 真实对照派发器**：已合入观测折叠（`last_n_observations`）、可配置研究轮次（`ArchitectRuntime.research_round_limit`）、单文件事务内局部编辑自纠（`DeveloperRuntime.local_retry_limit`）、可选有界 F2P 反馈修复（`RepairPolicy.BOUNDED_F2P_FEEDBACK`，默认与原生路径均保持 `REGRESSION_ONLY`）及统一 `RunConfig`/`semantic_config_digest` v7 绑定（`d4d50f2`）。Codex 在 `525a8e5` 落地 R8 单臂对照派发器，并在 `ae5aca8` 修复了单题触限误中止整档的缺陷（仅在 `spend["unknown"]` 或档内余额 `< RESERVE_MICROCNY` 时中止整档）。
- **测试与双平台托管 CI 已验证**：
  - **最新双平台托管 CI（`ae5aca8`／公开快照 `e263146`）**：脱敏公开快照 [`e263146`](https://github.com/bbandcc/swe-agent-core/commit/e2631460b2a759e6c4c58cefa2aab20f2db3358d)（418 文件，416 源码 blob 与 `ae5aca8` 逐字节一致）已通过 GitHub Actions 双平台托管 CI [`51321975911`](https://github.com/bbandcc/swe-agent-core/actions/runs/51321975911)（`ubuntu-latest` job `158547207399` `8m 38s`、`windows-latest` job `158547207783` `16m 58s` 双通过，0 失败）；其前序含 R8 派发器的快照 [`3eef499`](https://github.com/bbandcc/swe-agent-core/commit/3eef499fe294fae67cee0ad16616e5a618c9d11d)（对应 `e2871f3`）亦通过双平台 CI [`51296350101`](https://github.com/bbandcc/swe-agent-core/actions/runs/51296350101)（`16m 47s`，0 失败）。`51007684212` 双平台原始日志已按原始字节归档并禁止 Git 换行转换（`e2871f3`）。
  - **本地 Linux Docker 累计 20/20 原图闭环**：此前 7 个具体执行器已有闭环记录；R6.3 全部 **13/13 题**已在本地 Docker Desktop `29.8.2 linux/x86_64` 完成零模型费用生产图闭环（`completed / improved / CLEANED(owner_sealed) / sqlite_seal_matches=true / bindings_count=2`，完整记录见本地私有归档 `R6_REAL_DOCKER_CLOSURE_REPORT.json`）。
  - **R8 阶段 A 真实模型五档对照实跑（2026-12-23，独立小样分母，¥2.00 总硬上限）**：使用 `deepseek-v4-flash`（`thinking="disabled"`、`max_output_tokens=2048`、`TRIAL_LIMIT_MICROCNY=200000`、`RESERVE_MICROCNY=114688`）在 4 题固定面板（`sphinx-8435`、`sklearn-13142`、`pylint-7228`、`astropy-14995`）完成实跑。首轮 `e2871f3` `C0` 在第 1 题（`¥0.089410`，15 请求，`first_hit_rate=1.0`，`CLEANED/owner_sealed`）暴露整档误中止缺陷后即时停跑并保留原件；修复提交 `ae5aca8` 过 CI 后以每档 `--budget-cny 0.38` 跑完 `C0`–`C4` 全部 **20/20 题**（全部 `COMPLETED`、`usage_coverage=1.0`、`held_microcny=0`、`0` 基建故障、`0` 误判、`20/20 CLEANED/owner_sealed`）：`C0` `¥0.211102`（31 req）、`C1` `¥0.266072`（40 req）、`C2` `¥0.270636`（39 req）、`C3` `¥0.270428`（41 req）、`C4` `¥0.270872`（40 req），五档 `resolved` 均为 **`0/4`**。含首轮截断 `C0` 共 21 题、206 请求，累计峰值保守估算 **`¥1.378520`**（严守 `<= ¥2.00`，余 `¥0.621480`，非供应商扣款账单）。按实证决策**保持 R7a–R7d 默认关闭**；完整脱敏摘要与复盘见本地私有归档 `R8_STAGE_A_REPORT.md` 与 `STAGE_A_SUMMARY.json`。
- **仍待实验 / 未完成**：① 离线修复本次实测暴露的两大核心瓶颈：固定全额预留下，下次请求准入前的已结算触发阈值仅 `¥0.085312`（即累计已结算超过该阈值、剩余余额 `< RESERVE_MICROCNY ¥0.114688` 时拒发下一请求，并非单题硬花费上限，实际如 `ae5aca8` `sklearn` 已结算至 `¥0.088026` 后熔断；12/20 题触发 `model_request_limit_exceeded` 提前熔断、未达 post 或 `C4` 修复）与结构化输出失败（5/20 题在 4–6 请求即触发 `model_output_invalid`）；② 原 4 元 20 题账本维持 4 槽已占（仅 3 题实际模型调用/19 请求/0 解决、峰值保守估算 0.098730 元，SHA-256 `5d409781...` 未变）、16 槽未用，在解决上述两项根因前不开启阶段 B 16 槽派发；③ 独立 Windows 实验室隔离安全恢复继续后置，不阻塞 Linux 主线。

## 历史快照（2026-12-22，R6 20/20 声明式收口 + R7a–R7d 离线合入，基线 `f66c51a` / `7c7bcf8`）

- **本地离线门禁**（`f66c51a`）：175 个支持目标覆盖 XARRAY4094 独立测试与观测折叠/局部自纠用例，Windows 本地 unittest 与 pytest 各收集 1,266 项、各通过 1,244、跳过 22、失败 0，独立 wheel 冒烟 2/2 通过。
- **双平台托管 CI（`3e6b457`）**：修复 `windows-latest` 8.3 短路径 `RUNNER~1` 夹具后的公开快照 [`3e6b457`](https://github.com/bbandcc/swe-agent-core/commit/3e6b457c8d293538ed37a1e18f6f5009d256ae08) 通过双平台 CI [`51007684212`](https://github.com/bbandcc/swe-agent-core/actions/runs/51007684212)（`17m 13s`，0 失败），首轮失败 Run [`50992205617`](https://github.com/bbandcc/swe-agent-core/actions/runs/50992205617) 与双平台原始日志已按原始字节归档于本地 `ci-51007684212`。

## 历史快照（2026-12-14，R5 基线 `df533d9`／公开 `2c0d545`）

20/20 作者环境校准完成，16/16 未用槽完成本地三组候选执行控制。7/20 已打通生产原图/SQLite 闭环（Requests 3362、Flask 4045、Pytest 9359、Seaborn 3010、Xarray 4493、Flask 5063、SymPy 14308），其余 11 题待接持久所有者/原图/SQLite，Django 15252 与 SymPy 18835 待受控 `ERROR` 基线准入。

R5 清理与验证已完成（去除顶层图单实例硬编码并统一 `xarray4493`/`flask5063`/`sympy14308` 终态资源封口；补齐 `test_native_flask5063`、`test_native_sympy14308`、`test_native_xarray4493_archive` 与 `test_windows_env_compat` 并入 CI 白名单；删除死代码 `helpers/tools.py` 并移除 4 项闲置依赖 `gitingest`/`diff-match-patch`/`thefuzz`/`fuzzysearch`）。本地全量支持选择（1,226 项）在 `unittest`/`pytest` 均 1,205 通过/21 跳过/0 失败；脱敏公开快照 [`2c0d545`](https://github.com/bbandcc/swe-agent-core/commit/2c0d54569a6578601f7be808630f7c856b386cc0) 已通过 GitHub Actions 双平台托管 CI [`49314852481`](https://github.com/bbandcc/swe-agent-core/actions/runs/49314852481)（`ubuntu-latest` pytest 1,125 通过/101 跳过，`windows-latest` pytest 1,146 通过/80 跳过，均收集 1,226 项、0 失败；原始双平台日志已归档于本地 `ci-49314852481`）。原 4 元 20 题账本保持 4 槽已占（仅 3 题实际模型调用/19 请求/0 解决、峰值保守估算 0.098730 元）、16 槽未用；本阶段无新增付费模型请求。Windows 专项隔离恢复继续后置，不阻塞 Linux 路线。逐题实测见本地私有归档 `LOCAL_CONTINUATION.md`，后续路线见[长期总优化方案](../MASTER_PLAN.md)。以下保留历史快照、已有证据与未承诺范围。

## 最新准确源码交付（2026-12-02）

4ee9e8f／公开3d2773d修复XFAIL/XPASS说明与既有病例别名的误判，66关联及41独立接口检查通过；自身CI46788927951双平台1047项pytest选择成功，172资源fresh独立发行与五类原图Mock通过。11作者环境/4核心图，原账本4槽已占、仅3题实际模型/19请求、16槽未用；其余9环境校准与Windows专项恢复仍未完成。本轮无新增付费模型请求。见本地历史归档 `CONTINUATION_20261202.md`。以下保留历史快照。

## 当前有效状态（2026-12-01）

4个具体原图/SQLite闭环、11个作者校准环境。输入窗口修复准确源码913e4cd／公开dacd0b7自身CI两端成功：Windows pytest1002通过/34跳过，Ubuntu982通过/54跳过，均收集1036项；172资源独立非editable本地发行及五类原图Mock均通过。新研究脚本不借用此前CI。详见本地历史归档 `INPUT_WINDOW_DELIVERY_20261201.md`。

新增Seaborn父shim READY后、GO前容器死亡控制，流程failed/verification_error、无回执、不重放，两次精确清理通过。daemon创建不明、断电/磁盘及Windows隔离恢复仍待验证。原账本4槽占用/16未用，只有3题实际模型/19provider请求、峰值保守估算0.098730元（非账单）；Seaborn本地拒绝0派发，已用槽不重开。Xarray4493完整1853项三控制与独立逐项审计、Sphinx7975真实tox完整8项三控制已通过，不计新模型成绩；剩9个作者环境及16个未用真实任务槽继续准入。下方状态为历史快照。

## 当前有效状态（2026-11-30）

最新0539621组合预算源码自身CI46419304827双平台1009项及161资源独立发行、四类原图回归已通过；下一候选Seaborn3010，Sphinx仍核对Tox／预处理。准确证据见本地历史归档 `CONTINUATION_20261130.md`。10作者校准／3核心图／17真实未用槽、原财务记录及Windows后置保持。

续接：Sphinx8435第十作者校准17项三控制／来源／清理通过；余10环境校准与17真实槽待完成。f34拒绝诊断自身1007项CI与161资源发行通过；后续97618dd组合预算修复55通过／1能力跳过及保存输入零派发前后验证通过，自身新CI／发行／图回归待验，不沿用f34成绩。详见本地历史归档 `CONTINUATION_20261130.md`。

Pytest9359原生候选、持久容器／期限、具体runner、原图／SQLite与中断独立清理已完成。准确源码1e14ced／公开b36a2c8自身CI46380757502成功：pytest各1004项，Ubuntu963通过／41跳过、Windows983通过／21跳过；161资源独立非editable发行通过。当前源码Pytest6SDK默认、8SDK多文件和Requests6／Flask8真实Docker回归均通过，均为Mock控制，不是模型成绩。

原4元20题各一次批次为3题已用、0/3解决、19请求，保守估算0.098730元／非账单、17槽未用，无财务UNKNOWN／持有费用。三题均不重跑；Pytest第三题完成baseline后Developer请求派发前拒绝，未完成post。源码／策略不同，不能当完整holdout。

20镜像／预检、10作者校准、3具体候选／原图。Sphinx7975完整8项作者三控制通过，不等于模型或候选准入。其余10环境校准、剩17题真实评测和更广故障矩阵尚未完成。Windows guest安装后置，旧六入口拒绝，普通Windows CI不替代隔离恢复。

准确证据及后续见本地历史归档 `CONTINUATION_20261130.md`。下方能力与历史材料按各自边界解释；上述准确源码验收不覆盖未来实现。

## 已实现

- 具体Requests与Flask4045原生候选运行器、真实JUnit桥和原图SQLite接线；独立所有者锁及中断后精确清理。Flask完整Mock控制用8次本地SDK响应完成同文件两步编辑，baseline失败→post通过；真实父进程中断仍保留STARTED/无结果、不重放。仅属分别审定的协作式研究profile，Mock闭环不算模型成绩，见[原生边界](NATIVE_RESEARCH.md)。

- Architect→Developer、确定性WorkspaceEditor文件事务、基线/修改后测试和最多两次有限repair。
- 外部注入模型、工作区和配置；SQLite状态/文件对账、预算账本、运行轨迹与结构化终态。
- 有界文本工具、多语言符号子集、目标文件working视图和版本化cursor。
- 每次宿主验证的可信输入准入；已撤回Windows profile的六入口提前拒绝。
- 固定镜像、无网络候选容器与独立observer的受限JSON任务试点；模型请求前人民币预留。
- 固定官方 SWE-bench row 的数据/路径合同、精确 F2P/P2P 判定，以及 Git 快照继承配置隔离。详见[官方实例边界](SWEBENCH.md)；数据准入不等于执行准入或模型成绩。
- 独立协作式官方SymPy源码入口：G/O分离、受限Docker、原图/SQLite接线和新预算门槛。结果标注提示范围与非防伪属性，不升级默认生产支持；真实模型效果须另行预登记运行。

## 已有证据

2026-11-28早期扩展快照（历史）：冻结20个镜像与只读预检均已完成，仍须逐题验收原生环境及执行入口。
原20题中真实Requests一次失败，8请求峰值保守0.030550元、源未改且清理成功；剩余19槽不含本题重试。
旧模型结果与本批不混分母；Windows安装与隔离矩阵继续后置。当前具体版本的CI与费用以其独立报告为准。

2026-11-12首个真实DeepSeek Flash任务通过：7请求，输入7607/输出2046 token，baseline失败→post通过，audit/acceptance/cleanup完整。按官方人民币峰值价保守核算0.031582元；不是供应商扣款账单。

随后独立预登记的三固定任务×三次观察已完成，7/9解决、2/9未解决；sum与sum-squares各2/3、weighted-sum为3/3。共71个实际API请求，峰值价保守核算0.333800元，9行全部保留、候选清理全部通过，无自动重试。见[整理后的结果](evaluation.json)。旧首题不混入新cohort。

两次未解决在8请求额度耗尽后停止：实际已发请求都有usage，guard费用已知；原逻辑账本仍将被拒绝调用记为transport error/unknown，不重写为零费成功。后续代码已用可信本地拒绝类型识别未dispatch：本次known-zero仍FAILED并停止，历史unknown不清零；HTTP/timeout/出站后故障仍UNKNOWN。原失败记录不能隐藏或删去。每题3组stdin属于1个pytest testcase，F2P=1、P2P=N/A；不是holdout、SWE-bench或显著提升证明。

策略最多8请求、每次最大输出2048 token、总预留上界0.917504元。输入上界依固定公开模板/tokenizer推导，软件预算以供应商遵循公开协议和核价为前提。只给已允许工具和G工作区，不给候选容器oracle或凭据。

推导与固定上游源码见本地私有归档 `BUDGET_RESEARCH.md`。只支持受审的纯文本/本地函数协议，新字段和收费工具不能自动沿用此上界。

受影响156项回归、25项试点边界和4项Docker控制已通过；这些数字属于相应固定版本，不能当新CI成绩。新增评测与最终双平台CI以当前交付报告和实际GitHub run为准。

## 后续函数任务观察

三个新函数题（最大连续子数组、严格LIS长度、下中位数）各运行一次，新凭据cohort3/3解决，共23实际请求；峰值价保守核算0.117052元，usage/audit/cleanup完整。任务分别6/6/7组输入，F2P=1、P2P=N/A；仍为自定义单文件算法小样。

此前另一cohort因鉴权条件停止，1行启动且费用UNKNOWN、2行未启动，全部保留。用户本机更新凭据后新编号运行；含原未知请求的累计预留为2.752512元，低于新增批次3元授权。0.117052元只是新cohort的已知峰值保守核算，不是两批总账单。见[公开数据](evaluation-functions.json)。旧3×3不混入新分母。

## 官方实例的独立研究结果

固定SymPy实例的首个真实协作式试点为0/1解决：五个实际请求后，第六个计划提取请求累计18,070字节，超过原16,384字节上限而在本地拒绝；无候选补丁，未进入baseline/post。峰值价保守核算0.023350元、请求预留0.573440元，用量已知且清理完成。这不是供应商账单，也不与前述算法任务混为同一分母。

后续代码将研究读取收窄到同一目标文件，并保留原guard；离线回放和作者Mock不能当作真实模型复测。随后在用户新增1元/一次授权下，clean源码`665d12b`的独立复测为1/1解决（8请求、峰值保守估算0.049174元、严格1项F2P/21项P2P、audit/cleanup通过），原0/1失败保留且不合并cohort，详见本地历史归档 `RETEST_REPORT.md`。两次单次费用授权均已使用，再次收费运行需要新的明确授权。

## 开发验收

```text
uv sync --locked
uv run --locked python -m scripts.demo_s1_editor
uv run --locked python -m tests.test_s5d2_ci_contract --suite unittest
uv run --locked python -m tests.test_s5d2_ci_contract --suite pytest
uv run --locked python -m compileall -q agent tests
```

当前支持选择有 `183` 项显式目标。`feaaba3` 基线曾加载 `1,438` 项用例并通过双平台 CI `52675434945`；本轮离线修复新增定向正负向回归用例并已通过受影响双套件与编译门禁，全量双套件与本修复提交自身的双平台托管 CI 待独立核验。支持选择保留历史测试源码，但不执行已撤回的Windows任务通道。平台或能力skip必须单列。没有检查的编辑为UNVERIFIED，可信fixture执行不是沙箱。源码pilot CLI需要源码中的锁文件、任务和身份，不是wheel中的console入口。

当前支持选择与托管 CI 归属见[顶部 R12 正式工程封板](#r12-正式工程封板2026-12-31)。上段为当时的离线修复记录。

## 未承诺范围

旧Windows AppContainer安全恢复（A3 hardlink/DACL 缺陷）、88包环境、独立大规模 holdout / 通用 SWE-bench 泛化证明、整 trial 跨进程恢复、repo map/缓存/摘要/角色实验继续延期。`main16`（`1/16`）与 Stage A（`6f3dcff` `1/4`）均属固定基线单次描述性观测，不证明一般收益或统计显著性；本地测试不能当托管CI或发行证据。

公开CI快照只包含白名单内的运行代码、测试、必要静态审计工具及整理后的说明。原dirty候选、原始oracle诊断、凭据、私有运行目录与历史投入材料保留本机，禁止随Git分支历史意外发布。
