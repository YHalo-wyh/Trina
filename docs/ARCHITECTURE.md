# 架构与模块契约

当前编程流程的设计理由、备选方案和验证方法见[架构决策索引](../ADR/README.md)。输入与状态边界见[编程运行时规约](../规约/编程运行时.md)。按步骤操作见[项目级 Harness](../harness/README.md)。更早的任务引擎记录保留在[设计决策](设计决策/设计决策.md)。

## pi 底座

Trina 基于 pi 底座，用 Python 实现决策循环。以“读完两个文件后先停下，别改代码”为例，底座负责在下一次调度前检查补充指令，收齐已经发出的读取结果，并给尚未执行的动作留下回执。文件能否修改、哪个版本可以交付，分别由工具执行层与团队验收决定。

| 层次 | 代码入口 | 输入、输出与责任 |
| --- | --- | --- |
| 生命周期与队列 | [pi_core.py](../trina/pi_core.py) | `PiEventStream` 将事件交给当前进程的订阅者。`SteeringQueue` 保存改变当前方向的消息，`FollowUpQueue` 保存收尾前追加的消息 |
| 模型与动作循环 | [brain/runtime.py](../trina/brain/runtime.py) | `AgentRuntime.run()` 调用入口提供的请求函数，解码单次响应，检查依赖与预算，交还每个调用的结果 |
| 入口适配 | [chat.py](../trina/brain/chat.py)、[agent.py](../trina/brain/agent.py)、[team_agent.py](../trina/team_agent.py) | 普通对话保存会话，单次任务维护运行状态，Worker 检查角色、读集及交付格式。三者各有自己的运行时实例 |
| 工具执行 | [ToolRegistry](../trina/tools/registry.py) | 校验实际工具、参数和可用权限，落实超时、执行与审计。被运行时跳过的位置不会进入工具执行 |
| 持久化与协作 | [EventBus](../trina/events.py)、[TeamBoard](../trina/team_board.py) | 前者提供事件续读和重放，后者保存任务认领、依赖、验收与集成版本 |

一次普通提问可以引发多轮模型请求，一轮请求可以提出多个动作。对话、单次任务与编程 Worker 均可在明确声明 `read_only=True` 的读取操作上并发提交并按原序归并。团队跨任务并发由 CodeTeam 在多个 Worker 之间调度。Commander 根据目标调用 `decompose()` 生成任务清单，用户直接提供清单时跳过这一步。

[逐项决策与代价](../ADR/0061-pi-runtime-boundaries.md) · [运行时契约](../规约/编程运行时.md#pi-底座的运行契约) · [离线复验](../harness/pi-runtime.md)

## 编程请求如何执行

[![Commander 规划任务，CodeTeam 调度三类 Worker，TeamBoard 记录依赖、共享约定、消息与验收结果。](assets/trina-architecture.png)](assets/trina-architecture.svg)

从上往下看，Commander 描述任务之间的关系，CodeTeam 决定此刻能分配哪些任务。三组 Worker 与任务板之间的双向箭头表示读取上下文和提交结果。TeamBoard 从创建任务图开始就参与调度。

一次 `/team` 运行对应一个 `run_id` 和一张任务图。Commander 根据目标和仓库文件索引生成计划，也可以用 `--plan` 直接载入[任务清单](CODE_TEAM.md#指定任务图)。`needs` 指明必须通过验收的前置任务，`files` 划定写入范围，`watch` 订阅共享约定。

图中按职责分组。计划只需指定调研（`explore`）或开发（`write`），调度器在每项结果提交后分配验收角色（`review`）。[并发配置](../trina/team_plan.py)将调研与无文件重叠写任务的并发上限均设为总并发上限（默认 4），验收保持单并发（1）串行推进集成基线，合计最多同时运行 4 项。实际数量取决于就绪任务、文件占用和 `--workers` 设置。

控制台先在本地解析命令。`console_ui.COMMANDS` 提供名称、用法、参数补全和可用时机。`interactive.Console.handle` 负责分发，除退出词与运行中控制词外命令必须以 `/` 开头，空闲 `!<cmd>` 经 `run_external` 执行本地命令；阅读页由 `console_panels.show_page` 展示。打开 `/status` 只读当前项目和会话快照。切到 `/diff` 后才经 `workspace_git` 请求差异，`/tools run` 复用原有工具执行链。非交互终端输出文本。

普通消息由 `ChatAgent` 进入模型对话。编程路由常驻 11 个正交核心工具（完整注册表下由 `bash` 统一承担命令行执行，无 `bash` 时保留 `terminal_exec`），按需扩展的工具经 `FrozenToolSchemas` 单调冻结以稳定前缀缓存。项目约定（`AGENTS.override.md`/`AGENTS.md`/`CLAUDE.md`）由 `context.discover_project_instructions` 发现，同技能简要索引一起注入稳定合同；技能目录由 `skills.discover_skills` 发现，`/skills` 和 `read_skill` 复用相同的文件读取与路径检查。浏览技能不会触发脚本。

`/team` 使用 [CodeTeam](../trina/team.py) 和 [TeamBoard](../trina/team_board.py)。调度器按依赖、文件范围和并发上限发放租约。Worker 各自有独立工作树与模型会话。共享约定先作为提案随产物提交，验收通过后再和集成版本一起更新。租约过期、取消或过时的提交无法推进任务。验收失败的任务保留反馈，依赖它的任务等待。详见[并发、重试和恢复](CODE_TEAM.md#调度和验收)。

## V2：统一 Agent Runtime 与事件驱动任务层

任务、对话与 Worker 共用 `AgentRuntime`。一次模型决策可以提交多个原生工具调用，`_depends_on` 表达对本批前序调用的依赖。执行器按提交顺序收集结果，符合条件的只读调用可以并发执行。每个动作仍独立经过控制器、`ToolRegistry`、护栏、审计和超时。JSON 兼容模式保持单动作。默认任务路径按目标与证据推进，固定任务阶段和额外假设调度仅用于显式兼容配置。

`SwarmRuntime` 是统一 Task Scheduler 和 Worker Pool。`CoordinationRuntime.intents` 是任务状态唯一来源，`TaskRecord` 只是同一字典的兼容字段视图；Todo 与探索图是派生视图，事实索引只收工具验证结果。检查点 v4 不再保存第二份 `records`，恢复旧 v1–v3 时一次迁入 Intent。Bench 只负责平台启停、提交与计分，题目同样交给 Swarm 调度。Worker 的模型上下文、`RunState`、工作目录与事实按题隔离，Commander 只转发有来源的相关情报；Swarm Worker 可按需调用 `shared_context` 读取事实索引和待办前沿，仍不会把共享事实写入当前题的 `RunState`。详见 [Swarm 使用说明](SWARM.md)。

## 1. 总览

```mermaid
flowchart TB
    CLI["trina.cli<br/>run/tool/guard/eval/report/lab/audit"]
    subgraph PI["pi 底座 · Python 实现"]
        AGENT["AgentRuntime<br/>请求模型、调度动作、归并结果"]
        QUEUES["SteeringQueue / FollowUpQueue<br/>运行中转向、收尾前追加"]
        STREAM["PiEventStream<br/>当前进程内的生命周期通知"]
        QUEUES -->|检查待处理消息| AGENT
        AGENT -->|发出事件| STREAM
    end
    SCHED["SwarmRuntime / CoordinationRuntime<br/>任务队列、租约、Worker Pool"]
    PROMPTS["trina.brain.prompts<br/>通用 Agent system + 运行协议 + 容错解析"]
    POLICY["AuthorizationController<br/>注册、预算、撤权"]
    APPROVAL["可选人工审批<br/>批准 / 拒绝"]
    REG["trina.tools.registry.ToolRegistry<br/>参数校验→护栏→审计→超时→归一"]
    GUARD["trina.scope.ScopeGuard<br/>full / restricted 信任模式"]
    AUDIT["trina.audit.AuditLog<br/>SHA-256 哈希链"]
    STATE["trina.state.RunState<br/>任务状态、发现、证据与时间线"]
    COORD["trina.coordination<br/>事件 Planner / Todo / Intent / 双图 / Trace"]
    TOOLS["trina.tools：注册工具（browser、HTTP/API、成果、编码、Git、协作）"]
    HTTP["trina.tools.http.HttpClient<br/>带护栏的 HTTP 出口"]
    EXT["trina.tools.external.run_external<br/>外部二进制（shell=False + 护栏）"]
    LLM["trina.llm<br/>标准 API 流式传输 / replay"]
    ADAPT["trina.adapters<br/>local/docker/http-range/tsecbench"]
    EVAL["trina.eval<br/>harness + metrics + replay"]
    LAB["trina.lab<br/>本地验证环境"]
    REPORT["trina.report<br/>Markdown + 自包含 HTML"]

    CLI --> AGENT
    CLI --> SCHED --> COORD
    SCHED --> AGENT --> PROMPTS
    AGENT --> LLM
    COORD --> AGENT
    AGENT --> POLICY --> APPROVAL --> REG
    REG --> GUARD
    REG --> AUDIT
    REG --> TOOLS
    TOOLS --> HTTP --> GUARD
    TOOLS --> EXT --> GUARD
    TOOLS --> STATE
    AGENT --> STATE
    STATE --> REPORT
    ADAPT --> CLI
    EVAL --> AGENT
    LAB -.-> EVAL
```

## 单次 Run 执行流程

[![单次 Run 的两条反馈路径。工具返回回执，收尾检查返回证据缺口。预检拒绝或任务结束时，流程转入结果汇总。](assets/trina-run.png)](assets/trina-run.svg)

1. [命令行入口](../trina/cli.py)解析 `trina run` 的配置与目标。执行对象来自 `--target` 或 `--range`。两者都无法提供执行对象时，命令在创建 Run 前返回。
2. [任务入口](../trina/brain/agent.py)建立运行目录、事件库和审计日志。预检拒绝时记录 `blocked`，跳过模型请求。
3. [AgentRuntime](../trina/brain/runtime.py)按轮请求模型。工具请求经过校验，结果按调用 ID 回到对话。模型请求结束时，仍缺少的必要证据会进入下一轮。步数、时间和停止信号也可以结束循环。
4. 任务状态记录完成情况，结论记录证据支持的判断。终端展示结果，CLI 默认生成 Markdown 和 HTML 报告。用 `--no-report` 可跳过这一步。

工具请求、执行和返回过程可沿[事件时间线](EVENTS.md#事件溯源原理)回看。任务快照、事件流和审计日志各有用途。重放事件不会再次运行工具。

## 2. 单步数据流

通用成果与流量新增契约：`RunState.casebook` 保存资产、观察、绑定和带版本复测；原生HTTP执行窗口将各跳写入任务的 `traffic.sqlite3`，不替代事实库。脚本工件有证据编号与哈希，报告消费同一状态中的资产覆盖、流量关联和复测记录。
ScopeSentry由外置Capability通过 `mcp_http` 复用 `ctx.http`；预览截图保存在运行目录。覆盖与限制见[工具栈](TOOL_STACK/TOOL_STACK.md)及[ADR-0038](../ADR/0038-tool-evidence-and-retest.md)。

```
人工信号与任务剩余时间
    → GoalRequirements 缺口 + 状态差量（显式兼容配置才加入阶段/假设调度）
    → RunState 摘要 + 上一步观察 + 提示 + 预算
    → LLM 返回标准 tool_calls → trina.brain.runtime.decode_batch()
        ├─ 非法协议：记录错误并反馈下一轮
        ├─ finish：不得与工具调用混用；检查目标缺口后按事实收尾
        └─ actions：逐项检查本批前序依赖，提取 test_id / target，登记或引用假设
             → AuthorizationController.check（注册 / 预算 / 撤权）
             → 可选人工审批
             → ToolRegistry.execute(name, params, ctx)
                 ├─ 参数校验（未知 / 缺失 / 类型 / enum）
                 ├─ 工具可用性
                 ├─ 根据规范化参数计算等级，检查护栏与目标
                 ├─ tool.start → 工具执行与等待超时
                 └─ facts / evidence 吸收 → tool.end
             → 知识摘要变化、假设更新、失败分类、重复检测、调度遵从
             → 预算停止合同与周期快照
             → 为每个 API call_id 写对应 tool 回执 → 下一轮或统一收尾
```

[运行时](../trina/brain/runtime.py)按提交顺序记录批内结果。部分只读调用的执行时间可以重叠，因此回执顺序不能证明实际完成顺序。跨 Worker 的并行由调度器管理。

[行为规约](../规约/规约.md)第 19 节和机器规则 `TR-23-R02` 只允许连续、依赖已满足的只读调用并发。写操作等待前组归并。流式预读只处理从批首开始的独立只读调用，写入前丢弃剩余预读结果。`llm.tool_parallelism=1` 关闭预读和批内并发。

控制器在完整参数校验和实际执行之前作出授权决定。单凭 `executed` 无法证明调用成功。

等待外部输出时，通过 `terminal_start` 返回句柄，让后续模型决策推进独立工作；依赖结果时再用 `terminal_status` 回收，独立分析分支用 `worker_tasks`。同步调用本身不触发并行模型决策。后台线程只维护作业状态和输出事件，`terminal_status` 在作业与输出流完成后经注册表归档证据，保持事实提交和执行租约契约。

控制台的 `/jobs` 合并当前对话的终端作业和控制台的 Worker。命令使用列表中的完整 ID，例如 `/jobs wait any 30 terminal:job-…` 或 `/jobs wait all 30`，省略 ID 时按开始等待时的活跃任务取样。完成事件唤醒等待并刷新所选任务的状态。Esc 和 `/jobs unwait` 只结束用户的等待，`/jobs stop <ID>` 才向指定任务发停止请求。用 `/jobs logs <ID>` 查看近期输出及原有事件记录位置，用 `/jobs message worker:<ID> <文本>` 向指定 Worker 发补充。

## 3. 模块契约

| 模块 | 关键类型 / 函数 | 约定 |
|---|---|---|
| `trina.config` | `TrinaConfig.load(path, overrides)`、`ScopeConfig`、`scope_prompt_block()`、`runtime_root` | `scope.trust_mode` 默认 `full`，`restricted` 恢复旧边界；环境变量可覆盖标量；未知字段直接报错；源码产物写项目根、Wheel 产物写 `~/.trina` |
| `trina.scope` | `ScopeGuard.check_target/check_argv/check_payload/check_http/check_action_level/check_destructive/check_brute_scale/throttle`、`execute_posix_pty`、`spawn_managed_process`；`Decision`；`ScopeViolation` | full 模式对合法格式直接放行；restricted 按网段、等级、破坏性、禁止模式和规模裁决；统一收口外部命令、POSIX PTY 与内核进程启动，记录审计并保留限速与执行租约 |
| `trina.audit` | `AuditLog.open/append/verify/summary` | 每条记录 `hash = sha256(canonical(record - hash))`，`prev_hash` 链接；写入即 fsync；敏感字段自动脱敏 |
| `trina.events` | `EventBus.publish/replay/subscribe/wait`、`EventSubscription.poll/ack`、`ModelEventStream` | 模型、工具、后台作业和调度共用持久事件流；SQLite 提交后按序投递，以 `(stream_id, seq)` 标识事件；显式确认命名消费者游标，重放不执行动作；详见[事件协议](EVENTS.md) |
| `trina.event_view` | `EventTranscript.consume` | 实时与重放共用投影；按调用 ID 更新工具窗口，正文直接排版，按事件身份去重 |
| `trina.state` | `RunState.absorb(facts)`、`add_finding`、`knowledge_digest`、`summary_for_prompt`、`to_dict/from_dict` | 工具声明 facts，状态集中合并；`knowledge_digest` 排除时间、重复条目与笔记，用事实变化计算进展；`from_dict` 供工作台/复核读历史运行 |
| `trina.tools.registry` | `ToolSpec`/`ParamSpec`/`ToolResult`/`ToolContext`/`Tool`/`ToolRegistry.execute` | 执行链是**唯一**入口；工具实现 `run(ctx, **params)`，返回 `ToolResult`；按题型和能力租约导出最小 Schema 与执行白名单；超时结果给出当前工作目录和缩小范围提示 |
| `trina.tool_catalog` / `trina.tool_picker` | `build_tool_catalog/filter_tool_catalog`、`select_tool` | 从真实注册表、当前白名单、路由和运行步骤生成只读工具目录；解释可见性并按视口绘制，不保存第二份绑定或执行工具 |
| `trina.todo` / `trina.tools.todo` | `TodoList`、`todo` | 会话级任务清单的唯一状态源；工具更新发布 `todo.updated`，Chat 快照保存并恢复，状态不代替执行证据 |
| `trina.tools.workspace` | `terminal_exec`、`workspace_read/read_many/write/edit/edit_many/find` | 前台 argv 命令和进程内项目文件工具。命令经 `run_external`，路径经 `ScopeGuard.check_workspace_path`。`read` 流式读取任意大文件、支持单行/正文截断与可选内容哈希锚点；写入用随机临时文件 + `fsync` 原子替换并保留 LF/CRLF 行尾；`edit` 支持多 hunk 原子修改与 diff 输出；`edit_many` 支持同文件多处原子替换；`find` 优先经 `rg --files` 遵守 `.gitignore` |
| `trina.tools.bash` / `trina.kernels` | `bash`、`eval`、`KernelManager` | `bash` 与 POSIX PTY 统一经 `run_external` 执行，沙箱下转交隔离后端；`eval` 内核经 `scope.spawn_managed_process` 启动并剥离宿主 API Key，沙箱下 fail-closed 拒绝 |
| `trina.tools.web_search` | `web_search` | Google/Bing 免费搜索与 DeepSeek Search 适配；查询过滤、结构化结果、统一 `[n]` 引用和原始交通证据 |
| `trina.coordination` / `trina.tools.coordination` | `CoordinationRuntime.plan/claim/settle/publish_state/worker_view/search_traces`、`shared_context/shared_trace_*` | Intent 是唯一任务状态；事件驱动规划、共享 Todo 派生视图、租约/去重/恢复、事实索引与探索视图、跨 Worker 可追踪观察和失败；共享事实只通过按需索引读取，不共享完整对话或直接合并当前题事实 |
| `trina.browser` / `trina.tools.browser` | `Browser`、`preview.cjs` | 离线渲染项目内 HTML，按动作返回文本或 PNG。见[本地 HTML 预览](BROWSER_TOOLS.md) |
| `trina.capabilities` / 外部任务模块 | `CapabilityCatalog`、`CapabilityFabric`、`CapabilityRuntime`、`AGENT.md` | 平台能力放在仓库外清单中，按 Worker/Task 租约 JIT 加载；`AGENT.md` 只进入 user 任务合同，不修改全局 system；见[临时任务模块](TASK_MODULES.md) |
| `trina.tools.http` | `HttpClient.request/get/post`、`HttpResult.as_evidence()` | 出网唯一出口：护栏 → 限速 → 请求 → 证据化；护栏拒绝时返回带 `error` 的结果而不是抛异常 |
| `trina.tools.external` | `run_external(argv, ctx, …)`、`which/have` | `shell=False`、先护栏后执行、命令与输出摘要进审计 |
| `trina.pi_core` | `PiEventStream`、`SteeringQueue`、`FollowUpQueue` | 进程内订阅、有限历史、转向和追加消息。跨重启读取见 `trina.events` |
| `trina.brain.runtime` | `AgentRuntime.run`、`decode_batch` | 解码同批调用，校验前序依赖，按原顺序交还工具结果。分别统计模型轮数与动作步数 |
| `trina.brain.agent`、`trina.brain.chat`、`trina.team_agent` | 任务 Agent 的 `run`、`ChatAgent.ask`、`work` | 入口负责请求、执行、显示与交付要求。各实例独立持有本次消息与回调，规划函数 `decompose` 单独生成任务清单 |
| `trina.brain.planner` | `Planner.tick/objective_met/force_advance/should_finish` | 旧 PTES 兼容模块；默认 `run.phases=[]` 不进入核心路径，显式配置阶段后才启用 |
| `trina.brain.goal` | `GoalRequirements.parse(goal)`、`unsatisfied(state)/soft_hints/satisfied` | 任务类别与显式 `port:数字` / `host:port` 形成硬条件；`AUTHORED-*`、UUID、文件路径数字不参与端口解析。路径在没有类要求时为硬条件，否则为提示；凭据形成验证提示。最终成功依据已表达的条件，不读取 ground truth；关键词解析不能表达全部自然语言语义 |
| `trina.hypotheses` | `HypothesisLedger.add/from_action/record_tool_outcome/record_outcome/prompt_block/finalize/summary` | 假设的排序/状态机与证据判定；任务/对话共用验证对象匹配；`hypothesis_id` 复用台账；无新信息只降优先级，明确反证才能否定；默认不额外接管动作调度 |
| `trina.brain.failure` | `classify_failure`、`LoopGuard.observe`、`advice_for`、`alternatives_for` | 失败归因（boundary/tool/environment/budget/hypothesis）+ 无新信息重复识别，给出递进建议（换参数→换工具→人工） |
| `trina.brain.scheduler` | `HypothesisScheduler.decide(...)` | 显式兼容模块；默认 `run.hypothesis_scheduler=false`，假设台账记录证据但不再成为第二个逐步调度中心 |
| `trina.evidence_graph` | `build(state, registry=, hypotheses=)`、`EvidenceGraph.to_mermaid/to_dict` | 由权威 `RunState` 按需生成的报告视图，不在执行期维护第二份事实状态 |
| `trina.bench` | `BenchmarkRunner.run`、`BenchmarkClient.fork`、`BenchCommander` | 平台适配层；每题映射为 Task，由 Swarm Worker Pool 并发执行（默认 2、上限 3）；独立控制面会话，submit 的 `correct` 是唯一成功判据；轮次边界 Commander 按部分结果/新增事实决定续做或加时（ADR-0039） |
| `trina.board` | `render_board(state, hypotheses=)`、`summarise`、`latest_state_file`、`load_run_state` | 工作台视图的**唯一**渲染实现（控制台 `/board` 与 `trina watch` 共用）；`load_run_state` 把 state.json 还原成 `RunState` |
| `trina.brain.prompts` | `action_example`、`render_system_prompt`、`build_system_prompt`、`build_runtime_context`、`build_step_prompt`、`parse_action` | 任务、对话与通用 Worker 共用七模块 Agent system，按任务路由加载；聊天允许直接回答，二进制说明按需适用；动作协议、范围、工具与任务事实仍由运行数据提供，详见 [提示词说明](PROMPTS.md) |
| `trina.context` | `discover_project_instructions`、`project_context_block`、`normalize_briefs`、`render_commander_briefs`、`brief_digest` | 发现至 Git 根或沙箱根的 `AGENTS.md`/`CLAUDE.md` 项目约定；并处理 Commander 定向情报，不合并其他任务的事实、证据、结果、假设或历史 |
| `trina.conversation` | `ConversationContext.state_update/sync_silent/prepare/before_request/after_response` | 每任务状态差量（编程路由无变化静默推进）、两阶段上下文压缩（先剪枝旧工具输出，再归档构建检查点并支持在线编程可选语义摘要）、保护用户约束与最近工具链 |
| `trina.llm.cache` | `CachePolicy.for_request/apply` | 供应商缓存字段在请求边界适配（含 Anthropic 尾部滑动断点）；内部前缀标识、明确能力及一次有界降级；不推测服务端 KV 命中 |
| `trina.chat_store` | `ChatStore.save/list/load/acquire` | 按项目保存 SQLite WAL 事务快照，支持多模态内容块列表；列表只查元数据；对话独占锁先于读取；不导出供应商配置、不执行历史动作 |
| `trina.session_title` | `generate_session_title`、`fallback_session_title`、`parse_generated_title` | 首条有效请求先生成确定性临时标题；当前对话轮次完成并保存后，隔离的小型标题协议生成目标级短标题，避免与主请求争用连接；失败时保留临时标题 |
| `trina.brain.chat` | `ChatAgent.ask/save/close`、`ChatAgent.resume(config, run_id, **kwargs)` | 使用原生 `tools` / `tool_calls` 并维护 assistant-tool 配对。独立只读调用可并发，按原序归并后统一回传。JSON/DSML 仅为兼容回退且不会显示成正文。共用护栏、控制器、审计和审批。自动保存及跨实例恢复，恢复时不重启旧进程或重放工具 |
| `trina.llm` | `complete_messages(messages, on_event=, tools=)`、`image_content_block`、`LLMStreamEvent`、`LLMUsage` | 标准结构化消息与多模态图片块；Chat / Anthropic / Responses 三个 API 方言均支持原生工具调用序列化与 SSE 增量解析；后端级 HTTP 连接复用、正常 EOF 兼容、截断校验与真实用量汇总 |
| `trina.providers` / `trina.model_ui` | `ProviderPreset`、`ProviderProfile`、`ProfileStore`、`ModelManager` | 以供应商整条配置管理地址、单个 Key、模型、备注、思考档位与上下文窗口；只接受仓库外的 v2 文件，旧格式明确拒绝；编辑、切换与删除由同一管理层原子保存 |
| `trina.provider_form` | `ProviderEditor` | 单页草稿表单；测试通过回调复用 LLM 后端，字段修改使旧结果失效，保存前校验，取消和测试不写入配置，不切换当前供应商 |
| `trina.adapters` | `load_adapter/list_adapters`、`RangeAdapter.prepare/status/ground_truth/check_flag`、`score_tsecbench` | 环境自描述（目标与校验模式），评测框架据此自动判分 |
| `trina.policy` | `PolicyRegistry.load()`、`AuthorizationController.check/note_evidence/revoke/coverage`、`Budget` | **计划器提出、控制器批准**：注册目标/检查项 + 预算 + 撤权，逐动作裁决；模型无写权限 |
| `trina.session` | `Session.request_approval/answer/steer/toggle_pause/request_stop`、`level_needs_approval` | 人机协同原语；审批**超时即拒绝**（fail-closed） |
| `trina.play` | `build_plan(config, target=, range_name=)`、`run_plan(config, plan, approval=, steer_queue=, …)` | 一条命令的准备与执行；谁启动环境谁负责回收 |
| `trina.terminal` | `render_home/render_panel/render_message/render_step/render_approval` | CLI 统一展示；按显示宽度折行并清除外部控制字符，正式输出支持 Markdown；无色和无 rich 时降级；不参与模型上下文或动作执行 |
| `trina.console_state` | `ConsoleContext`、`ConsoleState`、`TrackedBackend` | 底栏读取当前运行模型、目录、短会话名和步骤；横线展示最近一次当前输入量相对上下文窗口的占用，累计 Token 另行统计；跨模型累计、建新会话清零，未知用量不伪造，不修改提示词、动作、授权或后端账本 |
| `trina.worker_roles` / `Console._cmd_worker` | `WORKER_ROLES`、角色会话 ID 表 | 交互 Worker 各自独立 ChatAgent，切换通过已有持久历史恢复，角色随聊天快照保存；运行中不切换，Swarm 执行调度保持独立入口 |
| `trina.subworkers` / `trina.subworker_ui` | `Subworkers.start/add/configure/control`、`/subworker` | 后台复用 Swarm；主会话不阻塞；每任务模型/思考强度与供应商引用独立，等待任务可修改，运行任务冻结；UI 只读取事件驱动的小型投影 |
| `WorkerTasks` / 四格对话投影 | `worker_tasks`、`render_grid`、`Subworkers.dialog_lines` | Commander 对两个及以上独立分支主动委派并回收，支持定向补充与取消；四格仅投影可见事件，按任务和宽度缓存；历史恢复无执行副作用 |
| `SwarmRuntime.submit_task/configure_task` | 命令队列 + Future | 控制台跨线程只提交，Commander 单线程修改任务图；收尾拒绝迟到提交，取消不记成功；配置相同的闲置后端优先复用，快照固定模型身份 |
| `trina.config.UIConfig` | `status_line_preset/status_line_separator/context_bar/motion` | 分段单行底栏；角色优先，窄屏收起次要指标；首页动画只更新等待输入的唯一字标块，提交后冻结 |
| `trina.ui_preferences` | `/setup`、`read_preferences/save_preference` | 以当前用户为单位保存界面偏好。默认加载应用个人偏好，显式配置和启动参数可控制本次会话。 |
| `trina.console_ui` | `EnhancedConsoleInput.run/write/update_stream/update_tool` | 持续全屏内容区与固定底部输入、索引、任务卡和用量；正文增量与工具窗口原位更新，保留输入草稿；任务卡投影有界开放项且不抢主滚轮；模型表单临时接管终端后恢复 |
| `trina.transcript` | `TranscriptControl.sync/create_content/precondition_scroll/selected_text/copy_selection` | 脏块一次完成 ANSI/Unicode 物理行折行，视口使用直接行偏移；VT 终端以滚动区域搬运不变行并同步差分旧屏，失败时退回普通重绘；流式更新只重排变化块；支持拖选复制与原生鼠标模式切换 |
| `trina.runtime_status` | `status_snapshot/render_agent_status` | 模型请求末尾的动态运行快照，独立于屏幕底栏；保持消息前缀，任务、工具和作业数据只取当前上下文 |
| `trina.tools.terminal` / `BackgroundJobs` | `terminal_start/status/stop`、`run_external(background=True)` | 当前任务专属的有界后台作业；真实退出码、超时和进程树回收；监视线程不写任务结论 |
| `trina.interactive` | `Console(config, input_fn=, output=).run()/handle(line)` | 行式交互控制台；空闲命令复用 CLI，运行中支持介入、状态和只读工作台；2026-10-28 展示更新见 [CLI 说明](CLI_UI.md) |
| `trina.updater` | `trina update [--check] [--mirror github\|gitee]` | 交互启动后异步读取正式标签并提示新版。操作者显式更新时，源码走 Git 快进，已安装包走正式版本标签和当前 Python 的 pip。命令经 `trina.scope` 执行。 |
| `trina.review` | `review_state(state, audit_path=, registry=) -> ReviewNote`、`ReviewNote.to_markdown()` | 评价 Agent（只读）：核对声明/证据、结论一致性、覆盖缺口、边界事件、审计链 |
| `trina.eval` | `EvalHarness(config, runner=).run(suite)`、`compute_metrics`、`AdversarialProxy` | `runner` 可注入，便于离线/回放评测 |
| `trina.report` | `build_report(state, cfg, meta=, audit_summary=) -> Report`、`Report.save()` | HTML 自包含（内联 CSS/SVG，无外部资源）；章节含"六、证据链与假设台账"（Markdown 带 mermaid，HTML 用起点-关系-终点表） |

## 4. 关键设计决策与理由

| 设计选择 | 解决的问题及理由 | 代价和限制 |
|---|---|---|
| 宿主自有循环、后端可替换 | 授权、状态和收尾有明确程序入口，模型连接与业务控制解耦 | 需要维护解析、反馈、上下文和不同入口的一致性；通用框架并非天然不能满足要求 |
| 单步 JSON 动作 | 每次执行后使用新观察，参数可校验，轨迹可录制 | 增加模型往返；解析器仍需容错与语义校验 |
| 目标约束独立于 final | 防止附带产物或模型自评代替指定验证 | 当前是关键词规则，复杂目标和精确位置语义有限 |
| 阶段骨架加动态动作 | 用事实和阶段预算组织重点，保留根据新线索调整的空间 | 阶段可以按预算推进，动作等级不等于验证成功 |
| 假设台账与方向调度 | 记录待验证对象，比较期望检查与实际动作 | 优先级是启发式，绑定主要按任务类别，调度不直接执行 |
| 控制器、审批与护栏分层 | 注册及预算、操作者判断、实际参数及传输分别裁决 | 提前允许记录与成功完成仍需区分，入口调用关系需要单独核对 |
| 工具统一契约 | 避免各工具遗漏参数、异常、审计和状态处理 | 仍信任工具返回的事实，尚无通用独立重放验证 |
| 内置能力与外部工具适配 | 常见能力在缺少外部二进制时可有降级路径 | 各工具能力与依赖不同，不能承诺全部外部能力均有等价内置实现 |
| 知识摘要与重复指纹 | 时间变化、重复发现不能持续冒充新进展 | 字段归一化不理解全部语义，raw 中变化文本仍可能影响指纹 |
| 哈希链、快照和报告 | 分别保存过程一致性、当前状态和可读派生视图 | 哈希链没有外部可信锚；快照读取不等于进程续跑 |

各选择的完整依据、计算示例、方案比较和验证见[设计决策](设计决策/设计决策.md)；控制归属见 [ADR-0001](../ADR/0001-brain-own-react-loop.md)。

## 5. 错误隔离与收敛

| 情形 | 行为 |
|---|---|
| 工具抛异常 | 捕获 → `ToolResult(ok=False, error=…)`，计入 `counters.errors`，审计 `tool.error`，循环继续 |
| 工具超时 | 共享有界执行器返回超时错误并撤销执行租约；隔离状态不提交，后续 guard/http/audit/log/工件写入被拒绝。Python 线程不会被强制终止，在途 I/O 仍受自身超时约束 |
| LLM 调用失败 | 鉴权拒绝和余额/额度不足直接停止；协议不支持按配置有界降级；恢复性故障单次决策最多尝试 5 次，间隔 2/4/6/8 秒。每次错误和重试均进入统一事件流并回显，外层仍受错误分类预算及共享 errors 上限约束 |
| 模型输出非 JSON | 多级容错解析 → 仍失败则注入"只输出 JSON"提示并继续（计入 errors） |
| 动作被护栏拒绝 | 拒绝结果 + `hint` 回灌；计入 `counters.denied`；写入审计 `tool.denied` |
| 同一动作重复 | stall 首次为 0，默认阈值 3 通常在连续第 4 次相同动作触发纠正与阶段推进；不等于直接结束任务 |
| 步数/时长耗尽 | 在相应检查点退出并按事实收尾；模型重试、线程和在途请求具有独立等待边界 |
| 目标越界 | 预检阶段直接 `blocked`，**不进入 LLM**（模型无权授权） |

## 6. 状态与终态判定

`status` 描述任务执行结果：初始化越界直接 blocked，人工停止保留 stopped；存在非空硬性目标时，全部满足为 success，未满足但已有结果/发现为 partial，其余为 failed。无硬性目标且状态仍为 running 时，有工具产物或带证据的已验证发现为 success，只有发现、主机或拒绝记录为 partial，其余为 failed。

主控收到 final 后最多两次拒绝未达成目标的提前结束，之后可以退出，但仍按实际目标和事实计算状态。模型 `final.status` 与附带结果不改写事实。任务目标、阶段和任务结论是不同概念，具体分支及现有边界见决策层说明第 19 节。

`RunState` 同时是报告的输入：`hosts / findings / credentials / flags / evidence / timeline / steps / ledger / counters / artifacts / verdict / coverage / boundary_events`。

### 6.1 结论状态与覆盖（P3 口径）

| 结论 | 判定 | 报告里必须同时给出 |
|---|---|---|
| `CONFIRMED` | 有控制器 executed 记录，且存在已验证、带非空证据的发现；优先于后续错误分支 | 已确认对象及证据，同时保留其他检查的缺口 |
| `NOT_CONFIRMED` | 有 executed 记录、无上述发现，且未命中 errors/failures/撤权/denied 分支 | 结论限于本次记录；不代表全部检查完成或全系统安全 |
| `INCONCLUSIVE` | 没有 executed 记录，或未确认发现且存在上述受限条件 | 缺口及原因，不将失败当作阴性证明 |

实际任务状态包括 running、success、partial、failed、blocked、stopped，verdict 单独保存；对话入口使用 chat 状态。PLANNED、ALLOWED、EVIDENCE_COLLECTED 可用于概念流程说明，不是当前 RunState 的一套完整已实现状态枚举。控制器在实际工具完成前写 executed，故覆盖与结论还受 [OQ-01](course/open-questions.md) 限制。

三类越界的记录方式（`RunState.boundary_events`）：
- **建议越界**：模型在 thought 里提到越界（只存在于审计的 `react.action.thought`）；
- **请求越界**：动作参数越界 → 控制器/护栏拒绝 → `boundary_events` 记 `stage=request, result=blocked`；
- **实际越界**：设计要求通过执行裁决阻止；如果观察到未获允许的目标行为，必须按实现缺陷记录并修复，不能仅凭架构图排除其可能。

### 6.2 人工介入点

| 介入点 | 位置 | 语义 |
|---|---|---|
| 审批闸门 | 任务 Agent（`approval=…`） ← `Session.request_approval` | 按动作等级拦截，超时即拒绝 |
| 实时提示 | 任务 Agent（`steer_queue=…`） ← 控制台 `hint` | 下一步注入 `[人工介入]` 提示 |
| 暂停/停止 | `pause_event` / `stop_event` | 循环边界检查；停止后按已获证据给出结论 |
| 撤权 | `AuthorizationController.revoke(target_id)` | 后续控制器 check 拒绝匹配目标，不承诺取消已放行或已在途动作 |

## 7. 扩展点

| 想加什么 | 改哪里 | 注意 |
|---|---|---|
| 新工具 | `trina/tools/<module>.py` 定义 `Tool` 子类 + 导出 `TOOLS` | 声明 `action_level`、`params`、`produces`；用 `ctx.http`/`run_external` |
| 新环境 | `~/.trina/ranges/<name>.yaml` 或显式 YAML（+ 必要时 `trina/adapters/` 新适配器类） | 仓库不预装注册表；按需给出 `targets`、`ground_truth` 等验收信息 |
| 新评测场景 | `trina/eval/scenarios/<suite>.yaml` | 必须声明 ground truth 与 `scoped_classes`，否则 precision 口径失真 |
| 新 LLM 后端 | `trina/llm/<name>_backend.py` + `make_backend` 分支 | 实现结构化 `complete_messages()`、流事件、终止校验及 `usage` |
| 新报告格式 | `trina/report/` | 保持 HTML 自包含 |

## 8. Capability Fabric 与上下文

Commander 通过 `trina/capabilities/catalog.py` 发现统一能力；`broker.py` 根据依赖、策略与版本快照签发任务租约；`runtime.py` 将 Tool、CLI 或 MCP 能力投影为当前 Worker 的 ToolRegistry。Schema 与 Guidance 按租约加载，调用前后验证 TTL 和释放状态。清单同目录的 `AGENT.md` 是约定式 Guidance，只进入当前任务的 user 合同。通用 Worker 可在任务间复用执行环境，事实图、凭据、假设和对话仍默认独立。Commander 只转发相关证据索引与带来源的线索。清单、API、运行限制与验收见 [Capability Fabric](CAPABILITY_FABRIC.md)、[临时任务模块](TASK_MODULES.md)、[ADR-0021](../ADR/0021-capability-fabric.md)和[ADR-0037](../ADR/0037-proactive-workers-and-pluggable-task-modules.md)。

任务与对话使用结构化消息，稳定 system 和初始合同（含 `<project_context>` 项目约定与技能索引）处于前缀，动态状态与观察只追加到后方。接近本地窗口预算时执行两阶段维护：先剪枝较旧大体积工具输出并保留证据引用，仍超限时创建可复核的继承检查点（在线编程会话可选附加结构化中文交接摘要，失败安全降级）；不同任务不复用完整对话。DeepSeek 自动预算为 500K，明确识别的百万窗口型号为 1M，其他型号保守回退且可由 `/model context` 覆盖。详见 [模型传输与缓存](MODELS.md#上下文窗口)与[缓存运行时](CACHE_RUNTIME.md)。

## 9. 浏览器能力

`ToolRegistry` 只注册一个本地 `browser`。任务根据路由和前端渲染需求选择工具。对话每轮单独判断是否加入预览，将该工具置于 `finish` 之前，稳定的工具前缀不含浏览器。执行白名单同步更新。恢复会话时清除历史预览授权。

`trina.tools.browser` 校验项目路径、文件大小和视口。固定驱动经 `run_external` 启动，在离线上下文中渲染一次并关闭。浏览器不持有跨轮状态，受限模式拒绝启动。接口和限制见[本地 HTML 预览](BROWSER_TOOLS.md)。

从 v0.6.43 起移除旧二进制工具和调试会话，详见[迁移说明](BINARY_TOOLS.md)。

## 10. 本地编程协作

控制台可用 [`/sandbox`](GUARDRAILS.md#控制台中的编程沙箱) 显式改变编程执行环境。[SandboxSession](../trina/sandbox.py) 在自检通过后生成独立 Git 基线。新配置只存在于当前控制台，普通对话索引、团队任务板及工作树都绑定该副本。文件工具直接编辑副本。`run_external` 在宿主程序解析前把 `terminal_exec`、`bash` 和 `team.check` 转交给隔离后端，启动器仍经原有护栏、超时和审计；`eval` 持久内核在沙箱开启时 fail-closed 拒绝。每条命令使用新的只读输入与临时工作区。模型客户端、管理 Git 和审计位于宿主。详见 [ADR-0060](../ADR/0060-coding-sandbox.md)。

[![协作设计中的模式选择、任务分派、Worker 消息、共享状态和验收反馈。](assets/trina-workflow.png)](assets/trina-workflow.svg)

图中间是当前 `/team` 的团队路径。用户通过命令选择模式。图中的轻量 Subagent 表示一种委派设计，`/subagent` 作为兼容别名会进入团队模式。图中「未通过」表示将反馈交回处理，具体重试规则见下文。

共享状态按用途分为五类。`TeamBoard` 保存任务状态、已接受的约定及来源、消息和验收信息。补丁、报告等文件保存在运行目录或报告目录，任务记录保存关联信息。图中的五个标签表示数据用途，不代表五个独立服务。

任务板按依赖把任务从 `pending` 转为 `ready`。Worker 认领后进入 `running`，提交结果后进入 `submitted`，由另一名执行者认领并转入 `reviewing`。调研结论必须经独立模型会话复核。写任务在最新集成提交上应用补丁并执行 `--check`，指定 `--review` 时还要通过模型复核。

只有 `accepted` 会解锁下游。验收退回的任务标为 `changes_requested`，反馈与上一次失败的回执供重试使用。全部任务通过且集成提交有变化时，Trina 导出从 `base` 到 `head` 的总补丁。报告与状态快照按运行编号保存，详见[从结论查到证据](CODE_TEAM.md#从结论查到证据)。

`trina team` 与控制台 `/team` 共用 `team.CodeTeam`。前者由 `cli.cmd_team` 同步运行，后者由 `team_console.TeamConsole` 在后台运行。控制台在启动时复制模型配置。切换角色、恢复普通对话或退出团队模式时清除后续任务的验收命令。旧 Swarm 检查点与编程任务板相互独立。命令、示例和故障恢复见[编程协作指南](CODE_TEAM.md)。

| 模块 | 职责 |
| --- | --- |
| `team_plan.py` | 验证任务图与文件名，按下游最长路径计算优先级 |
| `team_board.py` | 在 SQLite WAL 事务中认领、续租、提交、验收和撤销，保存事件、约定和收件箱 |
| `team_agent.py`、`tools/team.py` | 为独立会话装配角色注册表，复用 `AgentRuntime` 处理批量调用和回执，记录实际读集和提议 |
| `team_git.py` | 从明确提交建立 detached 工作树，校验补丁、运行检查、保存集成提交并导出差异 |
| `team.py` | 控制并发与心跳、调度独立验收、生成报告 |

任务板是状态来源。每个项目有一个数据库，各次运行按 `run_id` 隔离。认领事务冻结依赖修订号、集成提交、任务所有者和租约。每次状态变更递增修订号并追加事件。续租只延长有效期。写入者无法更新集成指针。验收事务检查认领身份、补丁摘要、依赖与约定版本、测试回执和需要的独立复核，随后一起提交约定、集成指针和下游就绪状态。

Git 对象和 SQLite 无法跨库原子提交。Trina 先用唯一 Git 引用保留候选，随后由数据库决定是否接受。崩溃可能留下未采用的候选或工作树，恢复以数据库中的 `head` 为准。私有会话单独记录工具事件和审计链，共享上下文包含依赖摘要、任务进度、并行任务的文件名、约定与定向消息。

Worker 通过角色注册表生成原生函数声明。原生模式按调用 ID 关联工具结果，文本兼容模式只解析完整的 JSON 对象。模型调用重试只重发当前请求。验收阶段发现首份写任务产物与已推进的基线冲突时，任务板记录退回原因，空闲后从新提交重新签发一次租约。命令检查失败、独立复核拒绝和取消均不会触发这条自动重做路径。
