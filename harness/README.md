# 项目级 Harness

维护 Trina 时，从这里选择要改的模块、失败时应保留的状态、交付前要跑的测试。第一次接手项目，建议按两个层次复验。

1. **跟一次决策。** 做 [pi 底座离线实验](pi-runtime.md)。模型要求先读后写，在读取时加入“先别写”。核对两条回执、一次执行和下一轮模型输入。
2. **跟一份交付。** 做[四任务离线实验](coding-verification.md)。让一次验收失败，核对下游阻塞、重试、集成版本与导出的总补丁。

[需求](../需求/需求.md) · [编程运行时规约](../规约/编程运行时.md) · [机器规则](../规约/规约.json) · [设计决策](../ADR/README.md) · [工作单](project-verification.md) · [运行截图](evidence.md)

## 1. 先分清三种状态

| 你要回答的问题 | 先查哪里 | 什么证据有效 |
| --- | --- | --- |
| 产品应该怎么做 | 需求编号 → 规约条款 → ADR → 模块契约 | 规则、适用入口、允许的例外、对应测试 |
| 这次团队实际做了什么 | `trina team status <run_id>`、任务板、补丁和日志 | 单项读集、补丁摘要、依赖修订、验收回执和原分支状态 |
| 这次工程变更验证到哪一步 | `runs/project-verification/<ID>/STATE.json`、测试命令与结果 | 绑定输入、检查退出码、输出、证据文件及哈希、未完成工作 |

团队运行编号用于恢复产品任务，工程工作单编号用于交接仓库检查。两者不能互换。工作单的两项静态检查也不能替代团队的 `--check`。

## 2. 建立可比较的基线

从源码根目录开始。先读 [AGENTS.md](../AGENTS.md) 和[模块契约](../docs/ARCHITECTURE.md)。涉及执行、审批、审计或权限时继续读[护栏说明](../docs/GUARDRAILS.md)。环境需要 Python 3.10+、Git 和项目依赖，安装步骤见[环境和初始化](harness-manifest.md#5-环境和初始化)。

```bash
python --version
git --version
python -m trina --version
git status --short
git diff --stat
git diff --cached --stat
python -m scripts.verify_contract
python -m scripts.verify_course_pack
```

记录当前版本、分支、已有改动和启动时的失败项。仓库有未提交改动时，可以继续运行只读检查和使用临时仓库的测试。直接在项目启动 `/team` 则需要干净的 Git 根目录。不要为了通过启动检查自动清理或提交别人的改动。

## 3. 按变更选验证路径

| 改动 | 先检查的实现 | 应证明的正例和反例 | 测试与决定 |
| --- | --- | --- | --- |
| pi 底座、批量调用和转向 | `pi_core`、`brain/runtime`、对应入口的回调 | 监听器失败不打断运行。转向时已发出的组收齐结果，跳过的位置不执行。追加消息不得重置预算 | [复验步骤](pi-runtime.md) · [0061](../ADR/0061-pi-runtime-boundaries.md) |
| 事件回放与断点续读 | `events`、`ToolRegistry`、事件消费者 | 确认前允许重投，确认后从下一条继续。恢复时不重复执行工具 | `tests.test_events` · [事件模型](../docs/EVENTS.md) |
| 命令、按键、鼠标与规划 | `console_ui`、`interactive`、`console_panels`、`plan_review` | 显式 `/` 前缀防自然语言劫持，空闲 `!cmd` 经 `run_external` 执行，Ctrl 快捷键统一，`/plan` 在线只读探索不触发写入，点查看项不执行写操作 | `tests.test_console_panels`、`tests.test_interactive`、`tests.test_omp_optimizations` · [0051](../ADR/0051-console-command-routing.md) |
| 正文、工具记录、观察预算与团队看板 | `event_view`、`transcript`、`command_output`、`tools/registry`、`team_console` | 同宽重绘所有卡，展开与复制指向同一次调用。视图去重且按分档预算展开长结果，拒绝读入被替换的记录，过期 Worker 回调不覆盖新状态 | `tests.test_console_output`、`tests.test_omp_optimizations`、`tests.test_team.BoardTests` · [0062](../ADR/0062-console-output-and-dispatch.md) |
| 上下文压缩、缓存与三方言协议 | `conversation`、`llm/cache`、`llm/openai_backend`、`chat_store` | 编程路由空状态静默推进，Anthropic 尾部滑动断点，两阶段剪枝与可选语义摘要失败降级，三方言原生工具与多模态图片块可持久恢复 | `tests.test_cache_runtime`、`tests.test_llm_streaming`、`tests.test_omp_optimizations` · [0022](../ADR/0022-standard-messages-and-streaming.md)、[0024](../ADR/0024-cache-aware-context-lifecycle.md) |
| 工具装配、项目约定、技能与工作区读写 | `tools/profile`、`context`、`skills`、`tools/workspace`、`tools/search`、`ToolRegistry` | 12 项核心常驻与单调冻结，项目 `AGENTS.md`/`CLAUDE.md` 发现不越沙箱，大文件流式读与多 hunk 原子编辑保留行尾，`rg` 遵守 `.gitignore`，技能越界被拒绝 | `tests.test_tool_profile`、`tests.test_skills`、`tests.test_workspace_tools`、`tests.test_workspace_search`、`tests.test_omp_optimizations` · [0052](../ADR/0052-tools-and-standard-skills.md) |
| 计划与调度 | `team_plan`、`team_board` | 关键路径优先、文件预留、依赖解锁。无效图、迟到或取消的认领被拒绝 | `tests.test_team.BoardTests` · [0053](../ADR/0053-coding-task-graph.md)、[0054](../ADR/0054-team-board-and-leases.md) |
| 协议、Worker 自测与只读并发 | `team_agent`、`tools/team` | 调用 ID 对应回执，写 Worker 仅可运行预设 `check`，只读调用线程池并发且按序归并，传输重试不重复写入，旧内容、重复 ID 和部分交付不得通过 | `tests.test_team_protocol`、`tests.test_omp_optimizations` · [0055](../ADR/0055-worker-tool-protocol.md) |
| 代码集成与恢复 | `team_git`、`team`、`team_console` | 独立验收、原分支不变、失败单项重试。过期读集、篡改补丁和不同检查参数被拒绝 | `tests.test_team.TeamIntegrationTests` · [0056](../ADR/0056-worktree-and-acceptance.md)、[0057](../ADR/0057-recovery-and-delivery.md) |
| 编程沙箱、PTY 与持久内核 | `sandbox`、`scope`、`interactive`、`tools/external`、`tools/bash`、`kernels`、`team_git` | 自检失败暂停执行，副本编辑保留，`bash`/命令与团队验收经隔离执行并丢弃临时写入，`eval` 沙箱下 fail-closed 拒绝且剥离宿主凭据 | [实机步骤](#编程沙箱复验) · [0060](../ADR/0060-coding-sandbox.md) |
| 规约与工作单 | `scripts/verify_contract`、`scripts/project_verification` | 规则可定位、预检只读、预算受限。输入变化与证据冲突必须可见 | `tests.test_contract`、`tests.test_project_verification` · [0058](../ADR/0058-project-verification.md) |
| 文档、图片和证据 | Markdown 链接、截图来源及暂存范围 | 从公开材料能复验结论。公开成品没有本地路径、令牌和隐含元数据 | [采集清单](evidence.md) · [0059](../ADR/0059-evidence-and-redaction.md) |

## 4. 修改一个行为时怎样走完一轮

1. **定义观察点。** 写出触发输入、当前表现、期望表现和禁止发生的副作用。例如某个检查失败后，后继任务的尝试次数必须仍为 0。
2. **定位决定状态的代码。** 问题出现在页面上时，先比较页面、任务板和回执。任务板正确而页面错误，改显示层。若任务板已错误推进，回到提交与验收事务，不能只改状态文字。
3. **保留最小反例。** 构造不会带出个人数据的临时仓库、回放或输入文件。先运行对应测试，记录失败位置。模型文本固定时仍要执行真实的参数校验、文件操作和检查。
4. **修改并同步规约。** 一次只改变一个判定条件。涉及持久化时明确旧数据的读取方式，涉及命令时核对鼠标、按键和重定向输出。改变可观察结果时同步需求、规则、索引、测试及 ADR。
5. **从反例返回正例。** 复跑失败用例，再跑本模块和邻接模块。出现额外失败，使用原输入复现，记录它和当前修改是否有可证明的关联。
6. **整理交接。** 保留允许公开的相对路径、命令、退出码、失败条件和复验方法。原始状态留在本机。测试跳过、未运行和失败分开记录。

## 5. 分层执行

第一层只验证结构。第二层运行编程协作相关行为。第三层检查整个仓库。使用仓库实际的 Python 解释器，三层分别记录结果。

```bash
python -m scripts.verify_contract --json
python -m scripts.verify_course_pack
python -m unittest -v tests.test_contract tests.test_project_verification
python -m unittest -v tests.test_pi_core tests.test_agent_runtime
python -m unittest -v tests.test_console_panels tests.test_tool_profile tests.test_skills tests.test_omp_optimizations
python -m unittest -v tests.test_team tests.test_team_protocol
python -m unittest discover -s tests
git diff --check
git diff --cached --check
git status --short
```

`python -m scripts.verify_contract --execute --json` 在结构通过后依次执行课程检查、全量测试和未暂存差异检查。已有同一输入和同一命令的完整结果时可直接复用，单独核对暂存差异与新增文件。全量用例可能启动本地服务和外部进程。只需离线重现团队问题时，优先用指定的编程测试及[临时仓库实验](coding-verification.md)。

| 结果 | 如何解释 | 下一步 |
| --- | --- | --- |
| 静态通过 | 交付路径、标识和测试方法可找到 | 运行实际测试，逐项验证状态变化 |
| 测试通过且有跳过 | 已执行用例通过 | 写清跳过平台、原因和剩余风险 |
| 非零退出 | 本次检查没有通过 | 保留首个失败、原输入和最小复现，修复后复跑 |
| 中断、超时、未启动 | 暂无完整结果 | 查进程与事件，区分执行错误、未落盘和预算耗尽 |
| 工件或输入漂移 | 旧结论不能覆盖当前内容 | 重新绑定输入并复验 |

### 编程沙箱复验

先运行 `python -m unittest discover -s tests -p test_sandbox.py -v`。未指定后端时，实机用例会显示跳过。Windows 账户无权创建目录链接时，链接用例也会跳过，可在 Linux 文件系统上补跑。

在 Windows PowerShell 中用下列命令核对 Windows 到默认 WSL 发行版的执行链。Linux 可直接用 `TRINA_TEST_SANDBOX=bwrap python3 -m unittest discover -s tests -p test_sandbox.py -v`。本地 Docker 引擎和 `python:3.12-slim` 镜像都就绪时，将后端换成 `docker` 即可复用同一套断言。

```powershell
$previous = $env:TRINA_TEST_SANDBOX
try {
    $env:TRINA_TEST_SANDBOX = 'bwrap'
    python -m unittest discover -s tests -p test_sandbox.py -v
} finally {
    $env:TRINA_TEST_SANDBOX = $previous
}
```

实机用例在临时 Git 项目中调用控制台，先修改已跟踪文件并保留一个未跟踪文件。隔离进程应读到前者的当前内容，看不到后者、原 Git 元数据和宿主测试环境变量。网络接口只有回环。命令写入随后消失，文件工具写入仍留在副本。接着用[团队固定回复](fixtures/team/plan.json)运行四项任务，首次验收退回 `core`，重试后应全部通过并生成补丁。模型回复来自文件，Git 操作和 Linux 验收命令实际执行。详见 [ADR-0060](../ADR/0060-coding-sandbox.md)。

## 6. 恢复和交接

- **任务卡住。** 读 `/team status` 或 `trina team status <run_id>`。先找最早失败的前置任务，检查 `feedback` 与 `last_failure`。仍有有效租约时等待持有者完成或到期。恢复必须沿用原检查参数。
- **工作单卡住。** 看 `events` 最后一条事件和明细文件，确认是否已有写入者。不要手工改写 `STATE.json` 或把 `started` 当成失败证据。按[工作单状态表](project-verification.md)处理。
- **回滚产品修改。** 尚未应用的团队补丁可继续留作证据，原分支无需还原。已提交的变更先确认提交边界和本地未保存工作，按实际变更生成可审阅的逆向差异，复跑受影响的正反例。不要按历史文档中的固定提交重置仓库。
- **准备发布。** 核对 [AGENTS.md 的发布规则](../AGENTS.md#远端发布)、版本、两端最高正式标签和变更范围，复查公开证据与新增文件。发布后按提交和标签分别验证两端结果。

交接记录至少包含变更目的、适用 TR 和 ADR、输入基线、实测命令与退出码、证据相对位置、失败或未覆盖范围、恢复命令和复验条件。原始工作单与日志可能含本地路径，只向公开文档摘录已经核对的必要结果。

更多入口见[双层 Harness 清单](harness-manifest.md)、[运行事件](../docs/EVENTS.md)、[历史课程矩阵](../docs/course/acceptance-matrix.md)和[连续性包](../docs/course/continuity.md)。
