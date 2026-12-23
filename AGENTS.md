# AGENTS.md · Trina 项目约定

Trina 是本地 Coding Agent 运行时。用户提到「Agent 的行为」时，先定位发生问题的入口。交互对话看 `trina/brain/chat.py`，单次任务看 `trina/brain/agent.py`，编程 Worker 看 `trina/team_agent.py`。三个入口共用 [AgentRuntime](trina/brain/runtime.py)。

## 开始工作

- 先看 `git status --short --branch`、`git diff --stat` 和 `git diff --cached --stat`。保留已有改动，只暂存本次任务涉及的内容。
- 改代码前读[架构与模块契约](docs/ARCHITECTURE.md)。执行边界和审计改动还要读[护栏说明](docs/GUARDRAILS.md)。按[项目级 Harness 第 3 节](harness/README.md)选择相关模块、测试和架构决定。
- 先写清触发输入、实际表现、预期结果和不应发生的副作用。用最小样例复现，沿调用 ID 对照运行事件、持久化状态和界面，定位首次出现偏差的位置。
- 查资料使用 Google 或 Bing，打开原文核对。项目浏览器的资料检索沿用这两个来源。

## 必须遵守的执行边界

1. 网络请求和命令执行统一由 `trina/scope.py` 管理。使用 `ctx.http`、`run_external` 和 `ctx.guard`，不得在其他模块另建执行通道。
2. 新工具声明 `ToolSpec`、`action_level` 和参数表，子模块导出 `TOOLS: list[Tool]`。新增模块时同步 [TOOL_MODULES 与 build_registry](trina/tools/__init__.py)。检查注册表、当前路由可见性和实际发送的工具声明。所有调用由执行链统一校验、授权、审计并执行超时控制。
3. 授权范围由 `TrinaConfig.scope_prompt_block()` 从实际配置生成。不得把授权边界写进提示词。获准调整配置时修改 `configs/trina.yaml` 并记录变更，不得为通过测试放宽护栏。
4. 只有无副作用的工具可以声明 `read_only=True`。批内只读并发须满足前序依赖，写操作等待前组归并。流式预读不得越过写操作。按原调用顺序归并结果，每个调用 ID 只产生一份回执。
5. 保留报告、审计和运行状态。默认路径为 `reports/<run_id>_report.{md,html}`、`logs/<run_id>.jsonl`、`runs/<run_id>/state.json`。复盘工具事件看同一运行目录的 `events.sqlite3`。原始记录保留在本机，公开证据先按[采集清单](harness/evidence.md)脱敏。

## 按改动选择验证路径

下表列出优先检查的行为。最后一列给出 `python -m unittest -v` 后可直接使用的模块名。

| 改动 | 要验证的行为 | 定向测试 |
| --- | --- | --- |
| 调用与调度 | 读取逆序完成仍按原序回传。失败的依赖只阻止相关后继，写后读取得新值 | `tests.test_agent_runtime tests.test_parallel_tool_calls` |
| 超时与事件 | 分别触发内层命令超时和外层租约到期，均只产生一次 `timed_out`。主动取消为 `cancelled`，普通异常为 `failed`。迟到结果不得写回 | `tests.test_registry tests.test_events` |
| 终端与工具卡 | 同一调用对照实时、回放、简洁和展开视图。检查窄屏、无输出、错误和多行输入。重放不能再次执行工具 | `tests.test_console_output tests.test_markdown_view tests.test_ui_v07` |
| 模型与流式响应 | 参数分片缺失或乱序时不提前执行，重试不重复提交，切换协议后仍能配对回执 | `tests.test_llm_streaming tests.test_tool_protocol tests.test_cache_runtime` |
| 工作树与团队 | 检查文件归属、过期提交、失败后重试与独立验收，确认原分支和已有改动保持不变 | `tests.test_team tests.test_team_protocol` |

- 修改工具卡时，从 [事件投影](trina/event_view.py) 追到 [tool_card_input 与渲染器](trina/terminal.py)。Bash 显示调用方的 `params.command`，Shell 保留 `argv` 参数边界。新旧事件都要验证。输出复用 `clean_text`、现有列宽与折行函数，避免共享代码直接向全屏终端或结构化输出写调试文本。
- 修改项目约定时，核对 [context.py](trina/context.py) 实际发现的文件和注入的内容。同目录依次选用首个有效的 `AGENTS.override.md`、`AGENTS.md`、`CLAUDE.md`。重要约定放在根文件前部，细节链接到 Harness。团队 Worker 从工作树根读取，预算为 8,000 字符。

## 编码与回归

- 使用 Python 3.10+、`from __future__ import annotations`、类型注解和 dataclass。用中文写注释和 docstring。优先使用标准库与 [pyproject.toml](pyproject.toml) 声明的依赖。先查同类实现和公共函数，优先在原模块扩展。
- 修复缺陷时，先用测试触发原失败路径，再验证用户能看到的输出、错误分类、状态变化或文件内容。并发测试用事件或屏障控制次序。测试使用临时目录，结束时清理线程、子进程和临时配置。
- 护栏、审计、注册表和大脑改动必须带单元测试。护栏测试覆盖明确的拒绝路径。先跑定向测试，再运行 `python -X utf8 -m unittest discover -s tests` 做完整回归。
- 行为变化时同步[需求](需求/需求.md)、[行为规约](规约/规约.md)、[机器规则和测试引用](规约/规约.json)。设计取舍发生变化时更新相关 [ADR](ADR/README.md)。运行 `python -m scripts.verify_contract`，涉及课程材料时另跑 `python -m scripts.verify_course_pack`。结构检查与行为测试分别报告。
- 额外失败先核对解释器和依赖，再用同一环境、同一用例在修改前的版本复测。说明哪些通过、失败、跳过或未运行。缺少工具时记录实际错误。Docker 和 WSL 按环境启用，端口冲突时同步更换任务参数。

## 常用入口

下列 `python` 指项目解释器。Windows 未激活虚拟环境时可用 `.venv\Scripts\python.exe`。

- 环境自检用 `python -m trina doctor`，查看工具用 `python -m trina tools`。安装说明见[工具清单](docs/TOOL_STACK/TOOL_STACK.md)。
- 交互使用 `trina`。单次任务用 `python -m trina run --target "<target>" --goal "<goal>" --max-steps 8`，也可由 `--range` 适配器提供目标。`--goal` 不能代替目标参数。
- 用 `python -m unittest -v tests.test_agent_runtime tests.test_pi_core` 做[本地调度冒烟](harness/pi-runtime.md)。`--replay <脚本>` 回放模型响应，`--record <文件>` 录制交互。回放中的工具仍会真实执行，先核对脚本和工作目录。验收时分开检查工具回执、任务状态和 CLI 退出码，单次读取成功不足以判定整项任务成功。
- 保存项目目标用 `trina goal set "..."`。一次性定时任务用 `trina schedule add --at +10m --target "<target>" --goal "..."`。

## 远端发布

1. 区分查看、修改、发布和关闭 issue。只要求查看时保持只读。按用户授权执行提交、推送、评论和关闭操作。发布前核对未推送提交及暂存范围。
2. 发布 `main` 前分别读取 GitHub 和 Gitee 的正式标签。取两端最高的 `vX.Y.Z`，补丁号加一。
3. 同步 `pyproject.toml`、`trina/__init__.py`、README 顶部、[更新日志](docs/CHANGELOG/CHANGELOG.md) 和 `规约/规约.json` 的 `product_version`。更新日志写用户可观察的变化，关联对应 issue。用 `python -m trina --version` 和 `python -m scripts.verify_contract` 核对版本。
4. 在通过验证的提交上打正式标签，向 GitHub 和 Gitee 推送同一个 `main` 提交和标签。核对两端分支及标签解引用后的提交 SHA。pip 安装的 `trina update` 依赖正式标签。若任务包含关闭 issue，发布后逐条回读状态。
