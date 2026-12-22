# 多 Worker 编程协作

在有初始提交且工作区干净的 Git 仓库根目录执行。请把计划、回放脚本和临时配置放在仓库外或已忽略的目录中。命令会拒绝未提交的修改和未忽略的新文件。

## 控制台

需要隔离验收命令时，在开启团队前输入 `/sandbox on`。Windows 使用默认 WSL 发行版，Linux 直接使用 Bubblewrap。也可选 `/sandbox on docker`。沙箱使用新建的 Git 基线，原项目中已跟踪文件的当前修改会进入基线。请在副本仍干净时启动团队，计划文件也要在副本内。

示例顺序为 `/sandbox on` → `/team` → `/team check python3 -B -m unittest` → 输入目标。每次验收单独复制候选版本，在断网的 Linux 环境中执行。验收回执的 `sandbox` 字段记录后端。用 `/team status` 记下总补丁路径，再用 `/sandbox off` 返回本机。任务板和会话按副本分开，重开沙箱会得到新的副本，不能直接续跑旧团队。

输入 `/team` 开启团队模式，下一条普通消息直接作为编程目标启动。只想执行一次时用 `/team <目标>`。默认只读。用 `/team check python -m unittest` 设置本次会话的检查，也可用 `/team <目标> --check python -m unittest` 仅为本次执行指定检查。普通消息中的 `--check` 只作为目标文字传递。

`/team status` 显示当前进度和交付物。`/team off` 退出团队模式并清除验收设置，正在运行的任务继续执行。用 `/team cancel` 取消未完成的任务。控制台每次运行一个团队，团队内部可以并行处理多个任务。任务之间共享同一轮的约定和验收摘要。下一次运行有自己的基线，若要接着修改上一个团队的成果，请先审阅、应用并提交补丁。

更多命令见[控制台说明](CLI_UI.md#多-agent-编程)。工具取舍、资料来源和可见范围见[编程工具设计](TOOL_STACK/TOOL_STACK.md#编程工具设计)。

## 从目标启动

```bash
trina team run --goal "找到 Trina 限制 Worker 并发数的代码，给出文件和行号"
trina team run --goal "给任务调度器补一组并发上限测试并更新控制台文档" --review --check python -m unittest tests.test_team.BoardTests
```

Commander 依据目标和基线文件索引的前 1200 项生成计划。省略 `--check` 时只允许调研。写任务必须提供一条检查命令，`--check` 后面的所有参数都会传给该命令。选择能验证整个集成版本的检查，每份补丁都要单独通过它。彼此依赖且无法独立通过检查的修改应放在同一个任务里。

工作树隔离 Git 文件和索引。检查在启动 Trina 的环境中运行，拥有该进程可用的系统权限。只在信任项目及其检查脚本时运行。Worker 没有终端或递归委派工具。文件操作经过工具注册表，Git 与检查命令经过 `run_external`、护栏和审计。受限配置拒绝创建工作树时，本次任务会停止并保留原因。详见[编程任务的隔离范围](GUARDRAILS.md#编程任务的隔离范围)。

## 指定任务图

[![Commander、CodeTeam 和三组 Worker 从拆解任务到逐项验收，共用一张 TeamBoard。](assets/trina-architecture.png)](assets/trina-architecture.svg)

以 Trina 自己的调度器为例。先让 `inspect` 查清并发上限，验收通过后，`tests` 补测试，`docs` 更新说明。后两项修改不同文件，可以并行。它们订阅同一条 `worker-limits` 约定，各自提交补丁，逐份验收。

在 Trina 仓库根目录运行。把下面的数组保存到仓库外的 `../team-plan.json`。

```json
[
  {
    "id": "inspect",
    "kind": "explore",
    "goal": "从 trina/team_plan.py 和 trina/team_board.py 查清总并发和各角色的上限。列出文件和行号，用 memory 提议 worker-limits 约定。"
  },
  {
    "id": "tests",
    "goal": "根据 worker-limits 在 BoardTests 中补测试，验证有空闲名额时第四项调研仍须等待。",
    "needs": ["inspect"],
    "watch": ["worker-limits"],
    "files": ["tests/test_team.py"]
  },
  {
    "id": "docs",
    "goal": "根据 worker-limits 在多 Agent 编程一节说明整轮与各角色的并发上限。",
    "needs": ["inspect"],
    "watch": ["worker-limits"],
    "files": ["docs/CLI_UI.md"]
  }
]
```

```bash
trina team run --plan ../team-plan.json --workers 4 --review --check python -m unittest tests.test_team.BoardTests
```

每个计划接受 1 至 64 项任务。`id` 使用英文字母、数字、下划线或连字符。`kind` 默认为 `write`，只读调研使用 `explore` 并省略 `files`。写任务必须列出可新建或编辑的 UTF-8 文件，用相对路径和正斜杠。当前文件工具支持读取、精确替换和整文件写入。任务不能通过符号链接访问文件。

`needs` 是必须通过验收的前置任务。`watch` 订阅本次运行的共享约定，不决定执行顺序。约定缺失时版本为 0。Worker 提交新值时必须携带读取的版本，约定随任务验收一起生效。其他订阅者收到更新消息。定向消息支持逐条确认，消息内容不能直接改变任务状态。

## Worker 如何调用工具

默认的 `llm.tool_protocol: auto` 会在后端支持时使用原生工具调用。每个 Worker 只拿到自己角色的工具定义。模型一次可以请求多个操作，执行结果按调用 ID 逐一返回。需要前一个操作成功时，`_depends_on` 指向同一批次中的前序编号，从 1 开始。结束任务的 `finish` 必须单独调用。写任务仍需提交实际补丁，只读任务必须有源码读取记录。

不支持原生工具的后端可用 `llm.tool_protocol: json`。在自动模式下，若供应商在执行第一个动作前明确拒绝工具协议，且开启了 `tool_protocol_fallback`，当前会话改用单个 JSON 对象。执行过动作后不会切换协议重放历史。旧的离线脚本仍可用文本动作。

## 调度和验收

调度器在一次数据库事务里分配本轮空闲名额。比如两个 Worker 分别修改解析器和界面，第三个只读检查文档，三项可以一起开始。另一项也要写解析器时，必须等前一份补丁验收或退回。任一 Worker 结束，调度器就重新检查可以开工的任务。

按 `Alt+A` 查看整批任务，或点击终端下方的 Worker 查看一项。当前工具名来自这次认领对应的执行事件。Worker 退出后，任务板保留验收状态、输出摘要和反馈。终端结束通知会缩短长段落，`/team status` 可以查看保存在任务板上的全文。

| 模式 | 选择条件 |
| --- | --- |
| `single` | 一个写任务 |
| `explore` | 全部为只读任务 |
| `parallel` | 多个写任务相互独立，文件范围无交集 |
| `team` | 混合角色、存在前置依赖或文件重叠 |

默认总并发为 4。无文件重叠的写任务与只读调研任务并发上限均与总并发一致（最多 4 个），验收任务保持单并发（1）串行推进集成基线，整体受 `--workers`（1 到 4）限制。调度器优先处理已提交的产物，其次处理下游最长路径权重较高的就绪任务。`weight` 可设为 1 到 10，默认 1。同一文件的写任务串行执行，直到前一份产物完成验收或退回。以 `--goal` 启动时，原始完整目标同时作为 `project_goal` 透传给每个 Worker，确保分工后仍严格遵循原始契约细节。

1. Worker 从认领时的集成提交创建独立工作树。写任务生成补丁并记录摘要。只读任务要有成功的源码读取记录。
2. 验收者检查基线变动。若其他任务改过这份产物读取或声明写入的文件，任务进入 `changes_requested`。上下文中的 `parallel_files` 列出同伴正在处理的文件，帮助 Worker 判断是否需要读取旧版本。
3. 验收者在最新集成提交上应用补丁，检查差异，创建候选提交并运行用户指定的命令。检查需要返回 0，且不能改变候选提交或跟踪文件。
4. `--review` 让独立模型会话复核写任务。只读调研始终独立复核。只有 `accepted` 会解锁下游。汇报部分完成、检查失败和过期结果都无法通过验收。

## 查看与恢复

启动后终端显示 `team-...` 编号。将下列占位符替换为实际编号和任务名。恢复写任务时重新提供原检查命令及参数。

```bash
trina team status <run_id>
trina team status <run_id> --after 12
trina team cancel <run_id> <task_id>
trina team resume <run_id> --check python -m unittest tests.test_team.BoardTests
trina team resume <run_id> --retry tests --check python -m unittest tests.test_team.BoardTests
```

租约持续 90 秒，每 30 秒续租。进程中断后，恢复命令会等待尚有效的租约。过期的执行任务从新工作树重新开始，过期的验收任务重用已提交的补丁。取消会立即撤销提交资格，已经发出的模型请求或检查可能继续运行至返回或超时。

**基线冲突有一次自动重做机会。** 写任务第一次提交时，如果集成版本已向前推进且验收发现版本冲突，调度器等其他可执行工作结束后再分配新租约。Worker 从最新集成提交重新生成补丁，仍须完整验收。任务事件中会出现 `retry_stale`，原补丁不会自动合入。

其他情况下，运行结束后仍为 `failed`、`changes_requested` 或 `cancelled` 的任务需显式 `--retry`，可以重复指定多个任务。下游任务在等待返工时标记为 `blocked`。先查看任务的 `feedback`。若检查命令执行失败，`last_failure` 会保留候选提交、退出码、输出末尾和审计路径。重试会带上上次反馈，从当前已验收提交重新工作。若项目 HEAD 已改变，请从新基线重新创建计划。

## 从结论查到证据

运行中用 `trina team status <run_id>` 查看任务板。调度结束后，打开 `runs/<run_id>/state.json`，在 `tasks` 中按 `id` 找到对应任务。下表中的字段都相对于这条任务记录。

| 要核实的问题 | 去哪里看 |
| --- | --- |
| 结论依据哪些文件 | `result.summary` 是任务摘要，`result.reads` 列出实际读取的文件，`result.audit` 指向执行日志 |
| 依赖谁的结果 | `needs` 列出前置任务，`deps` 记录认领时的前置任务修订号 |
| 采用哪一版约定 | `result.versions` 记录读到的版本。找到提出约定的任务，核对它的 `result.proposals` 和验收状态 |
| 哪份补丁通过了检查 | `result.patch` 指向补丁，`result.patch_sha256` 和 `receipt.patch_sha256` 应一致 |
| 验收结果如何 | 写任务的 `receipt.check` 和 `receipt.exit_code` 给出检查命令与退出码。模型复核结果见 `receipt.approved`，验收日志见 `receipt.audit` |
| 上次为什么失败 | `feedback` 给出退回原因。有失败回执时，`last_failure` 保留上一次的记录 |

## 使用交付物

运行结果以 JSON 输出。返回码 0 表示全部验收通过，1 表示仍有未通过任务，2 表示参数或启动错误。`base` 是原始提交，`head` 是最后通过验收的集成提交。写计划全部通过后，`patch` 指向总补丁。原分支不会自动合并。可先查看变更，再根据需要应用补丁。

```bash
git diff <base> <head>
git apply --check <patch>
git apply <patch>
```

- `runs/teams/<项目标识>/board.sqlite3` 保存任务与事件。每次运行单独维护集成版本。
- `runs/<run_id>/state.json` 和 `reports/<run_id>_report.{md,html}` 保存调度结束时的状态与验收记录。运行中以 `team status` 为准。
- `logs/` 中的主控、Worker 和验收审计文件独立记录。失败补丁保留在该次执行的目录中。清理使用非强制的 Git 操作，未能清理的工作树路径见审计事件 `team.worktree_retained`。
- `metrics` 给出总耗时、通过数、返工、冲突、依赖任务通过率和模型调用次数。供应商没有完整上报时，成本与缓存命中率为 `null`。

离线验证可运行 `python -m unittest -v tests.test_team tests.test_team_protocol`。测试使用临时 Git 仓库和模型回放。各会话独立加载 `--replay` 文件，可以按输入中的任务 id 和角色匹配响应。
