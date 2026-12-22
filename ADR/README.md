# 架构决策记录

## 当前编程路径

先看一条请求经过的代码，再按问题选择决策记录。每份记录说明输入、由谁决定、哪些状态会变化、失败后保留什么，以及怎样证明这项选择仍然有效。

**了解 pi 底座可以按三个问题阅读。** [0046](0046-pi-base-and-host-extension-boundary.md) 解释哪些能力随 Trina 安装。[0050](0050-pi-core-kernel-and-saturn-model-probe.md) 记录了 Python 事件流和双队列的引入。[0061](0061-pi-runtime-boundaries.md) 逐步追踪一次批内转向，说明调用配对、并行提交、预算和验收分别由谁决定。读完可直接做[离线实验](../harness/pi-runtime.md)。

| 决策与顺序 | 要解释的问题 | 关联需求 |
| --- | --- | --- |
| [0062 · 工具记录与团队实时看板](0062-console-output-and-dispatch.md) | 如何对应正文和工具、分档观察预算与视图去重、在一次派发中分配多个 Worker | TR-04、TR-25、TR-26 |
| [0061 · pi 底座怎样驱动每轮决策](0061-pi-runtime-boundaries.md) | 三个入口如何复用循环、只读并发、转向时哪些动作能停止，如何从回执追到验收 | TR-04、TR-22、TR-26、TR-27 |
| [0051 · 控制台如何区分查看与执行](0051-console-command-routing.md) | 显式 `/` 前缀、空闲 `!cmd`、Ctrl 快捷键、只读页与 `/plan` 源码探索 | TR-25、TR-26 |
| [0052 · 工具冻结装配、项目约定与工作区读写](0052-tools-and-standard-skills.md) | 核心工具常驻与单调冻结、项目约定与技能发现、流式读写与多 hunk 编辑 | TR-05、TR-25 |
| [0053 · 把编程目标拆成有依赖的任务](0053-coding-task-graph.md) | 干净基线、输入校验、依赖与关键路径 | TR-26 |
| [0054 · 共享任务板、租约与版本化约定](0054-team-board-and-leases.md) | 状态归属、文件预留、超时、版本与消息 | TR-26、TR-27 |
| [0055 · Worker 的工具协议与失败边界](0055-worker-tool-protocol.md) | 调用回执、受控 `check` 自测、只读并发、两阶段压缩、传输重试与交付条件 | TR-27 |
| [0056 · 独立工作树、逐份验收与集成提交](0056-worktree-and-acceptance.md) | 读写冲突、补丁摘要、候选、验收事务 | TR-27 |
| [0057 · 重试、中断恢复和补丁交付](0057-recovery-and-delivery.md) | 中断、重试、取消、原分支与总补丁 | TR-27 |
| [0058 · 工程验证如何绑定输入和证据](0058-project-verification.md) | 规则映射、工作单、预算与证否 | TR-28 |
| [0059 · 运行截图的采集、脱敏与复核](0059-evidence-and-redaction.md) | 真实终端输出、遮盖、截图和公开范围 | 证据规范 |
| [0060 · 当前会话的编程沙箱](0060-coding-sandbox.md) | 开关、自检、文件副本、`bash` 隔离、`eval` fail-closed、团队验收和退出 | TR-25、TR-27 |

## 阅读时怎样区分历史记录

- 排查用户看到的页面，先看 0051 和 0052。0044 的工具目录仍提供查看能力，显式执行与技能发现以新记录为准。
- 追踪 `/team` 的改动，按 0053 至 0057 阅读。0029、0030 和 0042 记录旧子任务交互。旧网格里的任务不直接出现在编程任务板。
- 交接验证结论，按 0058 和 0059 核对。0019 保留早期课程交付约定。历史截图、原始评测的时间与指标按记录当时的范围解释。

[运行时规约](../规约/编程运行时.md) · [离线复现](../harness/coding-verification.md) · [工作单协议](../harness/project-verification.md) · [截图证据](../harness/evidence.md)

## 维护记录

新增决定时按顺序分配编号，保留旧文件。写清触发问题、备选方案、实际选择、影响的模块、失败路径、可复验的测试和复议条件。若替代旧决策，在两条记录之间标明适用入口及范围。尚未实装的方案单独标为提议。

## 历史记录

- [ADR 总索引](../design/README.md#adr-一览)
- [ADR-0050 纯 Python `pi-agent-core` 内核底座与 Saturn 风格六维模型能力体检](0050-pi-core-kernel-and-saturn-model-probe.md)
- [ADR-0049 精简系统提示词、ARTEX 风格双图持久化与代理自环隔离](0049-lean-system-prompt-and-engagement-persistence.md)
- [ADR-0048 首页标志：睡莲月牙与白色字标](0048-home-mark-lotus-and-wordmark.md)
- [ADR-0047 终端底栏的信息架构](0047-terminal-bottom-bar-information-architecture.md)
- [ADR-0046 底座表述与宿主扩展边界](0046-pi-base-and-host-extension-boundary.md)
- [ADR-0045 离线竞赛经验库](0045-offline-competition-memory.md)
- [ADR-0044 工具控制中心与可见性解析视图](0044-tool-control-center-and-resolution-view.md)
- [ADR-0043 会话任务清单与固定任务卡](0043-session-todo-and-sticky-task-card.md)
- [ADR-0042 Worker 四格视口与项目级 Harness 入口](0042-worker-viewport-and-harness-entry.md)
- [ADR-0041 执行前澄清与并行任务观察](0041-console-plan-queue-and-worker-grid.md)
- [架构与模块契约](../docs/ARCHITECTURE.md)
