<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/trina-wordmark-dark.svg">
    <img src="docs/assets/trina-wordmark.png" alt="Trina" width="360">
  </picture>
</h1>

<p align="center">
  <strong>一切探索皆入图，一切结论皆溯源</strong><br>
  Trina 是基于 <a href="https://github.com/badlogic/pi-mono">pi</a> 底座的确定性 Agent，面向授权渗透与本地编程。
</p>

<p align="center">
  <a href="docs/CHANGELOG/CHANGELOG.md">v0.6.62</a> · Python 3.10+ · <a href="LICENSE">Apache-2.0</a>
</p>

<p align="center">
  <a href="#运行架构">协作架构</a> ·
  <a href="#授权渗透与安全测试">授权渗透</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#日常编程">日常编程</a> ·
  <a href="#团队协作">工作流</a> ·
  <a href="#执行与溯源">执行与溯源</a> ·
  <a href="#本地评测">本地评测</a> ·
  <a href="#文档">文档</a>
</p>

## 运行架构

输入 `/team`，再说出编程目标。**Commander 把目标拆成任务图，CodeTeam 按依赖分配任务，Worker 分头调研、开发和验收。** 同一轮任务共用一张任务板，每个 Worker 都有独立的模型会话和 Git 工作树。

[![Commander 将目标拆成任务图，CodeTeam 调度调研、开发和验收三组 Worker。三组通过 TeamBoard 共享任务依赖、约定、消息和验收记录。](docs/assets/trina-architecture.png)](docs/assets/trina-architecture.svg)

**任务图决定谁先做。** 没有依赖、写入文件互不重叠的任务可以同时开始。依赖调研结果的任务要等结论通过复核后才能开始。整轮最多同时跑 4 项，图中的机器人数量表示各组的并发上限。

**任务板让各组用上同一版约定。** Worker 可以给同伴发消息，也可以随任务提交接口定义等约定。任务通过验收后，约定才生效，订阅它的 Worker 会收到更新。

**每项结论都能查到依据。** 用运行编号和任务名，可以从调研摘要找到读过的源码，从代码补丁查到验收命令、退出码和审计日志。[如何核对一项结论](docs/CODE_TEAM.md#从结论查到证据)

<details>
<summary>查看各组件的职责</summary>

| 组件 | 职责 |
| --- | --- |
| [pi 底座](docs/ARCHITECTURE.md#pi-底座) | 用 Python 实现每轮决策的生命周期、执行中转向和收尾前追加任务。对话、单次任务和编程 Worker 共用同一个循环实现 |
| `ChatAgent` 与 `AgentRuntime` | 组织本轮上下文，调用工具并接收结果。编程请求常驻 11 个正交核心工具，涉及 Git、解释器或页面预览时单调冻结工具声明，并自动加载项目约定与技能索引 |
| `ToolRegistry` | 校验工具名和参数，统一处理执行范围检查、超时和审计 |
| `Commander` | 读取目标和仓库文件索引，列出任务、依赖关系和可修改的文件 |
| `CodeTeam` | 按依赖、文件范围和空闲名额安排 Worker，优先验收已提交的结果 |
| `TeamBoard` | 用 SQLite 记录谁认领了任务、依赖哪些版本、哪些补丁已通过。中断恢复时按记录接着做 |

[架构与模块契约](docs/ARCHITECTURE.md) · [编程工具设计](docs/TOOL_STACK/TOOL_STACK.md#编程工具设计)

</details>

## 授权渗透与安全测试

Trina 将授权边界、任务级工具裁剪、统一执行出口、审计证据、固定输入/回放和评测矩阵串成一条可复核的渗透功能测试链。安全特有优化贯穿入口到结论：

- **模型无权授权。** 配置与 `ScopeGuard` 按 `full` / `restricted` 判据检查目标、参数、HTTP 和外部进程；越界目标在预检阶段 `blocked`，不进入 LLM。
- **工具按任务裁剪。** `ToolProfile` 只向当前路由注入所需工具，`browser` 只预览项目内 HTML；未命中路由的工具不进入模型 Schema。
- **执行出口统一。** HTTP 与外部进程经 `ctx.http` / `run_external` / `ctx.guard`，保留超时、限流和 SHA-256 审计链；重放只读取记录，不重新执行工具。
- **控制面与证据分离。** TSecBench 的领题和提交使用独立白名单，不继承渗透目标的 trust；评测按 `scoped_classes` 统计 `GT / FP / out_of_scope / denied / errors`。

[执行权限](docs/GUARDRAILS.md) · [工具栈与按任务裁剪](docs/TOOL_STACK/TOOL_STACK.md) · [评测](docs/EVAL.md)

## 快速开始

安装 Trina 需要 Python 3.10 或更高版本和 Git。建议先激活虚拟环境。

```bash
git clone https://github.com/YHalo-wyh/Trina.git
cd Trina
python -m pip install -e .
trina doctor
trina
```

首次启动时输入 `/model settings`，选择「添加供应商」，填写模型和连接信息。以后用 `/model` 切换模型。可以先在 Trina 自己的仓库里试一句话。

> 找到启动时绘制睡莲的代码，解释窄终端如何显示字标。给出文件和行号，先别改代码。

换项目时，进入目标仓库根目录运行 `trina`。升级用 `trina update`。

**默认执行权限为 `full`**，工具执行前不会逐项请求确认。Trina 在启动它的环境里运行命令，默认不会为项目或 Worker 创建容器。请在可信项目中使用。选用在线模型时，相关对话和代码上下文会发送给供应商。详见[模型配置](docs/MODELS.md)和[执行环境与隔离](docs/GUARDRAILS.md#编程任务的隔离范围)。

## 日常编程

只改一个函数，直接说「修复分页最后一页漏数据的问题，补一个回归测试」。Trina 会在当前工作区读代码、修改文件、运行测试。想在动手前先确认边界，用 `/plan` 加上任务描述。

输入 `/`，用方向键选一项，按一次回车就能打开。也可以直接点击。按 `Esc` 返回对话。

| 你想做什么 | 从这里开始 |
| --- | --- |
| 接着上次的工作 | `/resume` 搜历史会话，`/status` 看当前目录、分支、模型和进度 |
| 检查改了什么 | `/diff` 看未暂存的改动，`/diff --staged` 看已暂存的改动，`/repo` 管理仓库 |
| 跟进长任务 | `/tasks` 看待办，`/jobs` 看后台作业，`Alt+A` 或 `/team status` 看团队分工和验收结果 |
| 查看工具输出 | 按 `Ctrl+O` 全部展开或收起，点击标题只切换一张卡。`Ctrl+L` 查看记录，`Ctrl+Y` 复制，`Ctrl+X` 切换[显示模式](docs/CLI_UI.md#流式输出与工具窗口) |
| 了解工具 | `/tools` 搜索工具，点开查看参数、当前是否可用和调用耗时 |
| 在副本里改代码 | `/sandbox` 查看隔离范围，选择 Bubblewrap 或 Docker |
| 使用已有技能 | 把技能目录放进 `.agents/skills/`，用 `/skills` 阅读正文和参考文档 |
| 找命令或调整界面 | `/help` 按用途搜索，[`/setup`](docs/CLI_UI.md#设置面板) 调整模型、上下文、主题、底栏和通知 |

**把团队的检查清单放进仓库。** 先用 `/skills code-review` 看内置示例，点「参考文档」查看分页、异步结果等边界用例。也可以直接说「用 code-review 技能检查这次改动」。如果项目已有自己的审查流程，把标准 `SKILL.md` 放进 `.agents/skills/code-review/`，同名技能会优先使用项目版本。[技能目录和示例](docs/CLI_UI.md#复用已有技能)

## 可选的编程沙箱

想先试改代码、跑一轮测试，但保留手头的工作区，可以输入 **`/sandbox`**，用鼠标或回车选择后端。沙箱默认关闭，只对当前控制台生效。

| 操作 | 效果 |
| --- | --- |
| `/sandbox on` | 用 Linux 上的 Bubblewrap 开启。Windows 使用默认 WSL 发行版，需要安装 `bwrap` 和 `python3` |
| `/sandbox on docker` | 使用本地 Docker 引擎和已有的 `python:3.12-slim` 镜像，启动时不拉取镜像 |
| `/sandbox status` | 查看后端、项目副本位置和隔离范围 |
| `/sandbox off` | 返回本机执行，保留副本供审阅，原项目不自动合并改动 |

Git 项目复制已跟踪文件的当前内容，包括尚未提交的编辑。用文件工具保存改动。每条 `shell` 命令和每次 `/team` 验收都从副本或候选版本开始，在断网的 Linux 临时目录中执行。**命令结束后，命令创建的文件随临时目录一起丢弃。** 团队交付的补丁路径见 `/team status`。

切换会新开对话并重置团队模式。自检失败会暂停执行。模型请求、Git 管理和审计仍在宿主运行。需要隔离整个 Trina 进程时，参阅[隔离范围和环境要求](docs/GUARDRAILS.md#编程任务的隔离范围)。

## 团队协作

如果几处修改可以分别验证，用 `/team` 让 Worker 并行处理。请从已有提交、工作区干净的 Git 仓库根目录启动。团队默认只读，指定验收命令后才可以写代码。

在控制台逐行输入。把检查命令换成项目实际使用的命令，再把 `<编程目标>` 换成你的需求。

```text
/team
/team check python -m unittest discover -s tests
<编程目标>
/team status
```

### 工作流

这张图展示协作设计。沿中间一列看 `/team`，蓝色虚线表示共享状态，橙色回路表示验收反馈。当前由用户选择普通对话或团队模式，图中的轻量 Subagent 是设计分支。

[![Commander 和 Worker 的协作设计。团队按依赖分配任务，Worker 互发消息、共享进度并提交成果。验收通过后交付，未通过时反馈原因。](docs/assets/trina-workflow.png)](docs/assets/trina-workflow.svg)

1. **按依赖分工。** Commander 根据目标生成任务图，调度器把能同时开工的任务一起派发。终端下方显示最多三名正在工作的 Worker。点击其中一行，能看到它的目标、依赖、文件范围和交付。你也可以[指定任务清单](docs/CODE_TEAM.md#指定任务图)。
2. **逐项验收。** 调研结论由独立会话对照源码复核。每份补丁都在最新集成版本上运行指定的检查。验收通过后，依赖这项结果的任务才能开始。
3. **按任务重试。** 检查失败时，用 `/team status` 看反馈。等本轮结束后，用 `/team retry <任务名>` 单独重试，已通过的改动会保留。
4. **交付结果。** 调度结束后生成报告。所有任务都通过且有代码改动时，Trina 还会导出一份总补丁，供你审阅和应用。

**原分支保持不变。** Git 工作树分开文件和索引。验收脚本仍能访问启动 Trina 的用户有权访问的资源。处理不受信任的项目时，请在独立容器或虚拟机内运行整个流程。

输入 `/team off` 返回普通对话。要停止仍在运行的团队，用 `/team cancel`。

也可以直接在终端运行一次任务。加上 `--review`，让独立模型会话复核修改。把 `--check` 放在最后，后续参数都属于检查命令。

```bash
trina team run --goal "让分页函数支持迭代器并补测试" --review --check python -m unittest discover -s tests
```

[指定任务依赖、恢复中断任务和应用补丁 →](docs/CODE_TEAM.md)

## 执行与溯源

### 单次 Run 执行流程

`trina run` 每轮都要决定下一步。工具返回结果后，模型可以继续工作。模型请求结束时，Trina 会核对目标。如果还缺证据且预算允许，就把缺口交回模型。预检拒绝、预算耗尽和用户停止各自留下原因。

[![单次 Run 从初始化和预检进入模型决策，工具回执与未满足的要求返回下一轮，结束时保存状态、日志和报告。](docs/assets/trina-run.png)](docs/assets/trina-run.svg)

### 事件溯源原理

想查某次工具调用为什么失败，先按 `call_id` 找到请求和结果，再看中间有没有开始执行的记录。想从断开的地方接着看，用同一个事件流里的序号续读。重放只读取记录，不会再次执行命令。

[![工具调用的事件时间线。EventBus 把每条事件写入 SQLite，提交后通知订阅者，支持实时查看、重放和断点续读。](docs/assets/trina-events.png)](docs/assets/trina-events.svg)

[![授权测试的预检、工具校验与审计。允许的请求进入执行流程，拒绝的请求直接记入审计。编程沙箱单独开启。](docs/assets/trina-pentest-testing.png)](docs/assets/trina-pentest-testing.svg)

[单次运行的执行细节](docs/ARCHITECTURE.md#单次-run-执行流程) · [事件字段与重放命令](docs/EVENTS.md#持久化与消费确认) · [从团队结论查到证据](docs/CODE_TEAM.md#从结论查到证据)

## 本地评测

### 跨模块编程

在库存流水和日程导出两道题上，Trina 0.6.45 与 Oh My Pi 19.5.1 的单 Agent 各通过 4/4。Trina 在线团队在 0.6.45 首轮交付 0/6，升级到 0.6.46 后首轮交付 **5/6**。日程题的新增测试有一处错误，显式重试该模块后，六份补丁均通过外部验收。

[跨模块对照与失败记录](评测/2026-12-16_Trina_OMP_复杂编程/评测报告.md) · [多 Worker 复测与恢复过程](评测/2026-12-16_Trina_OMP_复杂编程/v0.6.46/复测报告.md)

### 小型单 Agent 任务

2026 年 12 月 16 日，在同一台机器上用 `deepseek-flash` 测了三道 Python 小题。只读追踪、单文件修复、双文件修改各跑两轮。耗时从进程启动计到退出，包含模型服务等待时间。

| 程序 | 任务通过 | 单次耗时中位数 | 4 次写代码合计 | 工具调用总数 |
| --- | ---: | ---: | ---: | ---: |
| Trina 0.6.44 | 6/6 | 4.73 秒 | 25.36 秒 | 14 |
| Oh My Pi 19.5.1 | 6/6 | 9.33 秒 | 40.52 秒 | 31 |

OMP 首次只读运行耗时 23.39 秒，第二次为 5.65 秒。表中保留了两次观测。这组小样本只覆盖单 Agent 任务，无法据此判断大型仓库的表现或 `/team` 的并行收益。

[完整报告](评测/2026-12-16_Trina_OMP_编程小测/评测报告.md) · [逐次数据](评测/2026-12-16_Trina_OMP_编程小测/results.csv) · [题目与测试](评测/2026-12-16_Trina_OMP_编程小测/fixtures.json) · [候选代码与复验记录](评测/2026-12-16_Trina_OMP_编程小测/evidence.json)

## 文档

| 主题 | 入口 |
| --- | --- |
| 使用 Trina | [控制台与快捷键](docs/CLI_UI.md) · [连接模型](docs/MODELS.md) · [团队协作](docs/CODE_TEAM.md) |
| 工具与执行 | [运行时工具](docs/RUNTIME_TOOLS.md) · [本地页面预览](docs/BROWSER_TOOLS.md) · [执行权限](docs/GUARDRAILS.md) |
| 架构与规约 | [编程运行时规约](规约/编程运行时.md) · [架构决策 ADR](ADR/README.md) · [行为规约总览](规约/README.md) |
| pi 底座 | [调用链与职责](docs/ARCHITECTURE.md#pi-底座) · [为什么这样设计](ADR/0061-pi-runtime-boundaries.md) · [离线验证](harness/pi-runtime.md) |
| 评价与评测 | [Trina 自身工程实践评价（A1–A5）](实践评价/README.md) · [外部平台与 OMP 横向评测](评测/README.md) · [安全靶场评测方法](docs/EVAL.md) · [实验卡与审查](review/README.md) |
| 开发与验证 | [项目级 Harness](harness/README.md) · [四任务离线复现](harness/coding-verification.md) · [本机终端截图](harness/evidence.md) · [事件与重放](docs/EVENTS.md) · [更新日志](docs/CHANGELOG/CHANGELOG.md) |
