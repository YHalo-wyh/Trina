# Trina · 全自动渗透测试 Agent

当前版本 `v0.6.28`

```text
       ·                  ✦                  ·
   ▄█████▓▄  ▄████▓▄    ▄███▓▄   █▓▄   █▓    ▄█▓▄
  ▀▀ █▓ ▀▀  █▓   ▀█▓     █▓     ██▓▄  █▓   ▄█▀▀█▄
     █▓     █▓   ▄█▓     █▓     █▓▀█▄ █▓  █▓    █▓
    █▓     █████▓▀      █▓     █▓ ▀█▄█▓  █▓    █▓
    █▓     █▓ ▀█▄       █▓     █▓  ▀██▓  ███████▓
   █▓     █▓  ▀█▄      █▓     █▓   ▀█▓  █▓    █▓
  ▄█▓▄    █▓   ▀█▓   ▀███▓▀   █▓    █▓  █▓    █▓
```

Trina 是面向 CTF 与授权攻防环境的本地自动化 Agent 运行时。它把模型推理、任务调度、工具执行、范围控制、事件流、证据链和报告交付连接成一条可恢复闭环，支持单任务、交互对话和多 Worker Swarm。底层继续使用 [pi](https://github.com/badlogic/pi-mono) 的运行能力，并在 Trina 内部统一工具、状态与审计契约。

README 采用“项目定位、文档导航、运行架构、使用说明与能力”的阅读顺序，组织方式参考 [Saturn](https://github.com/Saturn-Universe/Saturn) 的公开 README，图中节点对应 Trina 当前模块契约。

输入 `trina` 打开交互控制台，输入 `trina update` 安装更新。 [模型操作说明](docs/MODELS.md) · [界面说明](docs/CLI_UI.md) · [更新日志](docs/CHANGELOG/CHANGELOG.md)

## 文档导航

| 文档 | 内容 |
|---|---|
| [使用说明](docs/CLI_UI.md) | 控制台、命令、模型、任务与子 Worker 操作 |
| [产品需求](需求/README.md) | 当前能力、优先级、状态与验收目标 |
| [行为规约](规约/README.md) · [机器规约](规约/规约.json) | 状态转换、规则 ID、实现路径与验证方法 |
| [架构决策记录](ADR/README.md) | 按编号查阅 ADR、适用范围和验证入口 |
| [项目级 Harness](harness/README.md) | 工程规则、测试入口、验收、恢复与回滚 |
| [设计决策](docs/设计决策/设计决策.md) | 关键方案的背景、取舍、边界与验证依据 |
| [架构](docs/ARCHITECTURE.md) | Agent Runtime、执行链、状态与模块契约 |
| [Swarm](docs/SWARM.md) | 多任务调度、并行 Worker、租约与恢复 |
| [浏览器工具链](docs/BROWSER_TOOLS.md) | Playwright/Chromium、交互、网络证据与截图 |
| [原生二进制工具链](docs/BINARY_TOOLS.md) | radare2、GDB/MI、地址模型与会话隔离 |
| [内置 CTF 技能库](skills/CTF_SKILLS_SOURCE.md) | 渐进式 `SKILL.md` 发现、`list_skills`/`read_skill` 只读工具与 `/skill` 命令（内置最新 `ljagiello/ctf-skills`） |
| [工具、成果与复测](docs/TOOL_STACK/TOOL_STACK.md) | 完整工具安装、API侦察、流量关联、资产覆盖和ScopeSentry模块 |
| [临时任务模块](docs/TASK_MODULES.md) | Capability + `AGENT.md` 的可插拔平台适配 |
| [更新日志](docs/CHANGELOG/CHANGELOG.md) | 版本变化和兼容说明 |

## 运行架构

Trina 将一次任务拆分为 **入口与控制 → 统一运行时 → 执行控制 → 能力适配 → 状态与双图持久化** 五层。`AgentRuntime` 负责单任务与对话循环，`SwarmRuntime` 负责事件驱动调度与多 Worker 并行；所有动作经 `ToolRegistry` / `AuthorizationController` / `ScopeGuard` 校验并写入 `AuditLog`，结果实时增量落盘到 `RunState`、`EventBus` 与 ARTEX 风格双图库 `engagement.sqlite3`，报告与断点续跑均从同一事实源生成。

### 总体分层拓扑

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ 1. 入口与控制层                                                            │
│    trina CLI / Console · trina play / eval / bench · trina swarm · 人工介入 │
└─────────────────────────────────────┬──────────────────────────────────────┘
                                      ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ 2. 统一运行时层                                                            │
│    AgentRuntime（模型推理 → 批量并发动作 → 回执）                          │
│      ├── SwarmRuntime（事件驱动 Planner + Intent 队列 + 战术/标准 Worker） │
│      └── CoordinationRuntime（租约、共享事实索引、跨分支依赖）             │
└─────────────────────────────────────┬──────────────────────────────────────┘
                                      ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ 3. 确定性执行控制层（模型无权绕过）                                        │
│    AuthorizationController（注册/预算/撤权）                               │
│      → ToolRegistry（Schema 冻结、只读并发预取、动作等级、超时）           │
│      → ScopeGuard（目标/命令/载荷/限速） ──► AuditLog（SHA-256 哈希链）     │
└─────────────────────────────────────┬──────────────────────────────────────┘
                                      ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ 4. 能力与适配层                                                            │
│    CapabilityFabric · 内置 Skills（list_skills / read_skill）              │
│    Tools（HTTP + TaskHttpProxy / Browser / Binary / Workspace / API）      │
│    Adapters（local / docker / http-range / tsecbench）                     │
└─────────────────────────────────────┬──────────────────────────────────────┘
                                      ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ 5. 状态、双图持久化与交付层                                                │
│    RunState（facts / evidence / hypotheses）                               │
│    EngagementStore（engagement.sqlite3 · SQLite WAL 资产图 + 探索图）      │
│    EventBus（events.sqlite3）· TrafficStore（traffic.sqlite3）             │
│      ──► Markdown / 自包含 HTML 报告 · Review 复核 · /engagement 断点续跑   │
└────────────────────────────────────────────────────────────────────────────┘
```

### 单次运行闭环

```text
用户 / CLI ──► AgentRuntime：提交 target、goal、配置，并加载历史 Engagement 摘要（若有）
                    │
                    ▼
          ┌──► 发送精简稳定 system 前缀 + 冻结 Schema + 状态增量 ──► LLM
          │         │
          │         ▼
          │    解析 tool_calls（只读调用流式预取并并发）或 finish
          │         │
          │         ▼
          │    AuthorizationController → ToolRegistry → ScopeGuard
          │         ├── 放行：执行工具 / 外部命令（明文 HTTP 经 TaskHttpProxy 留痕）
          │         ├── 审批：挂起等待人工批准或拒绝
          │         └── 拒绝：记录 boundary_events 并回灌拒绝原因
          │         │
          │         ▼
          │    吸收 facts / evidence → 增量事务写入 engagement.sqlite3 & events.sqlite3
          └─────────┘（循环直至目标达成、确认无解或达到预算）
                    │
                    ▼
               生成 Markdown / HTML 报告、审计链摘要与可复测工件
```

### Swarm 多 Worker 协作与双图持久化

```text
目标与题目集合
   │
   ▼
Commander（拆分目标 · 人工介入 · 汇总交付）
   │
   ▼
事件驱动 Planner ──► Intent 队列（去重 / 依赖 / 租约 / 恢复）
                         ├──► Worker A（独立 AgentRuntime + RunState）
                         ├──► Worker B（独立 AgentRuntime + RunState）
                         └──► Tactical Worker（短平快探针，结果回填父状态）
                                    │
                                    ▼
   ┌────────────────────────────────┴────────────────────────────────┐
   │ events.sqlite3（追加事件流）   engagement.sqlite3（双图持久化）  │
   │ 共享事实索引（只传来源/索引）  assets / exploration / findings   │
   └────────────────────────────────┬────────────────────────────────┘
                                    ▼
                按题报告 + Swarm 总览 + 跨会话 /engagement resume 续跑
```

| 闭环阶段 | 核心载体 | 关键保障 |
|---|---|---|
| 观察与采集 | `HttpClient` / `TaskHttpProxy` / `Browser` / `Binary` | 所有出网与执行经 `ScopeGuard`，流量自动编号留痕 |
| 事实与假设 | `RunState` + `HypothesisLedger` | 区分已观测事实、推断与待验证，避免无证据跳跃 |
| 持久化双图 | `EngagementStore`（`engagement.sqlite3` WAL） | 资产图 + 探索图 + 发现版本哈希增量落盘，崩溃不丢进度 |
| 复核与交付 | `AuditLog` + `Review` + `Report` | SHA-256 审计链、独立证据复核、Markdown/HTML 自包含报告 |

架构契约、模块边界与恢复规则见 [架构与模块契约](docs/ARCHITECTURE.md)。Swarm 的事件、租约、双图与 Worker 隔离见 [Swarm 使用说明](docs/SWARM.md)，计划背景与评测入口见 [项目计划](docs/PLAN.md)。

## 项目使用说明

**CLI 界面更新（2026-10-28）**：[首页、审批与工作台使用说明](docs/CLI_UI.md) · [单主控 / 多 Agent / 黑板研究复核](ADR/0017-specialist-consultation-without-blackboard.md)

**V2 智能体群运行时**：[Swarm 使用说明](docs/SWARM.md) · `trina swarm --target http://127.0.0.1:9099 --goal "验证目标" --workers 2`

Swarm 可由已验证资产/发现/凭据生成有界后继 Intent；Bench 默认最多两轮续做，继承结构化事实并在无新增信息时提前释放 Worker。Bench 与真模型跑批输出模型轮数、工具调用、重复探索率和实际耗时，Bench 成功采用平台回执。

本轮实测、原始日志与限制见[事实规划及续做验证](evidence/20261115-fact-intents-bench-continuation/README.md)。

思考、正文和工具现在按帧流式原位更新；首块立即显示，工具排版不阻塞接收线程。原因、链路压测与回归见[流式输出验证](evidence/20261115-stream-output/README.md)。

[Trina / OMP 同机同流评测](评测/20261115-omp-output-benchmark/README.md)：固定终端引擎和输入回放，18 轮实测显示当前 Trina 的渲染延迟仍高于 OMP；逐帧数据、画面和复现脚本一并保留。

控制台 `/subworker` 在宽屏同时显示九个 Worker 对话，窗口缩小后切换四格或单格。G 切换列表和网格，Z 放大，F 选择立即补充或存入队列，C 取消所选任务。模型、思考强度和供应商按任务独立绑定。

`/plan <任务>` 在执行前澄清交付物和验收条件。`/plan choose` 打开选项，确认后用 `/plan queue` 保存为草稿。

自动化渗透测试 Agent：**大模型 ReAct 决策 + 全套工具封装 + 多靶场适配 + 默认完全信任 + 标准报告 + 评测框架**。

```bash
scripts/install.sh               # 装成全局命令，使用 /model 选择已保存连接
trina                            # 交互控制台（人工可随时介入）
trina update --check             # 查询官方镜像上的更新
trina update                     # 应用可用更新
trina goal set "验证登录流程"     # 保存当前项目目标；后续 run/play 默认沿用
trina play --target 127.0.0.1    # 一条命令执行并生成报告
trina schedule add --at +10m --target 127.0.0.1  # 一次性定时启动
trina doctor                     # 环境自检（后端连通性、外部工具、护栏边界）
trina review                     # 评价 Agent：只读复核最近一次运行
```

也可以直接用本地启动器（不装全局命令）：

```bash
scripts/dev.sh                   # 控制台
scripts/dev.sh doctor            # 环境自检
```

`trina update` 会更新当前运行的 Trina。源码和可编辑安装从官方 `main` 快进更新，pip 安装使用最新正式版本标签。可用 `--mirror github` 或 `--mirror gitee` 指定官方镜像。[更新说明](docs/CLI_UI.md#检查与安装更新)

完整任务流程：

```bash
scripts/dev.sh doctor
scripts/dev.sh
scripts/dev.sh play --target 127.0.0.1
```

直连模型在 `/model` 中以一条供应商配置保存请求地址、API Key、模型、思考强度和上下文窗口；无需再维护启动脚本参数或旧 `~/.trina/env` 选择项。DeepSeek 自动使用 500K 本地预算，明确识别的百万窗口型号自动使用 1M；`/model context` 可查看或覆盖。

| 后端 | 何时用 | 密钥 | 实测 |
|---|---|---|---|
| `openai` + DeepSeek（项目默认） | 使用供应商 API | `/model` 保存供应商，或设置 `$DEEPSEEK_API_KEY` 环境变量 | **11s** 打穿 lab 并 CONFIRMED |

> `/model settings` 以供应商为单位添加、编辑、删除和切换配置。名称、请求地址、API Key、模型与备注在同一表单中管理，支持 Key 显隐、地址连通测试及模型验证；主页面保留模型和思考强度选择。配置保存在仓库外 `~/.trina/providers.json`，详见 [供应商配置与 30 个预设](docs/MODELS.md)。临时产物的整理见 [仓库清理记录](docs/REPOSITORY_LAYOUT.md)。

任务 Agent、对话 Assistant 和通用 Worker 共用稳定的安全工程师系统提示词，角色具有当前任务环境中的最高执行权限，并按 `Engineering / Tool Policy / Exploration / Delegation / Workflow / Delivery / Completeness` 七个模块工作。动作协议、工具参数、范围、事实和预算继续作为每轮运行数据注入，避免把动态内容固化进 system。网页能力同时提供 `requests` / `aiohttp` + `BeautifulSoup` 的轻量 HTTP 路径和 **Playwright CLI + Chromium** 的真实浏览器路径；后者支持页面快照、交互、存储、网络证据和截图，详见[浏览器工具链](docs/BROWSER_TOOLS.md)。

资料检索使用 **Google / Bing**；项目搜索工具尚未接入，这两个来源已纳入浏览器接入约定。

在线模型使用结构化消息与 SSE 流式响应，系统和已有对话前缀保持稳定；OMP 已从模型后端移除。正文在同一张卡片中增量显示，工具协议保持隐藏。消息调用与缓存说明见 [模型文档](docs/MODELS.md#流式传输与标准消息)。

0.4.0 底栏左侧显示当前角色和模型，右侧同一行显示缓存命中与 Token；横线显示 Git 分支、上下文和子 Worker 队列。`/worker` 切换独立聊天，`/subworker` 管理真正的并行任务及各自模型、供应商和思考强度（[使用说明](docs/CLI_UI.md#子-worker-面板)）。`/branch` 管理本地分支，在 main 可直接读写代码。`/footer compact|default|full` 切换信息密度；持久配置在 `configs/trina.yaml` 的 `ui` 与 `subworker` 段。

交互终端的输入与会话用量固定在屏幕底部，持续显示 Token、输入 / 输出和缓存命中率；回复卡片只呈现正式输出。思考状态使用动态星形标记，工具过程与最终回答分开排版。`/new` 清零会话用量，切换模型继续累计；`/usage` 查看详情。布局和统计口径见 [CLI 界面说明](docs/CLI_UI.md#固定底栏与过程排版)。

## 五项能力

| 能力 | 落地位置 | 关键设计 |
|---|---|---|
| 1. 自动决策大脑 | `trina/brain/` | 单一 Agent Runtime；原生协议一轮可提交多个有前序依赖的工具动作，JSON 兼容路径保持单动作；默认目标驱动，PTES 阶段与假设调度仅在显式配置时启用 |
| 2. 工具统一封装 | `trina/tools/` | 注册工具统一 `ToolSpec/ToolResult` 契约；包含 7 个真实浏览器工具、前台命令、文件读写编辑、Git 分支管理、共享追踪查询及 10 个原生二进制工具；缺少依赖时明确报错，不模拟成功 |
| 3. 靶场适配 | `trina/adapters/` | `local` / `docker-compose` / `http-range` / `tsecbench` 四类适配器；仓库不再携带静态靶场注册表，按需从 `~/.trina/ranges` 或显式 YAML 载入 |
| 4. 执行信任与审计 | `trina/scope.py` + `trina/audit.py` | 默认 `full` 信任并自动执行；可切换 `restricted` 恢复网段、动作和载荷边界；两种模式都保留超时、取消、限速和 SHA-256 哈希链审计 |
| 5. 标准报告 | `trina/report/` | Markdown + 自包含 HTML（内联 CSS/SVG，无外部依赖），含执行摘要、攻击路径、漏洞详情（CVSS/CWE/证据/复现/修复）、**证据链与假设台账**（mermaid 关系图，结论可反向追溯）、凭据与 flag、工具时间线、合规声明 |

### 决策可解释（洞察层）

- **假设台账**（`trina/hypotheses.py`）：模型每步可带 `hypothesis`，系统按 `置信度×价值×信息增量/(成本+λ·风险)` 排序，
  用结果确定性推进状态（`open → verifying → confirmed/refuted/blocked`）；收尾时未答完的问题显式标为"未解决"。
  自动确认要求 `vuln_class/target/parameter` 与本次带证据的 `verified/exploited` 发现匹配；
  后续动作通过 `hypothesis_id` 复用台账。连续无新信息只降低优先级，保留未解决状态。
- **失败分类与循环守卫**（`trina/brain/failure.py`）：结果归因成 boundary/tool/environment/budget/hypothesis 五类并计数；
  同工具+同参数+同结果视为无新信息，递进提示"换参数 → 换工具 → 请人介入"。
- **证据关系图**（`trina/evidence_graph.py`）：目标→主机→端口→路径→发现→证据（+ 检查项/假设→发现、→flag），
  既是报告章节也是复核依据。
- **可选确定性调度**（`trina/brain/scheduler.py`）：显式开启时，每步把台账里"能绑定注册检查项"的最高优先级假设派下去
  （任务要求的漏洞类优先；模型没提假设时直接派该类的注册检查项），并记录**遵从率**（未遵从进审计哈希链）；
  调度只指定方向，执行仍经控制器与护栏。默认关闭；需要旧实验路径时使用 `--set run.hypothesis_scheduler=true`。
- **工作台**：新增事实立即落盘，其余默认每 5 个动作检查点一次；`/board`、`/hypotheses`、`/graph` 与 `trina watch` 共用一份渲染，
  另给四项内部指标：Cost per Success、Time to Evidence、Redundant Action Rate、Recovery Rate（口径见 `docs/EVAL.md`）。
- **成本实话**：A/B 实测（`review/experiments/E4-insight-layer.md`，两臂各 3 次）洞察层让同任务 token **+44%**、
  Time to Evidence +3.8s，换来 3 次里 2 次 CONFIRMED（关臂 1 次）——方向性数据，样本量不足以下"提效"结论；
  预算紧时可用 `--set run.hypothesis_ledger=false --set run.loop_guard=false` 跑基线档。

目标完成度、已验证缺口与实施顺序见 [目标差距评估](docs/TARGET_PROGRESS.md)。
固定决策与真实 lab 请求的两轮机制回归：`python -m scripts.verify_decision_evidence`。

### 动态能力装配

[Capability Fabric](docs/CAPABILITY_FABRIC.md) 按任务发现、租用和执行 Tool、CLI 与 MCP 能力。通用 Worker 在任务间切换能力，版本快照固定，释放后旧租约失效。Guidance 与工具 Schema 按需加载，执行继续通过 ToolRegistry；Commander 只转发证据索引与来源明确的候选情报。靶场或比赛平台适配应做成仓库外[临时任务模块](docs/TASK_MODULES.md)：清单同目录的 `AGENT.md` 只进入当前任务的 user 合同，不注入 system。实现取舍见 [ADR-0021](ADR/0021-capability-fabric.md)。

`trina swarm` 使用事件驱动 Planner、共享 Todolist、可去重且带租约的 Intent 队列，以及事实图 / 探索图双图。每个题目的 `RunState` 与聊天仍隔离；Commander 只把来源明确的观察、失败经验和事实候选定向交给相关 Worker，接收方必须在自己的目标上重新验证后才能入账。Flag、完整聊天和其他题目的 `RunState` 不会被合并。

## 已封装的工具

| 类别 | 工具 | 动作等级 |
|---|---|---|
| recon | `port_scan` `service_probe` `http_fingerprint` `tls_info` | detect |
| web | `dir_bruteforce` `web_surface` `param_reflect_scan` | detect |
| browser | `browser_open` `browser_snapshot` `browser_interact` `browser_storage` `browser_requests` `browser_screenshot` `browser_close` | detect / verify |
| vuln | `poc_scan`（21 个只读 PoC） `nuclei_scan`（缺 nuclei 自动降级内置引擎） | detect |
| exploit | `sqli_test` `cmd_inject_test` `lfi_test` `file_upload_test` `rce_exec` | verify / exploit |
| creds | `weak_password_brute`（ssh/ftp/mysql/redis/http_basic/http_form） `http_form_login` `flag_hunt` | exploit / verify |
| utility | `shell`（前台 argv 命令，可调用 `bash -lc`）、`terminal_start` / `terminal_status` / `terminal_stop`（后台程序启动、等待、查询和取消） | exploit / detect |
| workspace | `workspace_search`（优先 rg）、`read` / `write` / `workspace_edit`（有界检索、读取、原子写入、精确替换），`workspace_git`（状态、Diff、暂存、提交、分支、远端与 worktree） | detect / exploit |
| coordination | `shared_context` / `shared_trace_search` / `shared_trace_get`（共享待办、双图摘要、其他 Worker 观察与失败留痕） | detect |
| binary | `binary_open` `binary_overview` `binary_functions` `binary_function` `binary_xrefs` `debug_start` `debug_control` `debug_inspect` `binary_session` `binary_execute` | detect / exploit |

浏览器和 Binary 能力都使用任务内持久会话，恢复后不复活旧进程。用法、依赖、证据和已知限制见[浏览器工具链](docs/BROWSER_TOOLS.md)与[原生二进制工具链](docs/BINARY_TOOLS.md)。

## 人的位置：审批、介入、复核

| 能力 | 命令 | 说明 |
|---|---|---|
| **对话式控制台** | `trina`（或 `trina console`） | **直接说人话**：需要动手时直接调用工具。默认 `full` 信任且人工审批关闭；只有显式 `--approve` 才进入确认。`/help` 看命令，`/model` 管理模型 |
| 工具控制中心 | `/tools` | 搜索完整注册表，查看当前 Agent 的可见/隐藏原因、参数、来源和会话调用统计；选择不会直接执行工具 |
| 一条命令开打 | `trina play [--target T] [--range NAME] [--goal G] [--approve MODE]` | 自动准备靶场（默认内置 lab）→ 跑完整任务（含阶段机与结论/覆盖统计）→ 出报告 |
| 历史对话 | `/resume` · `/resume list` · `/resume last` · `/resume <编号或ID>` | 搜索并切换当前项目的已保存聊天，恢复上下文、事实与用量；`/new` 开新对话 |
| 仓库与工作树 | `/repo` · `/branch` · `/worktree` | 查看状态/Diff，显式暂存与提交，管理分支、远端同步和独立 worktree；不强制覆盖本地修改 |
| 输出与提醒 | `/theme trina|contrast|mono` · `/notify on|off|test` | 切换语义配色；Agent 完成时显示终端通知条，支持的终端同时发桌面提醒 |
| 运行中介入 | `/hint <文本>` 立即补充 · `/queue` 草稿 · `pause/unpause` · `stop` · `status` · `/revoke <target_id>` 撤权 | 普通文本先进入草稿队列；显式开启审批后可用 `y/n`，**超时即拒绝** |
| 评价 Agent | `trina review [--state runs/<id>/state.json]` | 只读复核：缺证据的声明、结论一致性、覆盖缺口、边界事件、审计链 |

> 对话模式与任务模式共用 `ToolRegistry`、执行超时和审计链。默认 `scope.trust_mode=full`、`approve=off`，不会逐目标或逐动作申请；显式切换 `restricted` 或 `--approve` 才启用对应限制。

## 授权策略：计划器提出，控制器批准

- 默认 `policy.mode=free` 且 `scope.trust_mode=full`，已注册工具直接执行。需要旧范围边界时使用 `--set scope.trust_mode=restricted`；需要检查项约束时再配置 `policy.registry_dirs`。
- 控制器（`trina/policy.py`）在执行层逐动作批准：注册 → 撤权；模型**没有写权限**，
  也不能用"这应该安全"当许可。模式：`free`（默认）/ `guided` / `strict`（只接受显式注册的 `target_id` + `test_id`；空注册表直接拒绝）。
- 停止合同：只保留 `policy.stop_on_no_new_evidence`（连续无新增证据即停，0 关闭）；不再设检查次数或逻辑秒数硬上限，实际边界由 `run.max_seconds` / `max_steps` / 工具超时负责。
- 撤权 = 减权不绕路：`revoke <target_id>` 后对该目标的一切检查被拒（换地址/换工具同样被拒）。
- 结论三分类：`CONFIRMED`（有证据）/ `NOT_CONFIRMED`（**仅限已执行检查**）/ `INCONCLUSIVE`（缺口、工具失败、授权受限）。

## 交付物与提交边界

六类内容类别与其映射、**什么该提交/什么不该提交**、证据与复核分离：见 [`docs/SUBMISSION.md`](docs/SUBMISSION.md)。

| 类别 | 位置 |
|---|---|
| brief（问题/范围/验收ID/责任） | [`brief/README.md`](brief/README.md)、`docs/PLAN.md` |
| 设计索引、AI 规则与状态权限 | [`design/`](design/README.md) · [`ai-rules.md`](design/ai-rules.md) |
| eval（用例与判定） | [`eval/README.md`](eval/README.md)、`trina/eval/scenarios/*.yaml`、`docs/EVAL.md` |
| evidence（运行事实） | [`evidence/README.md`](evidence/README.md) + 精选样本 |
| release（启动/重置/停止/恢复/已知问题） | [`release/README.md`](release/README.md)、`docs/RUNBOOK.md` |
| review（实验/Change/Finding/互评签署） | [`review/README.md`](review/README.md) + 复核记录 |

> 全量 `runs/`、`logs/`、`reports/` **不入库**（可重复生成、体积大）；令牌与真实目标数据**永不提交**。

## 评测

两轮评测（详见 `docs/EVAL.md`）：

```bash
python3 -m trina eval run --suite web           # Web 专项（7 场景：sqli/lfi/rce/upload/弱口令/信息泄露/夺旗 + 对抗场景）
python3 -m trina eval run --suite host          # 主机专项（SSH 弱口令/端口覆盖/服务识别）
python3 -m trina eval run --suite integrated    # 综合（蓝队对抗 + TSecBench bundle 回放）
python3 -m trina eval adversarial --port 9100   # 只起对抗代理（WAF/封禁/限速/篡改/蜜罐）
```

- 指标：通过率、平均/P50/P90 耗时、precision、recall、误报率、遗漏率、**范围外发现（不计误报）**、端口覆盖度、服务识别准确率、flag 获取率、被拒动作数。
- **无需手工起靶机**：场景用 `fixtures` 声明依赖，评测器自动拉起/回收本地 lab 靶机。
- **零成本离线回归**：`--set llm.backend=replay --set llm.replay_script=<录制脚本>`（`trina run --record` 录制）。
- 结果落盘：`reports/eval/<suite>-<ts>.md`（中文指标表）与 `.json`（逐场景明细，可机器分析）。

### TSecBench 平台接入（官方 Agent 答题 API）

```bash
export BENCHMARK_BASE_URL='...' BENCHMARK_TOKEN='...'
python3 -m trina bench --dry-run                # 只列题目
python3 -m trina bench                          # 逐题起容器 → 渗透 → 提交 flag → 回收
```

托管模式镜像与平台操作见 [`docs/TSECBENCH_AGENT.md`](docs/TSECBENCH_AGENT.md)；镜像入口为
`docker build -t trina-tsecbench .`，平台注入 `BENCHMARK_*` 后容器自动开始解题。
OpenCode Go 的接入与两轮单题冒烟结果见 [2026-11-04 评测报告](评测/2026-11-04_TSecBench_OpenCode_Go/评测报告.md)。
按日期整理的评测报告、截图和脱敏结果数据见 [评测目录](评测/README.md)。

## 常用命令

```bash
python3 -m trina doctor                                   # 环境自检（后端连通性、外部工具、护栏边界）
python3 -m trina tools --verbose                          # 工具清单与参数表
python3 -m trina guard check 8.8.8.8 127.0.0.1            # full 模式下均直接放行
python3 -m trina tool port_scan --target 127.0.0.1        # 单工具执行并记录审计
python3 -m trina run --target 127.0.0.1:9099              # 默认无需 --allow-exploit
python3 -m trina run --target 127.0.0.1 --set scope.trust_mode=restricted  # 显式恢复旧边界
python3 -m trina watch                                    # 实时监视最近一次运行（工作台视图）
python3 -m trina watch <run_id> --once                    # 只打印一次（脚本留档）
python3 -m trina ranges list                              # 靶场适配器状态
python3 -m trina eval run --suite web                     # 跑评测套件（指标 + 报告）
python3 -m trina eval adversarial --port 9100             # 蓝队对抗代理（WAF/封禁/限速/篡改/蜜罐）
python3 -m trina lab --http --ssh                         # 本地靶机（HTTP + 弱口令 SSH）
python3 -m unittest discover -s tests                   # 完整回归，数量和结果以本轮原始输出为准
```

## 目录

```
trina/            核心包（brain / tools / adapters / report / eval / lab；洞察层：hypotheses / failure / evidence_graph / board）
configs/        主配置
docs/           方案与文档（PLAN / ARCHITECTURE / GUARDRAILS / EVAL / RUNBOOK）
logs/           审计哈希链（每 run 一个 JSONL）
runs/           运行工作区（state.json 等）
reports/        报告（Markdown / HTML / 评测报告）
tests/          单元测试（护栏/审计/注册表/大脑/状态/报告/评测）
```

## 环境依赖

- Python ≥ 3.10，已装：`pyyaml requests paramiko rich`（本机另有 `bs4 aiohttp httpx`）。
  缺失可选依赖时对应能力会**明确降级**而不是崩溃（如无 `pymysql` 则跳过 MySQL 弱口令验证）。
- 外部工具（nmap / nuclei / sqlmap / hydra / ffuf / nmap 等）**非必需**：存在即优先使用，缺失自动降级到内置引擎并在结果里标注 `engine=builtin`。
- Docker 靶场可选；WSL 需启用 Docker Desktop 集成。自定义适配配置放在 `~/.trina/ranges` 或通过 `--range <YAML路径>` 显式传入。

## 执行信任模式（详见 `docs/GUARDRAILS.md`）

- 默认 `scope.trust_mode=full`：公网、`exploit`、破坏性方法、载荷模式和尝试规模不触发授权拒绝，也不弹人工审批。
- `scope.trust_mode=restricted`：恢复原来的网段白名单、动作等级、破坏性列表、禁止模式和规模限制。
- 两种模式都保留参数类型校验、工具注册、超时、取消、速率控制和审计哈希链。

> 信任模式决定软件是否阻塞执行；任务授权范围由使用者负责。
