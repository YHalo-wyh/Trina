# 运行截图和公开证据

核对日期为 2026-12-16。基线是 0.6.46 本地工作区与 0.6.47 设置修订版。以下六张图来自 Trina 的实际终端输出。每条图注给出输入、可以从图上确认的结果，以及仍要由测试确定的行为。

## 1. 编程状态

![空会话中的编程状态，工作目录已遮盖](../docs/assets/coding/status.png)

执行 `/status`。临时仓库分支为 main，当前是新对话，底部提供刷新、看改动、任务、后台、用量和上下文。模型名称是默认配置显示值。是否新建聊天对象由 `ConsolePanelTests.test_status_stays_local_and_only_describes_coding` 检查。

### 分类设置

![按分类浏览设置，右侧显示当前值](../docs/assets/coding/setup.png)

执行 `/setup`。截图使用本地默认配置和 82 列、14 行终端，未加载个人连接。模型栏中的值仅用于展示。连续取消和回到主编辑器由 `test_setup_cancel_context_returns_through_shared_loop_without_saving` 验证。

## 2. 工具详情

![read 工具详情，只有填入命令的按钮](../docs/assets/coding/tools.png)

执行 `/tools read`。可见公开名、内部标识、来源和参数，底部按钮为“填入命令，返回编辑”。`test_tools_detail_never_executes_and_run_uses_existing_handler` 验证查看不会调用处理器，`test_tool_draft_only_fills_an_empty_input_and_never_executes` 验证非空草稿不被覆盖。

## 3. 标准技能

![code-review 的真实 SKILL.md 正文及参考文档入口](../docs/assets/coding/skills.png)

执行 `/skills code-review`。标题标出来源 builtin，正文来自[内置技能](../skills/code-review/SKILL.md)，参考文档按钮显示 1 项。用 `tests.test_skills` 验证项目同名覆盖、可选头部、越界拒绝和读取上限。

## 4. 同一次运行的失败与恢复

![检查命令实际退出 1，两个后续任务阻塞](../docs/assets/coding/retry.png)

首次执行 `/team status` 时显示 1/4。验收日志出现 `FAIL: expected 1`，调研结果已保留。此时不能把两个 blocked 当作两次独立执行失败。

![重试 core 后四个任务都已通过，路径、运行编号和提交摘要均已遮盖](../docs/assets/coding/accepted.png)

同一轮指定重试 `core` 后再次读取 `/team status`。任务板显示 4/4、集成提交和补丁位置。通过数与任务状态可以从图上读取。是否沿用了同一轮、重试几次、基线是否保留要从原始状态复核。

## 5. 采集与复现边界

| 环节 | 本次实际做法 | 能证明的内容 |
| --- | --- | --- |
| 输入 | [团队集成测试](../tests/test_team.py)的临时 Git 仓库，独立用户目录与回放配置，控制台加载工作区注册表 | 页面输入可控，未使用开发者业务仓库或在线模型 |
| 团队 | `CodeTeam.start` 执行 inspect、core、cli、docs，再对同一运行调用 `resume`。第一次检查返回 1，第二次返回 0，原分支及审计链通过测试夹具核对 | 实际建树、写文件、执行命令、任务退回和通过 |
| 画面 | 用 `Console.handle` 调用页面，prompt_toolkit 的 `Vt100_Output` 输出真彩终端帧。除设置页外，其他五页为 86 列，分别使用 13、18、21、14、15 行 | 真实页面布局和文字。命令由测试入口投递，鼠标与键盘另有交互测试 |
| 成图 | 本地 xterm.js 5.5.0 显示脱敏后的终端帧，Chrome 无头截图，仅裁空白并重新编码 RGB PNG | 终端回放截图。没有手工绘制状态或插入测试结果，无法据此判断原生终端性能 |
| 可重复实验 | [命令行版本](coding-verification.md)使用独立临时仓库和相同四任务依赖。截屏实验检查 `core.py` 中是否有 `return 1`，命令行实验调用函数并核对返回值 | 两次独立运行的状态转换相同。运行编号、提交、耗时及检查参数会不同 |

## 6. 图片进入仓库前的复核

1. **减少原始数据。** 新建临时项目，使用虚构文件、固定模型回复和独立配置。只采集目标终端区域，避免桌面、窗口标题和其他标签页。真实业务输入先换成最小复现。
2. **在渲染前过滤。** 删除或等宽覆盖个人目录、设备名、仓库绝对路径、运行编号、完整提交和补丁名。逐行核对长路径折行后的尾段。出现服务地址、凭据、账号、会话内容、邮件或业务原文时重新采集。禁止把原始值放进图注、替代文本或文件名。
3. **核对文字与画面。** 对终端文本检查盘符路径、用户目录、长标识、网址和凭据形式。逐张放大，核对敏感区域、页脚、错误回显和标题。过滤规则不能识别所有业务秘密，人工复核仍有必要。
4. **导出可见像素。** 图片重新编码为无附加文本的 RGB PNG，检查 EXIF、文本块和透明图层。仅提交成品。原始终端流、临时 HTML、浏览器配置、工作单明细和日志保留在公开资料之外。
5. **核对提交范围。** 同时检查 Git 已暂存和未跟踪文件。确认 Markdown 只链接公开成品，未引入临时路径。旧图如果已经泄漏敏感信息，应另行处理已发布的引用、历史副本与相关凭据。

下面的只读脚本检查这六个成品是否仅包含基础 PNG 数据块。它只能检查容器结构，不能判断像素里有没有敏感信息。

```python
from pathlib import Path
import struct

for name in ("status", "setup", "tools", "skills", "retry", "accepted"):
    data = Path("docs/assets/coding", name + ".png").read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    position = 8
    blocks = []
    while position < len(data):
        length, kind = struct.unpack_from(">I4s", data, position)
        blocks.append(kind)
        position += 12 + length
    assert position == len(data) and blocks[0] == b"IHDR" and blocks[-1] == b"IEND"
    assert set(blocks) == {b"IHDR", b"IDAT", b"IEND"} and data[25] == 2
    print(name, struct.unpack_from(">II", data, 16))
```

[架构示意图](../docs/assets/trina-architecture.png)用于解释同时发生的分工。这里的六张截图用于核实运行时实际显示的字段。发布其他截图时也要保留这一区分。
