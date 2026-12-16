# Trina · 本地 Coding Agent

当前版本 `v0.6.44`

> **本版更新**　在控制台输入 `/team` 即可开启多 Agent 编程，再输入目标。通过 `/team status` 查看进度，`/team off` 返回普通对话。详见[协作与验收](docs/CODE_TEAM.md)。

```text
    ▄     ▀     ▄
         ▄█▄
    ▄█▄  ███  ▄█▄     ▀▀█▀▀       ▀
  █▄ ███▄███▄███ ▄█     █   █▄▀▀ ▀█  █▀▀▄  ▀▀▀▄
   ▀█████████████▀      █   █     █  █  █ ▄▀▀▀█
      ▀▀▀▀▀▀▀▀▀         █   █    ▄█▄ █  █ ▀▄▄▄█
   ▀▀▀▀▄▄▄▄▄▄▄▀▀▀▀
        ▄▄▄▄▄         v0.6.44
```

Trina 是面向本地开发与自动化任务的 Coding Agent 运行时。它把模型推理、工具调用、多 Worker 调度、会话状态、事件流、持久化存储和结果交付连接成一条可恢复闭环，支持单任务、交互对话和并行子 Worker。底层沿用 [pi](https://github.com/badlogic/pi-mono) 的运行能力，并在 Trina 内部统一工具、状态与审计契约。

输入 `trina` 打开交互控制台，输入 `trina update` 安装更新。 [模型操作说明](docs/MODELS.md) · [界面说明](docs/CLI_UI.md) · [更新日志](docs/CHANGELOG/CHANGELOG.md)

## 文档导航

| 文档 | 内容 |
|---|---|
| [使用说明](docs/CLI_UI.md) | 控制台、命令、模型、任务与子 Worker 操作 |
| [运行时工具](docs/RUNTIME_TOOLS.md) | `read` / `write` / `edit` / `bash`、ssh/SSHFS 与持久化 IPython/Bun 内核 |
| [事件流与重放](docs/EVENTS.md) | EventBus 持久化、消费确认、损坏行恢复 |
| [架构](docs/ARCHITECTURE.md) | Agent Runtime、执行链、状态与模块契约 |
| [Swarm](docs/SWARM.md) | 多任务调度、并行 Worker、租约与恢复 |
| [本地 HTML 预览](docs/BROWSER_TOOLS.md) | 预览可见文本和视口截图 |
| [旧工具迁移](docs/BINARY_TOOLS.md) | 原生二进制工具下线说明 |
| [工具与能力](docs/TOOL_STACK/TOOL_STACK.md) | 工具安装、成果、流量、资产与扩展模块 |
| [Capability Fabric](docs/CAPABILITY_FABRIC.md) | 按任务装配 Tool、CLI 与 MCP 能力 |
| [临时任务模块](docs/TASK_MODULES.md) | Capability + `AGENT.md` 的可插拔平台适配 |
| [项目级 Harness](harness/README.md) | 工程规则、测试入口、验收、恢复与回滚 |
| [行为规约](规约/README.md) | 状态转换、执行规则与验证入口 |
| [更新日志](docs/CHANGELOG/CHANGELOG.md) | 版本变化和兼容说明 |

## 核心能力

- **编码工具链**：`read`、`write`、`edit`、`bash` 四个基础公开工具；POSIX 下 `bash` 优先分配 PTY，Windows 使用已安装的 bash。
- **远程与运行时**：`ssh` 支持远程命令、SFTP 与 sshfs 挂载；`eval` 提供持久化 IPython 与 Bun 内核，内核可回调 Agent 工具。
- **本地前端预览**通过按需加载的 `browser` 渲染项目内自包含 HTML。支持文本快照、视口截图和一次返回两者的 `preview`。
- **多 Worker 协作**：Swarm、Commander、共享待办与事件驱动调度；`/subworker` 支持并行任务与独立模型绑定。
- **会话与持久化**：事件可重放、会话可恢复；SQLite WAL 双图存储、`blobs/` 内容寻址大载荷存储与 `:memory:` 内存后端。
- **执行边界与审计**：参数校验、ScopeGuard、可选人工审批、超时/取消、速率控制、SHA-256 审计链与 Markdown/HTML 报告。

## 运行架构

Trina 将一次任务拆分为 **入口与控制 → 统一运行时与断连恢复 → 确定性执行控制 → 能力与技能适配 → SQLite WAL 持久化与交付** 五层。`AgentRuntime` / `ChatAgent` 负责流式推理、断连自动重连与批量动作；`SwarmRuntime` 负责事件驱动调度和 Worker 池。

### 主控大脑、Swarm 分发与执行护栏

<p align="center">
  <img src="docs/assets/arch-commander-mission.png" alt="Trina 主控大脑、Swarm 分发与执行护栏架构图" width="100%" />
</p>

一次任务从 `trina goal` / `/plan` 开始：Commander 拆解目标、评估当前任务阶段并生成策略，Task Intent Generator 依据已验证事实产出有界任务意图，全局 System Prompt 统一状态与审计契约。意图经事件总线进入 `SwarmRuntime` 调度，由租约与能力快照分发到不同 Worker。

调度器可将代码阅读、前端预览与结果复核分配给不同 Worker。各 Worker 独立运行，工具调用统一经过 `ScopeGuard` 和 `ToolRegistry`。

Worker 产出的文件、配置与结果会回流给 Commander，成为下一轮意图的依据；没有新发现时租约提前释放，分支收敛结束。

### 总体运行与护栏门禁

<p align="center">
  <img src="docs/assets/arch-overview.svg" alt="Trina 总体运行与护栏门禁架构图" width="100%" />
</p>

### 流式推理、断连恢复与并发执行

<p align="center">
  <img src="docs/assets/arch-reconnect.svg" alt="Trina 流式推理、断连恢复与并发执行架构图" width="100%" />
</p>

### Swarm 多 Worker 编排

<p align="center">
  <img src="docs/assets/arch-swarm.svg" alt="Trina Swarm 多 Worker 编排架构图" width="100%" />
</p>

### SQLite WAL 持久化与复核闭环

<p align="center">
  <img src="docs/assets/arch-persistence.svg" alt="Trina SQLite WAL 持久化与复核闭环架构图" width="100%" />
</p>

| 闭环阶段 | 核心载体 | 关键保障 |
|---|---|---|
| 流式推理与恢复 | `AgentRuntime` / `ChatAgent` / `ModelStreamTransport` | 系统消息稳定、流中断自动重连、坏连接重置与取消 |
| 观察与采集 | `HttpClient` / `TaskHttpProxy` / `Browser` | 出网与执行统一经过 ScopeGuard，记录流量与工具证据 |
| 观察与计划 | `RunState` + `HypothesisLedger` + `Skills` | 区分已观察事实、推断与待验证问题 |
| 持久化存储 | `EngagementStore`（`engagement.sqlite3` WAL） | 资产图 + 探索图 + 发现版本哈希增量落盘，支持 `/engagement resume` 续跑 |
| 复核与交付 | `AuditLog` + `Review` + `Report` | SHA-256 审计链、证据复核、Markdown / 自包含 HTML 报告 |

SQLite 连接在创建后第一条语句固定为 `PRAGMA busy_timeout=5000`，随后才分步启用 WAL 与逐条 Schema；`SQLITE_BUSY` 族（含 `_RECOVERY`、`_SNAPSHOT`、`_TIMEOUT`）做有界指数退避重试，耗尽时报错带 DB 路径。`engagement.sqlite3` / `events.sqlite3` / `traffic.sqlite3` 只保存结构化字段、短摘要、内容哈希与相对路径，大正文、截图和原始输出以 `blobs/<sha256>` 内容寻址落盘，读取时校验还原。事件重放遇到截断或损坏行会跳过并写入 `EventBus.recovery_warnings`，不会让整场恢复失败。存储层支持 `:memory:` 内存后端供压测与单测使用。

架构契约、模块边界与恢复规则见 [架构与模块契约](docs/ARCHITECTURE.md)。Swarm 的事件、租约、双图与 Worker 隔离见 [Swarm 使用说明](docs/SWARM.md)。

## 快速开始

```bash
python3 -m pip install -e .
trina doctor                      # 环境自检
trina                              # 交互控制台
trina tools --verbose              # 工具清单与参数表
trina goal set "修复并验证登录流程"  # 保存当前项目目标
trina run --goal "修复并验证登录流程"
```

交互控制台支持 `/model` 管理模型与供应商，`/plan` 澄清任务与验收条件，`/repo` 管理仓库，`/resume` 恢复历史会话，`/tools` 查看工具可见性与参数，`/role` 切换对话角色，`/team` 开启多 Agent 编程。详见[使用说明](docs/CLI_UI.md)。

## 多 Worker 编程协作

在控制台中可以直接执行一项团队任务，也可以开启连续团队模式。默认只读。要修改代码，显式提供可信的验收命令。

```text
/team
/team check python -m unittest discover -s tests
修复日期解析并补充回归测试
/team status
/team off
```

在干净的 Git 仓库根目录运行 `trina team`。Commander 可以根据目标拆分任务，也可以读取手写的 JSON 计划。写任务在独立工作树中生成补丁，验收者把补丁应用到最新集成提交，运行你指定的检查。所有任务通过后，Trina 输出集成提交和总补丁，保留当前分支与工作区。

```bash
trina team run --goal "梳理项目配置的加载顺序并标注源码依据"
trina team run --goal "修复日期解析并补充回归测试" --review --check python -m unittest discover -s tests
trina team status <run_id>
```

`--check` 放在最后。检查会在本机执行候选代码，适用于受信任的项目。并行上限、验收回执、恢复和补丁使用见[编程协作指南](docs/CODE_TEAM.md)。

## 运行时工具

`read` / `write` / `edit` / `bash` 是四个基础公开工具；`bash` 在 POSIX 下优先使用 PTY，Windows 走已安装的 bash。`ssh` 覆盖远程命令、SFTP 与 sshfs 挂载；`eval` 提供持久化 IPython（缺失时退回标准 exec）与 Bun 内核，内核中的 `call_tool`/`callTool` 可回调同一 Agent 的工具。本地预览每次调用后关闭 Chromium。完整注册表可通过 `python3 -m trina tools --all` 查看。

```json
{"command": "python3 -m unittest tests.test_storage_resilience", "cwd": "project"}
```

用法、依赖与已知限制见[运行时工具](docs/RUNTIME_TOOLS.md)、[本地 HTML 预览](docs/BROWSER_TOOLS.md)与[旧工具迁移](docs/BINARY_TOOLS.md)。

## 人的位置：审批、介入、复核

| 能力 | 命令 | 说明 |
|---|---|---|
| **对话式控制台** | `trina`（或 `trina console`） | 直接对话，需要时调用工具；默认 `full` 信任且人工审批关闭，显式 `--approve` 才进入确认 |
| 工具控制中心 | `/tools` | 搜索注册表，查看可见性、参数、来源与调用统计 |
| 历史对话 | `/resume` · `/resume list` · `/resume last` · `/resume <编号或ID>` | 搜索并切换当前项目的已保存会话 |
| 仓库与工作树 | `/repo` · `/branch` · `/worktree` | 查看状态/Diff，管理分支、远端同步和独立 worktree |
| 运行中介入 | `/hint <文本>` · `/queue` · `pause/unpause` · `stop` · `status` | 立即补充、排队、暂停、继续或取消当前任务 |
| 评价 Agent | `trina review [--state runs/<id>/state.json]` | 只读复核声明、结论一致性、覆盖缺口、边界事件与审计链 |

> 对话模式与任务模式共用 `ToolRegistry`、执行超时和审计链。默认 `scope.trust_mode=full`、`approve=off`；显式切换 `restricted` 或 `--approve` 才启用对应限制。

## 执行边界

- 默认 `policy.mode=free` 且 `scope.trust_mode=full`，已注册工具直接执行；需要范围边界时使用 `--set scope.trust_mode=restricted`。
- 控制器（`trina/policy.py`）在执行层批准或拒绝动作：注册 → 撤权；模型没有写权限。模式：`free`（默认）/ `guided` / `strict`。
- `scope.trust_mode=restricted` 恢复网段白名单、动作等级、破坏性列表、禁止模式和规模限制；两种模式都保留参数类型校验、工具注册、超时、取消、速率控制与审计哈希链。
- 停止合同：`policy.stop_on_no_new_evidence` 控制连续无新增证据时的提前停止，0 关闭；运行边界由 `run.max_seconds` / `max_steps` / 工具超时负责。

## 开发与验证

```bash
python3 -m trina doctor
python3 -m unittest discover -s tests
python3 -m scripts.verify_contract
python3 -m trina run --goal "修复并验证登录流程" --max-steps 8
trina run --replay <录制脚本>          # 离线回放
trina run --record <输出脚本>          # 录制模型交互
```

项目级测试入口、验收、恢复与回滚说明见 [项目级 Harness](harness/README.md)。完整回归数量和结果以本轮原始输出为准。

## 目录

```text
trina/            核心包（brain / tools / adapters / report / eval / lab / browser）
configs/          主配置
docs/             方案与文档（ARCHITECTURE / GUARDRAILS / EVENTS / RUNBOOK / TOOL_STACK）
logs/             审计哈希链（每 run 一个 JSONL）
runs/             运行工作区（state.json、事件库与流量库）
reports/          报告（Markdown / HTML / 评测报告）
tests/            单元测试（护栏/审计/注册表/大脑/状态/报告/评测）
```

## 环境依赖

- Python ≥ 3.10，已装：`pyyaml requests paramiko rich`（可选 `bs4 aiohttp`）。
- 外部工具按需使用；缺失时对应能力会明确返回不可用说明，不会假装执行成功。
- Docker / WSL 集成按实际环境启用；配置与外部环境适配通过 `configs/trina.yaml` 或任务模块显式声明。

## 模型与供应商

直连模型在 `/model` 中以供应商配置保存请求地址、API Key、模型、思考强度和上下文窗口。配置保存在仓库外 `~/.trina/providers.json`，详见 [供应商配置与预设](docs/MODELS.md)。`/model context` 可查看或覆盖上下文窗口。
