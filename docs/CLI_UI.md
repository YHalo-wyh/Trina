# CLI 界面与交互说明

## 检查与安装更新

`trina update --check` 查询远端，不修改源码、安装包或 Git 对象库。`trina update` 检查后应用可用更新。两种安装方式都需要 Git。

启动交互界面时，Trina 会在后台检查一次正式版本。发现新版时，顶部显示版本号和更新命令，由用户决定何时安装。首选镜像查询失败时，检查会尝试另一端。

- 从 Git 源码、可编辑安装或 `scripts/dev.sh` 启动时，更新的是加载 Trina 模块的那份仓库。命令比较官方 `main` 的提交，应用时只允许快进。其他分支、分叉提交或会被覆盖的本地文件会阻止更新。
- 从 pip 安装时，命令按版本号比较官方 `vX.Y.Z` 标签。发现新版后由当前 Python 的 pip 安装标签指向的提交。Windows 通过 `trina.exe` 启动时，安装会在启动器退出后继续，并在当前终端显示结果。
- 镜像可用 `--mirror github` 或 `--mirror gitee` 指定。源码安装默认跟随识别到的官方 `origin`，其他情况默认 GitHub。

更新完成后重新启动 Trina。可用 `trina --version` 查看当前包版本，源码提交可用 `trina update --check` 查看。

## 启动与首页

```bash
python -m trina
python -m trina console --plain
```

默认首页左侧是五瓣睡莲，右侧是白色 `Trina` 字标和版本号。[终端绘制代码](../trina/logo.py)用 17 × 16 像素表示睡莲、星点和水波，用 25 × 8 像素表示字标。每个字符格用 `▀` 的前景和背景分别绘制上下两个像素。

![本机 WSLg 中运行的 Trina 0.6.47，工作目录已遮盖](assets/coding/home.png)

图形资源包括[睡莲](assets/trina.svg)、[浅色背景字标](assets/trina-wordmark.svg)和[深色背景字标](assets/trina-wordmark-dark.svg)。终端直接使用代码里的像素网格。

不读取 PNG、字体文件或附件，不使用图片协议，首页显示不需要 Pillow 或 Rich。无色模式（`--plain`、`NO_COLOR`、`TERM=dumb`、输出重定向）用 `▀▄█` 的覆盖率画出轮廓，不依赖颜色也能辨认。宽度不足时先丢右侧字标，再退化成 `TRINA` 文本。选用 Saturn 皮肤时改由 `trina/saturn_skin.py` 的 `render_logo()` 生成行星字标，见 [Saturn 皮肤](#saturn-皮肤2026-12-09)。

终端宽度至少为 47 列时显示完整字标，25 至 46 列时保留睡莲和版本号，更窄时只显示 `TRINA` 和版本号。设置 `ui.motion` 为 `reduced` 或 `none` 可关闭首页动画。

## 用键盘或鼠标打开命令

输入 `/` 或按 Ctrl+K 打开菜单。输入命令名或中文用途筛选，↑↓ 选择，PgUp / PgDn 翻页。命令索引和 `/help` 共用一份目录。正在运行任务时，菜单会优先显示此时可用的操作。

- **打开页面**　输入 `/sta`，按一次 Enter 就打开 `/status`。点击菜单里的页面名称也能打开。用 Tab 可以只补全，继续填写参数。
- **补充文字**　选中 `/btw`、`/boost` 或 `/hint` 后，光标会停在命令后面，等你填入问题或任务。点击新建会话或退出等命令也只会填入，按 Enter 才执行。
- **阅读内容**　↑↓ 或滚轮逐行查看，PgUp / PgDn 翻页，Home / End 到开头或末尾。底部的按钮可以直接点击，也可以用 ←→ 或 Tab 选择，再按 Enter 打开。Esc 返回。重定向和普通输入保留文本输出。
- **查看进度**　`/status` 展示当前目录、分支、模型、上下文和会话用量。有待办、后台作业或团队时，会列出相应的进度。点「刷新」获取新快照，点「看改动」打开 Git 差异。按 Esc 回到状态页。

### 编程沙箱

输入 `/sandbox` 打开状态页。用方向键和回车选择后端，也可以点击底部按钮。Esc 返回，不改变当前状态。普通终端和重定向输入会打印同样的说明。沙箱默认关闭，重启后仍默认关闭。

| 命令 | 行为 |
| --- | --- |
| `/sandbox on` | 在 Linux 或 Windows 默认 WSL 发行版中检查 Bubblewrap，成功后创建项目副本 |
| `/sandbox on docker` | 检查本地 Docker 和已有的 `python:3.12-slim` 镜像 |
| `/sandbox status` | 显示状态、后端和副本路径。底栏和 `/status` 也标出当前模式 |
| `/sandbox off` | 关闭隔离，打印保留的副本路径，后续命令回到本机 |

开启前先保存待处理的草稿并结束运行中的任务。切换后会新开对话，团队模式需要重新开启。文件工具保存的内容跨轮保留，每次命令和团队验收产生的临时文件只在该次执行中可用。模型请求照常使用已配置的连接。

自检失败时，先检查本机依赖再重试。若决定继续在宿主运行，需显式输入 `/sandbox off`。详细要求见[执行边界](GUARDRAILS.md#控制台中的编程沙箱)。

### 工具目录和调用

`/tools` 或 Alt+T 打开工具目录。可以搜索名称、用途和参数，也可以按来源、可见性或类别筛选。● 表示当前模型可见，○ 表示按需隐藏，! 表示当前不可用。选择一项查看完整参数、可见原因和本次会话的调用统计。点「填入命令，返回编辑」会把调用格式放回空输入框。补齐参数后按 Enter 才执行，已有的输入会保留。

```text
/tools workspace_search
/tools run workspace_search --param query=AgentRuntime
/tools --all --json
```

第一行只看参数，第二行才调用工具，第三行列出完整注册表。旧的 `/tool <名称> [选项]` 仍按原语义执行。终端脚本继续用 `trina tool` 和 `trina tools`。

### 复用已有技能

打开 `/skills code-review` 可以直接阅读[内置代码审查技能](../skills/code-review/SKILL.md)，它还带有[边界用例清单](../skills/code-review/references/checklist.md)。

已有技能可以按原样放进项目，例如 `.agents/skills/review/SKILL.md`。添加一个技能只需要一个目录和一个 Markdown 文件。

```markdown
---
name: review
description: 检查代码改动有没有覆盖边界情况
---

先读本次改动和相关测试。逐条列出缺少的用例，注明文件和行号。
检查表见 [参考文档](references/checklist.md)。
```

`/skills` 打开目录，输入关键词搜索。回车或点击名称看正文，再点「参考文档」选择文件。可直接输入 `/skills list review`、`/skills review` 或 `/skills review references/checklist.md`。原来的 `/skill` 仍可识别。

同名技能取优先级最高的一份，从高到低依次查找以下位置。

1. `TRINA_SKILL_DIRS` 指定的路径。可以指向技能集合、单个技能目录或入口文件 `SKILL.md`。Windows 用 `;` 分隔，Linux 和 macOS 用 `:` 分隔。
2. 当前目录的 `.trina/skills`、`.agents/skills`、`.claude/skills`、`.codex/skills`。
3. 用户的 `~/.trina/skills`、`~/.agents/skills`。
4. 随 Trina 安装的技能。

例如要在 PowerShell 里复用个人技能目录，在启动 Trina 之前运行 `$env:TRINA_SKILL_DIRS = "$HOME/.codex/skills"`。目录索引读取文件开头的 YAML 和参考文档名。支持 UTF-8 BOM、多行简介和附加元数据。查看技能不会执行脚本，也不会因为元数据改变工具权限。若想让模型使用它，在消息里说「用 review 技能检查当前改动」。

## 控制台设置

### 设置面板

空闲时输入 `/setup`，按回车进入。点顶部的分类或按左右键、Tab 切换。直接输入关键词可以跨分类查找。按上下键或滚轮选择项目，右边显示当前值，底部说明选中项的作用。

![Trina 设置面板，模型、界面、通知三类设置共用搜索框](assets/coding/setup.png)

| 分类 | 可以调整的内容 | 快捷入口 |
| --- | --- | --- |
| 模型 | 切换和管理供应商、设置上下文窗口、思考强度和断连重试次数 | `/setup model`、`/setup context`、`/setup reasoning` |
| 界面 | 配色、菜单图标、底栏密度、分隔符和上下文指示条 | `/setup theme`、`/setup footer` |
| 通知 | 分别控制完成提醒和错误提醒 | `/setup notify on`、`/setup error-notify off` |

点击或按 Enter 修改选中项。开关立即保存，带箭头的项目打开选择页。按 Esc 返回时保留之前的分类和搜索结果。有搜索词时，第一次 Esc 清空搜索，再按一次返回对话。

要改上下文预算，可直接选择自动、500K、1M，或点「自定义 Token 数」输入整数或带 K、M 的值。自定义输入框内按 Esc、Ctrl+C 或 Ctrl+D 只取消本次输入。返回后仍可继续选择，原窗口值保持不变。

例如 `/setup theme contrast` 切换高对比配色，`/setup footer compact` 精简底栏，`/setup icons off` 关闭命令图标。界面偏好立即生效，默认保存在 `~/.trina/ui-preferences.sqlite3`。可用 `TRINA_HOME` 切换保存目录，显式 `--config` 和 `--set` 仍可定义启动时使用的界面设置。`/theme saturn` 切换到 Saturn 皮肤，见 [Saturn 皮肤](#saturn-皮肤2026-12-09)。

Ctrl+C 进入退出清理时，先停止任务、调度器和 Subworker，并唤醒暂停/待审批任务，再在共用的 5 秒期限内等待线程。清理期间再次 Ctrl+C 跳过剩余线程等待，继续回收会话、后台进程和环境，不从 `thread.join()` 抛出中断堆栈。资源回收自身仍受各工具的关闭超时约束，不能保证任意同步调用立即结束。

任务或对话运行中，普通文本第一次按 Enter 进入草稿队列。输入框清空后再按一次 Enter，会立即发送刚排队的那条补充，模型在下一决策点读取。原任务已结束或切换时，草稿保留在 `/queue`。Bracketed paste 保留换行、引号和斜杠内容，底栏显示草稿数量。`/queue` 查看全文，`/queue send [编号]` 发送指定草稿或队首草稿，`/queue drop <编号>` 删除草稿。`/hint <文本>` 和 `!<文本>` 也可以立即补充。空闲时用队列命令发送主会话草稿会开始一轮对话。草稿保存在当前控制台进程中。

| 操作 | 输入 | 展示与行为 |
|---|---|---|
| 开始对话 | 直接输入问题 | 底部区分等待模型、思考、回复和工具执行；工具开始后显示 `↳ 第 N 步 · 读取文件` 等小字，工具结束即清除；正文与工具结果各自保留在内容区 |
| 编程状态 | `/status` | 查看当前会话和项目的快照，跳转到用量、任务、后台或差异 |
| 查看改动 | `/diff`、`/diff --staged` | 查看未暂存或已暂存的差异，可以在后面指定文件。新建且未跟踪的文件请用 `/repo` 查看 |
| 任务清单 | `/tasks` 或 `/todo` | 查看会话完整清单；复杂多步任务执行时，固定卡片实时显示进行中、待处理和阻塞项 |
| 人工补充 | 运行中输入文字并按 Enter，或用 `/hint <文本>` | Enter 留为草稿，`/hint` 在下个决策点送达 |
| 等当前答复结束再问 | 普通对话运行中输入 `/queue followup <问题>` | 当前提问正常结束后按入队顺序继续提问。Alt+Up 可撤回最后一条待发内容并编辑 |
| 历史对话 | `/resume`、`/resume list`、`/resume last`、`/resume <编号或ID>` | 搜索已保存的聊天，运行中可预览，空闲时可切换 |
| 暂停与恢复 | `/pause`、`/unpause` | 发出原有控制信号，固定底部活动行随重绘更新状态 |
| 停止 | `/stop` | 请求原有停止流程，不将“停止中”显示为“已停止” |
| 审批 | `y`、`n` | 展示工具、等级、检查项、参数和理由；交互控制台超时仍拒绝 |
| 帮助 | `/`、`/help`、`/help <命令>` | 实时索引、分组总览或单条命令的选项与示例 |

空白输入框显示当前可用的快捷操作。空闲时按 `Alt+P` 打开模型目录，`Alt+T` 打开工具控制中心。任务运行时，提示会显示入队操作，或者在刚排队的草稿可发送时显示 `Enter` 和对应编号。输入 `/` 打开命令菜单，匹配文字高亮，参数列表显示所属命令。按 `F1` 查看当前命令或选中命令的帮助，输入草稿会保留。菜单打开时，`Esc` 优先收起菜单。

主控制台使用全屏内容区和固定底部输入区，回车提交后界面继续运行，输入、索引、模型状态与会话用量不会随内容滚动。输入框横线的上下文仪表贴最左，工作目录保持最右。正常流式正文、思考和工具更新会自动尾随最新一行；鼠标滚轮或触控板、`PageUp` / `PageDown` 可上下浏览内容，`Ctrl+↑` / `Ctrl+↓` 逐行移动，`Ctrl+Home` 到最早记录，`Ctrl+End` 回到最新输出。只有主动上翻后才进入历史锁定，新输出继续追加但不抢走阅读位置；下滚到底、`Ctrl+End` 或发送新消息会恢复自动尾随。界面不常驻显示“已上翻历史”或快捷键提示。鼠标拖选后释放即可复制，底部选取完成后继续尾随；F2 切换终端原生选取。`/model` 模型目录与供应商设置关闭后会恢复同一控制台内容和输入缓冲。主控制台与选项页的 VT 转义序列等待为 50ms，多键绑定等待为 100ms；模型正文以流式增量更新，等待动画每 0.2 秒刷新。

复杂任务包含三个及以上可验证步骤时，Agent 使用注册的 `todo` 工具建立清单，并在开始、完成、阻塞或取消步骤时更新。清单状态随聊天保存，`/resume` 恢复时不调用模型。输入区上方的固定任务卡优先展示开放项，数量较多时折叠并提示 `/tasks`；完整清单保留稳定任务 ID、可选阶段和说明。任务卡与主 transcript 共用同一帧快照，不创建第二个滚动区，因此鼠标滚轮仍只控制主要历史内容。清单显示进度，不替代测试、工具结果或交付证据。[ADR-0043](../ADR/0043-session-todo-and-sticky-task-card.md)

后台终端在对话空闲时显示活跃作业数和最早作业的运行时长。状态行只读取作业元数据。窄屏优先保留执行状态，小字与任务标题按宽度省略。每帧只读取一次角色、模型、用量和 Worker 状态，供底部各区共用。

Chat 每条用户消息最多执行配置的工具动作数。动作预算刚好耗尽且尚未形成自然语言答复时，Trina 会额外发送一次不带工具定义的标准结构化请求，只根据本轮已返回观察生成阶段性结论；这次调用不允许继续执行工具。外部临时 Harness 若把模型调用次数作为硬预算，可设置通用运行标志 `hard_model_budget`，此时不增加展示性收尾。

底部使用粉紫角色徽标：左侧为当前角色和模型，右侧同一行为仪表区。仪表区优先显示 CTX / CACHE 两个矩形进度框与实测 TPS，放不下时退回浅青缓存命中率、淡紫累计 Token，宽屏再显示输入/输出及费用。横线只保留 `⎇` Git 分支、`⠿` 子 Worker 队列与右侧工作目录，不再重复上下文占用。宽度不足时按档位收起低优先级内容，不挤高内容区。缺失用量不补零；`≥` 表示部分累计，缓存后的 `*` 表示仅部分请求报告缓存。完整明细见 `/usage`。

### 底部仪表（0.6.6）

上下文与缓存改用两个等宽矩形进度框，排在模型名右侧同一行：

```
Commander · ◈ deepseek / DeepSeek V4.1 Flash   CTX [━━━━━───] 34%  CACHE [━━━━━━━─] 97%   TPS 34.2 tok/s
```

| 元素 | 规则 |
|---|---|
| 框内字形 | 已用 `━`、剩余 `─`，与方括号笔画同宽；不用 `▓/░` 实心块 |
| 颜色 | 两个框同为紫色；缓存不再用粉色，语义靠标签区分 |
| 取整 | 非零至少点亮一格；未满 100% 至少留一格空位。百分比始终显示真实值 |
| 数据来源 | `ConsoleContext.hud_variants`，由 `trina/hud.py` 从 `Snapshot` 生成 |
| 宽度档位 | 8 格框 + TPS → 6 格框 → `CTX 68% · CACHE 94% · TPS 34.2` |
| 缺失数据 | 显示 `--`，不补零、不估算 |
| TPS 口径 | 首个流事件到返回用量的时长除以 `output_tokens`；不含输入与缓存，不做趋势图 |

输入区用圆角矩形包住，框内只保留提示符 `Trina ›`，快捷键提示已移除；角色与模型行移到框外，紧贴仪表行。右侧滚动条列已移除，滚轮与 `PageUp`/`PageDown`/`Ctrl+Home`/`Ctrl+End` 保留。设计取舍见 [ADR-0047](../ADR/0047-terminal-bottom-bar-information-architecture.md)。

### 底栏配置与 Worker / Git

设计参考 [OMP 的状态栏预设](https://github.com/can1357/oh-my-pi/blob/main/packages/tui/src/status-line/presets.ts) 和分段配置；使用普通 Unicode，不依赖 Nerd Font。配置示例：

```yaml
ui:
  status_line_preset: default # compact / default / full
  status_line_separator: dot # dot / pipe / slash
  context_bar: true
  motion: full # reduced / none 关闭首页动画
```

`/setup footer compact|default|full` 保存本机默认值。CLI 也可用 `--set ui.status_line_preset=compact`，环境变量支持 `TRINA_UI_STATUS_LINE_PRESET` 等标量字段。

旧的 `binary` 角色名仅用于兼容历史会话，不再提供专用工具。

`/role` 切换当前对话角色。各角色保留独立上下文、用量和审计记录。可以用 `/role code` 切到编程，`/role commander` 回到主会话。原来的 `/worker` 仍可用。

### 多 Agent 编程

`/team` 开启团队模式。直接输入目标即可在后台启动，`/team off` 恢复普通对话并清除当前验收命令。已启动的团队会继续工作。只想执行一次时，直接输入 `/team <目标>`，模式保持不变。无需先选角色或手工创建 Worker。

```text
/team
/team check python -m unittest discover -s tests
重构日期处理并补齐边界用例
/team status
/team off
```

| 操作 | 命令 |
| --- | --- |
| 只读调研 | `/team 查找项目配置的加载顺序` |
| 一次性修改并独立复核 | `/team 给任务调度器补并发测试 --review --check python -m unittest tests.test_team.BoardTests` |
| 执行 JSON 计划 | `/team plan ../team-plan.json --check python -m unittest` |
| 查看或清除验收命令 | `/team check`、`/team check off` |
| 查看当前或指定批次 | `/team status`、`/team status <运行编号>` |
| 撤销一个任务或整批未完成任务 | `/team cancel <任务名>`、`/team cancel` |
| 补做失败任务 | `/team retry <任务名>` |
| 继续上次运行 | `/team resume <运行编号> --check python -m unittest` |

写任务在干净的 Git 项目中进行。检查命令直接在本机运行，放在命令最后。恢复或重试时使用与启动时相同的检查。任务完成后输出集成提交和补丁，保留当前分支。详见[编程协作指南](CODE_TEAM.md)。

`/tasks` 查看普通对话的待办，`/jobs` 管理后台作业，`/team status` 查看团队任务板。三者各自保留自己的状态。

### 旧命令兼容

帮助和补全只展示 `/team` 和 `/role`。原 `/teamwork`、裸 `/subworker` 和 `/subagent` 进入编程团队。已有脚本中的 `/subworker grid`、`/subworker run` 等旧操作仍交给原有 Swarm，原有检查点和模型设置只用于该入口。历史对话中的 `worker_tasks` 沿用旧会话协议，不会自动转换成 Git 工作树或编程任务板。

`/branch` 列出并选择本地分支，`/branch main` 切换，`/branch new feature/name` 创建并切换。`workspace_git` 是真实注册工具，使用当前项目和 `run_external`，Git 正常拒绝冲突时显示原错误，不使用强制覆盖。main 和其他分支使用同一组文件编辑工具；界面不在每帧启动 Git 子进程。

`trina run` 与 `trina play` 也使用相同的步骤和结果展示。一次性 `play` 入口仍按原规则同步等待输入，回车拒绝；它不显示控制台专用的审批超时承诺。

## 执行前澄清

`/plan <任务>` 启动只读澄清。模型一次提出一个问题及选项，`/plan choose` 打开选择列表，也可用 `/plan choose <编号>`。普通文字或 `/plan reply <答案>` 可填写其他答案。核对完成后展示验收标准，用 `/plan queue` 保存草稿，再用 `/queue send` 明确发送。`/plan cancel` 取消当前澄清。

`/plan split <工程任务>` 预览代码维护、文档和离线测试的分工。模型按交付物推断分支数量，给出每项的前置依赖、交付物和委派理由。Trina 校验分支 ID 和依赖关系，展示可立即并行的分支及后续依赖层。各分支只依赖其明确列出的前置项。`/plan show` 重看分工，预览仅显示在控制台。

后台终端作业或子 Worker 到达终态时，主会话显示对应任务和状态，并按 `/setup notify` 设置发出界面提醒。通知只进入操作界面。

## 历史对话（2026-11-13）

输入 `/resume` 打开粉紫色选择框，可输入标题或 ID 筛选，↑↓ 选择，Esc 返回。空闲时按 Enter 切换，任务运行中按 Enter 预览最近保存的消息。每项显示标题、最近保存时间、轮次和 ID，当前会话有圆点标识。无交互终端时显示编号列表，可再用 `/resume 2` 或 `/resume <ID>` 选择，ID 也支持唯一前缀。`/resume list` 随时列出记录，`/resume last` 选择当前会话以外最近保存的一条。

新会话先从首条有效请求提取临时标题。当前对话轮次完成并保存后，当前连接和模型通过一次独立后台请求生成正式标题，避免命名请求和主 Agent 后续回合争用同一模型入口。有效结果更新底栏和 `/resume` 列表，命名失败时保留临时标题。

聊天在消息进入、工具执行前后、轮次结束、手动压缩及关闭时自动保存。切换先验证目标记录和已有审计，成功后保存并关闭当前会话、替换显示内容，恢复事实、台账、压缩进度和累计用量。切换不发起模型请求、不执行历史动作；继续输入才开始下一轮。模型与供应商沿用当前 `/model` 选择，执行判据取当前配置。旧后台进程不会恢复，中断会话会留下明确说明。

记录保存在配置工作区下的 `chats.sqlite3`，默认源码运行对应 `runs/chats.sqlite3`。列表按当前项目目录过滤；数据库与锁文件已排除 Git。消息正文按原文保存，不额外导出供应商 Key 配置。相同对话被另一个实例打开、记录格式损坏或审计链损坏时拒绝切换，当前聊天保持。旧版本只有审计而未保存完整回复的记录无法补齐，空列表会说明原因。

`/resume` 用于历史聊天，暂停任务使用 `/unpause`。任务完成后的会话切换在同一个控制台内进行，界面保留输入区和未提交草稿。历史读取期间主界面可用。内容区显示缓冲为 250000 字符，完整历史保存在数据库中，`/history N` 可按条数核对摘要。

## 固定底栏与过程排版

内容区区分三类信息：用户输入以「你」标识；工具结果显示在各自的窗口内，Shell 卡片把命令放在 `Output` 线上方，把输出放在下方，分隔线直接连接两侧边框；普通说明与最终回答直接排版，支持段落、列表和代码块。正式输出先清除终端控制字符，再进行 Markdown 排版，关闭终端超链接。要查看当前项目和任务进度，打开 `/status`。

输入区上方保留一行低亮度活动状态。请求发出时显示「请求模型」，收到响应头后显示「等待输出」；只有实际收到推理增量才显示星形「思考中」，正文增量到达后显示「正在回复」。等待超过 15 秒时显示「等待供应商响应」与耗时。工具准备与处理、整理结果、等待重试、等待审批、暂停和停止分别显示对应状态。空闲时停止变化。供应商实际返回的推理字段以低亮度「◌ 思考中 / ◇ 思考」独立块流式展示，正文和工具结果各用自己的块；不从输出推测或编造未返回的思考。工具动作中的简短说明仍标为「思考摘要」。仅返回推理字段、没有正式输出的模型响应按失败处理，其已返回用量仍被统计。

模型错误在内容区直接回显 HTTP 状态、供应商错误码和已脱敏详情。401/403、402 及明确的余额/额度不足停止重试；429 限流与 `insufficient_quota` 分开处理。可恢复错误在退避前显示本次错误和重试次数。错误正文只限量读取一次，正文迟迟不到时约一秒后按已收到的 HTTP 状态返回；SSE 错误和终止事件不等待服务器关闭连接。正常 HTTP EOF 会交付已经完整解析的正文，显式 incomplete、传输截断和未闭合工具参数仍按失败处理。同一后端复用可复用的 HTTP 连接，`/context` 显示连接握手、响应头和首段模型输出用时。没有收到错误时，等待时间本身不作为 403 或欠费的证据。

交互对话在收到响应头前断连时默认重连 10 次。可在 `/setup retries` 选择档位，或通过 `llm.connection_retries` 设置次数，设为 0 可关闭。退避基准逐步从 0.5 秒增至 8 秒，每次等待取基准的 75%–100%。界面显示重试进度，按 Esc 或 Ctrl+C 可取消退避并停止本轮。

底部只在供应商实际报告字段时显示累计会话 Token、输入 / 输出、缓存命中率、缓存读写和费用。横线上的上下文百分比是最近一次主请求的当前输入量（聊天在发请求前使用同一估算器即时刷新）除以当前模型窗口，和累计 Token 明确分开。窄窗口按宽度折行；没有调用或没有任何可用字段时，用量窗口高度为零。缺失字段直接省略，不显示零值或「未提供」。只有部分调用返回用量时，Token 与费用合计使用 `≥`，缓存比例标记「部分」。`/usage` 查看未缩写的详细统计；完全没有数据时显示简短空状态。

本会话从控制台启动或最近一次 `/new` / `/clear` 开始累计。切换模型或供应商继续累计，重新建会话后归零；`/resume` 恢复所选聊天保存的累计用量与缺失字段计数，不复用后端历史账本。模型验证表单使用独立后端，不计入对话用量。任务报告和审计继续按各自运行工件保存。

缓存命中率按已报告缓存字段的请求计算：累计缓存读取 Token ÷ 这些请求的累计总输入 Token。OpenAI 兼容与 Responses 的输入总量包含缓存部分，缓存读写作为子集保留；Anthropic 的普通输入、缓存读和缓存写相加后得到总输入。缓存 Token 不再次加入会话总量，零分母不生成百分比。协议字段依据见 [OpenAI 缓存文档](https://developers.openai.com/api/docs/guides/prompt-caching)和 [Anthropic 缓存用量说明](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#tracking-cache-performance)。

## 模型选择与设置

`/model`、`/models` 或 `Alt+P` 打开模型目录。宽屏左侧列出连接、模型数及未连接的供应商，右侧显示模型列表。窄屏按方向键在两个列表之间切换。`●` 标记当前使用的模型，`▸` 标记焦点；F1 查看按键说明。目录在后台从已配置的供应商读取，F5 刷新。空搜索时用 ←→ 切换分栏，Tab / Shift+Tab 切换连接，Alt+←/→ 切换筛选，↑↓ 预览模型详情，Enter 应用，Esc 返回。按 `F2` 或输入 `/model settings` 进入供应商管理，可在表单里编辑名称、地址、Key、模型与备注。Key 默认遮挡，表单内可显隐，并有连通测试和模型验证按钮。Tab 切换字段，Ctrl+S 保存，Esc 取消。完整行为见 [模型管理](MODELS.md)。

## 输入与显示边界

带 `/` 的命令如果引号未闭合，显示具体错误并保留在命令入口，不发给模型。未知命令显示相近命令提示；自然语言仍按原有聊天路径处理。

`quit` 与 `/quit` 使用同一退出流程。任务运行中第一次输入提醒先停止，第二次输入退出并进入既有清理流程。清理仍受当前线程和工具取消机制的限制。

模型文本、目标和工具摘要作为字面量显示；类似 `[bold red]` 的字符串不会变成终端样式。卡片去掉外部 ANSI 控制序列及方向控制字符，避免响应文本清屏、改窗口标题或伪造显示方向。审批卡片对常见敏感字段做显示脱敏，实际执行参数不由展示层改写；自由文本中的敏感内容不属于字段脱敏的完整保证。

## 独立监视与日志

### 离线性能报告

```text
trina report rebuild --state runs/<swarm-id>/swarm.json
```

同目录有 `commander-performance.json` 时，报告会显示模型请求、工具和 Worker 的样本数、累计耗时、单次 p50 和 p95。平均 Worker 并发按已记录的 Worker 累计耗时除以 Commander 总耗时估算。累计耗时包含并行期间的重叠时间。

## 项目 Goal 与定时启动

`/goal set <文本>` 保存当前项目目标，`/goal show` 查看，`/goal clear` 清除。也可以直接输入 `/goal <文本>`。运行中的任务在下一个决策点读取新目标。

`/schedule add --at +10m --target 127.0.0.1` 创建一次性任务；`/schedule list` 查看，`/schedule cancel <ID>` 取消尚未启动的任务。`scheduled` 和 `schedualed` 是同一命令的别名。控制台打开时，调度器等当前任务空闲后启动；需要关闭控制台后继续等待时，在另一个终端运行 `trina schedule run`。崩溃时已经处于 running 的任务标记为 interrupted，不自动重放。

窗口改变宽度时，内容区已经显示的首页、结果卡片和过程文本会按新宽度重新排版；底部输入、命令索引、状态和用量保持固定。历史很长时按字符上限删除最早内容，同宽度新增输出只解析新增块。

```bash
python -m trina watch --once
python -m trina watch <run_id>
```

交互终端中的 `watch` 按间隔刷新；输出到文件或管道时只输出一份快照并结束，不发送清屏字符。这使日志和自动化采集能够读取普通文本。需要持续采样时由调用方定时执行 `watch --once`。

## 实现与验收

- [terminal.py](../trina/terminal.py)：卡片、消息、首页、步骤和审批渲染，以及显示宽度和颜色判断。
- [interactive.py](../trina/interactive.py)：输入分发、当前任务选择、回复和状态展示。
- [console_panels.py](../trina/console_panels.py) 提供全屏阅读与页面导航。[交互回归](../tests/test_console_panels.py) 覆盖鼠标、键盘和纯文本输出。
- [test_terminal_ui.py](../tests/test_terminal_ui.py)：覆盖 20/40/64/88/120 列窗口、颜色与纯文本、缺少 rich、控制字符、步骤统计、台账隔离、审批超时、命令错误及重定向监视。

执行验证：

```bash
python -m unittest discover -s tests -p test_terminal_ui.py -v
python -m unittest discover -s tests
python -m scripts.verify_course_pack
```

[本轮测试与启动记录](../evidence/20261028-cli-ui/README.md)保存实际输出。多 Agent 与黑板的研究判断见 [ADR-0017 的 2026-10-28 复核](../ADR/0017-specialist-consultation-without-blackboard.md)。

## 流式输出与工具窗口（2026-11-13）

增强终端把正文增量更新到同一内容块，普通说明和最终回答直接以 Markdown 排版。工具调用按 `call_id` 原位更新。卡片顶部显示工具名、状态、耗时和退出码，正文依次显示命令或参数、输出、stderr 和错误详情。空区块省略，同一条错误只显示一次。后台作业使用独立调用 ID，启动工具返回后仍可更新其输出窗口。

长输出在卡片里保留开头和末尾，并提示中间内容已折叠。卡片优先指向已有工件，也可用 `trina events <事件库路径> --json` 查看运行事件里保存的输出。

Chat Agent 优先通过标准 API 的 `tools` / `tool_calls` 调用工具，并严格保存 assistant-tool 配对；JSON/DSML 只作为兼容回退。网关把 `<|DSML|...>` 扩成 `< | | DSML | | ...>` 时也会先规范化后解析，不作为正文展示。普通代码围栏和代码内的字典不会阻塞正文到结束。模型增量按最多约 30 帧/秒合并提交，首个增量立即提交，空闲尾部定时刷新，结束和异常前强制刷新；工具窗口只在真实显示帧排版最新数据。已提交的同进程事件直接投递，历史缺口仍回到 SQLite 重放，FULL 持久化保持。网络中断或协议未完整结束时撤回未完成正文并显示错误。输出重定向与非 TTY 入口保留一次完整答复、思考记录和已结束的工具窗口。滚动与输入草稿保持。

实时显示与历史恢复共用 `EventTranscript`。`python -m trina events runs/<run-id>/events.sqlite3` 可以重放，`--follow --after N` 接续事件，`--consumer inspector --json` 保存命名消费者进度；查看事件不会执行历史工具。协议与恢复边界见[统一运行事件](EVENTS.md)。验收入口为 `tests/test_events.py` 和 `tests/test_llm_streaming.py`，检查原位更新、重放一致、去重和草稿保留。

## 低延迟滚动与复制（2026-11-12）

主会话和 Worker 面板按视口的实际高度绘制滚动条。长历史中的滑块在空间允许时至少有三行高，并随窗口增高而加长。拖动保留抓取位置，指针移出轨道后仍可继续操作。每帧只提交最新拖动位置和合并后的滚轮位移，沿用界面原有的重绘间隔。后台追加输出时保留拖动开始时的滑块比例。主会话在 VT 终端上复用重叠行，将行搬运、滑块更新和差分补画写入同一帧。跳跃整屏、窗口缩放、选区或通知覆盖时回退到普通差分。

会话视口按块缓存排版与物理行，滚动时直接索引缓存。流式正文先合并增量，实际绘制时只更新正在变化的块，显示调度间隔为 1/120 秒；模型事件合并仍约 30Hz，两者分别控制。该间隔属于调度上限，实际帧率由负载和终端决定。稳定历史只在窗口宽度变化后重排。鼠标拖选文本后释放即可复制，尾字符、组合字符和所选空格都会保留。选区存在时 Ctrl+C 再次复制，Esc 清除选区，输入草稿仍可继续编辑。

普通会话收到长回复时先逐段显示正文并复用已换行的内容。终稿在后台应用 Markdown 排版，排版期间可以看最新内容、滚动和继续输入。旧版快速问答保存的文本对话仍可通过 `/resume` 接着聊。

连续滚轮刻度在一个绘制间隔内按方向和边界合并。模型连接在 TLS 阶段提前关闭时，界面保留已经显示的正文并标记为不完整。可在 `/model` 的供应商页面检测连接，检测只访问配置地址，在 TLS 提前关闭时复测一次。

2026-11-13 对照 Oh My Pi 的显式历史/可变视口和差分终端原则后，Trina 不再把已经按宽度排好的缓存行交给 `prompt_toolkit` 二次折行。支持 VT 滚动区域的终端会先用 SU/SD 搬运仍可复用的可见行，并同步差分渲染器的旧屏，下一帧只补新露出的行；不支持该能力、首次绘制、跨越整屏或旧式 Win32 Console 自动使用原有完整差分。最早位置按“总行数－视口高度”封顶，到达边界后不再产生无画面变化的重绘。

F2 可暂时关闭鼠标接管，使用终端自带的选取与复制，再按 F2 恢复应用滚轮。Windows 使用系统 Unicode 剪贴板；远程或其他终端使用 OSC 52，终端需允许该协议。应用内部仍保留选中文本。

后台程序通过 `terminal_start` 启动，返回 job_id；`terminal_status` 可读取状态、输出和退出码，也可最多等待 10 秒；`terminal_stop` 取消作业。主任务空闲而后台仍在运行时，活动栏显示运行项数。新建会话或退出时回收作业；Swarm Worker 在本项任务结束时回收，作业不迁移到下一题。

拿到 job_id 后，Agent 可以继续读文件、分析已有证据、调用独立工具或派发 Worker；依赖该输出的步骤要等真实结果。本轮同步调用结束后，模型才会进行下一次决策。同批的部分只读调用可以并发执行，回执按提交顺序排列。有其他工作时避免忙轮询，依赖结果时再查询或有界等待；收尾前检查终态、退出码和证据。

前台编码任务优先使用 `bash` 直接执行 shell 命令（POSIX 优先 PTY，Windows 走已安装的 bash）；需要严格 argv 且不经 shell 时继续用 `shell`。代码检索使用 `workspace_search`，优先执行真实 ripgrep 并在缺失时有界降级。文件操作使用 `read`、`write` 和 `edit`。它们均注册在 `ToolRegistry`：命令经 `run_external`，文件路径经工作区检查，写入采用原子替换，精确编辑匹配失败时不修改原文件。该组工具由通用 Worker 始终获得，不会因只选择 Web 或 Binary 能力而丢失命令行写代码能力。

工具清单和界面显示 `read`、`write`、`edit`、`bash`、`shell`，工具执行失败显示 `Error`。旧会话和调用仍可使用 `workspace_read`、`workspace_write`、`workspace_edit`、`terminal_exec`，权限规则和审计沿用原标识。

`/repo` 提供仓库状态、Diff、历史、暂存、提交和显式远端同步；`/branch` 管理本地分支，`/worktree` 管理独立工作目录。创建 worktree 后当前会话不自动换目录，文件操作传绝对路径，命令使用 `shell.working_directory`。`/setup theme` 切换配色。`ui.completion_notify` 默认开启：Agent 一轮或后台任务完成后，主界面右上短时显示通知；Kitty、WezTerm、iTerm2、Ghostty 和 Warp 等支持通知协议的终端同时收到 OSC 99/9，其他终端回退 BEL。重定向输出保持纯净，`/setup notify on|off` 可切换通知。

这些工具属于当前持久 Agent 会话；单次 `trina tool terminal_*` 不持有作业，不用于跨命令启动和查询后台程序。

模型读取的 Agent 状态栏和屏幕底栏分别工作。模型状态栏由 `trina/runtime_status.py` 在每次请求末尾追加，内容来自实际任务状态；不会把这些字段重复附在正式答复卡片下面。

本次实际运行与复现脚本见 [会话视口与状态栏验证](../evidence/20261112-viewport-statusbar/README.md)。

## 终端输出热路径（2026-11-16）

正式正文由 CommonMark 解析器生成块与行内 token，再直接转换成 prompt_toolkit 样式片段。增强终端跳过 Rich 排版→ANSI→逐字符解析的往返；非全屏输出从同一片段生成 ANSI 并按显示单元折行。标题、嵌套列表/强调、引用、链接、表格、围栏代码与缩进代码保留。表格采用带分隔符的紧凑行，不模拟浏览器排版。

Python/JSON 等无跨行状态的常规代码行使用有界高亮缓存；检测到多行字符串或续行时，以及其他语言，按完整代码块处理。未闭合围栏仍实时显示，最终关闭不会重复输出正文。工具卡片采用直接片段排版，输入使用主题色，输出按字面量显示。较早活动块变化不会重新排版后面的稳定块。仅在重叠可见行完全一致时，尾随追加可使用终端滚动区域搬运行。

模型提交阶段性总结时，界面会显示正式总结，并标明这是模型收尾。确实达到动作次数或决策轮数上限时，界面单独显示触发的计数。

`motion=none/reduced` 关闭空闲周期重绘，输出与键盘事件仍触发更新；`full` 保留首页与活动动画的周期刷新。主界面挂起后屏蔽迟到的读键通知，弹窗独占同一输入流；嵌套模型、供应商和 Worker 面板复用主 UI 循环，返回后恢复原有草稿。测试入口为 `tests/test_markdown_view.py`、`tests/test_transcript.py`、`tests/test_console_session.py` 与 `tests/test_stream_latency.py`。同机数据和适用边界见[优化评测](../评测/20261115-omp-output-benchmark/optimization/README.md)。

## 上下文与缓存

`/context` 查看当前输入估算、预算、继承检查点次数、前缀变化和实际未命中输入。`/compact` 在空闲聊天中保存完整历史并创建继承检查点，运行任务在请求边界自动处理。缓存命中率继续只使用供应商报告，不把本地字节当作 Token。供应商策略、压缩保护及验证边界见 [缓存感知运行时](CACHE_RUNTIME.md)。

## Saturn 皮肤（2026-12-09）

`trina/saturn_skin.py` 参照 [Saturn](https://github.com/Saturn-Universe/Saturn) 的 TUI 视觉语汇，重做首页字标、主题配色与底栏仪表；原有布局预算、分档规则和状态判据不变，皮肤只在同一套字符位置上换形状与颜色。

启用方式：`/theme saturn`、`/setup theme saturn` 或 `ui.output_palette: saturn`（`amber`、`gold` 为别名，配置校验同样接受）。

| Saturn 元素 | Trina 落地 |
|---|---|
| 盲文点阵行星，环面按遮挡分前后 | `render_logo()` 十行三十列行星，帧号只改变自转相位 |
| 五行块状字标与副标题 | `TRINA` 同款块字体，按列金到浅金渐变，副标题走星环青 |
| `ORBITAL TELEMETRY` 金色大写分区 | `section_header()` / `rule()` / `field()` |
| `╭─ Saturn ─╮` 与 `│ ◎ > … │` | `composer_top()` / `composer_row()` / `composer_bottom()`，宽度严格等于入参 |
| `CTX ░░░░░░░░ 42%` | `context_telemetry()`，同时接进 `ConsoleContext.rail()` |
| `◎ main`、`▸└─ ⠋ reviewer` | `satellite_rows()`、`spinner_for()`、`ROOT_GLYPH` / `TREE_GLYPH` |
| `#f0c674` / `#22d3ee` / `#1e293b` | `theme_palette()` 与 `output_palette()`，被 `ui_theme` 和 `output_styles` 直接引用，避免两处色值漂移 |

两处刻意与参考实现不同：仪表用 `▓/░` 同时区分已用与未用，不靠颜色单独承载状态，`--plain` 与 ASCII 主题下仍可读；窄窗口继续沿用原有三档字标，不为皮肤新增行数。模块只返回字符，`colored=False` 时不含 SGR，字符布局与彩色时逐列一致。

回归见 `tests/test_saturn_skin.py`，字符预览见[证据](../evidence/20261209-saturn-skin/preview.txt)。
