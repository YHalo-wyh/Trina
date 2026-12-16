<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/trina-wordmark-dark.svg">
    <img src="docs/assets/trina-wordmark.png" alt="Trina" width="360">
  </picture>
</h1>

<p align="center">
  <strong>在终端里读代码、改文件、跑测试的本地 Coding Agent</strong><br>
  用 <code>/team</code> 让多个 Worker 并行开发，逐份验收补丁。
</p>

<p align="center">
  <a href="docs/CHANGELOG/CHANGELOG.md">v0.6.46</a> · Python 3.10+ · <a href="LICENSE">Apache-2.0</a>
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#团队协作">团队协作</a> ·
  <a href="#运行架构">运行架构</a> ·
  <a href="#本地评测">本地评测</a> ·
  <a href="#文档">文档</a>
</p>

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

切换项目时，在目标仓库根目录运行 `trina`。普通对话可以直接修改当前工作区。用 `/tools` 查看本轮工具，`/resume` 恢复历史会话，`/help` 查看命令。升级时在终端运行 `trina update`。

**默认执行权限为 `full`**，工具执行前不会逐项请求确认。请在可信项目中使用。Trina 在本机运行，选用在线模型时会将相关对话和代码上下文发送给供应商。详见[模型配置](docs/MODELS.md)和[执行权限](docs/GUARDRAILS.md)。

## 团队协作

如果几处修改可以分别验证，用 `/team` 让 Worker 并行处理。请从已有提交、工作区干净的 Git 仓库根目录启动。团队默认只读，指定验收命令后才可以写代码。

下面以使用 `unittest` 的 Python 仓库为例。在控制台逐行输入，将检查命令替换为项目实际使用的命令。

```text
/team
/team check python -m unittest discover -s tests
修复区间合并时丢失尾段的问题，再让分页函数支持迭代器。分别补回归测试。
/team status
```

每个 Worker 使用独立的 Git 工作树。验收者在最新集成版本上逐份应用补丁并运行检查。全部通过后，`/team status` 会给出集成提交和总补丁的位置。**原分支保持不变**，由你审阅并决定是否应用。检查命令在本机运行，工作树只隔离 Git 文件和索引。

输入 `/team off` 返回普通对话。要停止仍在运行的团队，用 `/team cancel`。

也可以直接在终端运行一次任务。加上 `--review`，让独立模型会话复核修改。把 `--check` 放在最后，后续参数都属于检查命令。

```bash
trina team run --goal "让分页函数支持迭代器并补测试" --review --check python -m unittest discover -s tests
```

[指定任务依赖、恢复中断任务和应用补丁 →](docs/CODE_TEAM.md)

## 运行架构

[![Trina 编程架构。普通对话通过工具读写当前工作区，团队通过任务板协调独立工作树，验收通过后生成集成提交和总补丁。](docs/assets/trina-architecture.png)](docs/assets/trina-architecture.png)

- **普通对话**由 `ChatAgent` 维护上下文。编程时常驻 9 个工具，支持批量读写。Git、Bash、交互内核和技能按当前请求加载。
- **并行开发**由 `CodeTeam` 按依赖和文件范围调度。默认最多同时运行 4 个任务，其中写任务最多 2 个。修改同一文件的任务依次执行。
- **共享状态**由 `TeamBoard` 保存在 SQLite 中。Worker 共享约定、定向消息和验收摘要，各自保留对话记录。只有验收通过的任务才能解锁下游。检查失败时，任务板保留反馈供重试。

[架构与模块契约](docs/ARCHITECTURE.md) · [架构图矢量源文件](docs/assets/trina-architecture.svg) · [编程工具设计](docs/TOOL_STACK/TOOL_STACK.md#编程工具设计)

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
| 开发与验证 | [开发与测试指南](harness/README.md) · [事件与重放](docs/EVENTS.md) · [行为规约](规约/README.md) · [更新日志](docs/CHANGELOG/CHANGELOG.md) |

Trina 的[运行时事件模型](trina/pi_core.py)参考了 [pi](https://github.com/badlogic/pi-mono) 的设计。项目名与五瓣睡莲取意于《艾尔登法环》中的托莉娜。首页字标和终端共用[同一套像素图案](trina/logo.py)。
