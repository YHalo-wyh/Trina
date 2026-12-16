# 运行截图和公开证据

2026-12-16，在本机 Windows 的 WSLg 桌面打开 Ubuntu 24.04 的 Xfce 终端，运行 Trina 0.6.47。下面七张图直接截取正在显示的窗口，保留菜单栏和终端原始尺寸。灰色块遮住本地路径、运行编号和提交信息。

## 首页

![Xfce 终端中的 Trina 首页，显示睡莲、版本号、当前分支和输入框](../docs/assets/coding/home.png)

启动 `python3 -m trina console --config "$config" --no-lab-autostart`，其中 `$config` 指向[四任务实验](coding-verification.md)的独立配置。首页显示的 `deepseek-chat` 是配置中的模型名称。本次只使用本地数据，未请求在线模型。

## 1. 编程状态

![空会话中的编程状态，工作目录已遮盖](../docs/assets/coding/status.png)

执行 `/status`。临时仓库分支为 main，当前是新对话，底部提供刷新、看改动、任务、后台、用量和上下文。模型名称是默认配置显示值。是否新建聊天对象由 `ConsolePanelTests.test_status_stays_local_and_only_describes_coding` 检查。

### 分类设置

![按分类浏览设置，右侧显示当前值](../docs/assets/coding/setup.png)

输入 `/setup`，选择「上下文窗口 → 自定义 Token 数」。按 Esc 退出输入框，再按 Esc 回到设置页。图中选中项仍是「上下文窗口」，预算保持「自动 · 1,000,000」。退出设置后，同一会话可以继续打开上面的 `/status`。回归用例为 `test_setup_cancel_context_returns_through_shared_loop_without_saving`。

## 2. 工具详情

![read 工具详情，只有填入命令的按钮](../docs/assets/coding/tools.png)

执行 `/tools read`。可见公开名、内部标识、来源和参数，底部按钮为“填入命令，返回编辑”。`test_tools_detail_never_executes_and_run_uses_existing_handler` 验证查看不会调用处理器，`test_tool_draft_only_fills_an_empty_input_and_never_executes` 验证非空草稿不被覆盖。

## 3. 标准技能

![code-review 的真实 SKILL.md 正文及参考文档入口](../docs/assets/coding/skills.png)

执行 `/skills code-review`。标题标出来源 builtin，正文来自[内置技能](../skills/code-review/SKILL.md)，参考文档按钮显示 1 项。用 `tests.test_skills` 验证项目同名覆盖、可选头部、越界拒绝和读取上限。

## 4. 同一次运行的失败与恢复

![检查命令实际退出 1，两个后续任务阻塞](../docs/assets/coding/retry.png)

用 `/team status <运行编号>` 打开任务板。首次检查显示 `FAIL: expected 1`，仅 `inspect` 通过。`core` 需要返工，依赖它的 `cli` 和 `docs` 还没开始执行。

![重试 core 后四个任务都已通过，路径、运行编号和提交摘要均已遮盖](../docs/assets/coding/accepted.png)

保留任务板，在另一个进程中执行 `trina team resume`，只指定 `--retry core`。回到原窗口按 Enter 刷新，任务板显示 4/4，新增集成提交和补丁两行。对比两次命令的 JSON，运行编号相同，只有 `core` 执行了两次。`git apply --check` 通过，示例仓库的 HEAD 和工作区保持原样。

## 5. 采集与复现边界

| 环节 | 本次实际做法 | 能证明的内容 |
| --- | --- | --- |
| 运行 | Python 3.12.3、prompt_toolkit 3.0.53、Xfce Terminal 1.1.3。通过 tmux 3.4 向交互中的 Trina 输入命令和按键 | 实际命令分发和页面切换。鼠标操作另测 |
| 团队 | 使用[实验清单](fixtures/team/plan.json)和两份固定模型回复。检查命令为 `/usr/bin/python3 -B check.py`，调用 `default()` 核对返回值 | Git 建树、改文件、验收、阻塞、重试和导出补丁均在本机执行 |
| 截图 | 用 `xwininfo` 定位 Xfce 窗口，用 `xprop` 核对进程，再用 `xwd -silent -id "$window_id" -out "$file"` 读取窗口像素 | 工具和技能页为 98 列 × 30 行，其余为 98 列 × 22 行。画面反映本机 WSLg 下的字体和布局 |
| 发布 | 窗口截图无损转成 RGB PNG。首页、状态和两张团队图使用实色遮盖。设置、工具、技能三张图保留全部像素 | 逐像素与原图核对，遮盖范围外无差异 |

## 6. 图片进入仓库前的复核

1. **准备独立环境。** 新建临时项目，使用示例文件、固定模型回复和独立配置。只截取目标窗口，避开桌面、通知和其他标签页。
2. **遮盖敏感字段。** 在截图副本上用不透明色块覆盖个人目录、设备名、仓库绝对路径、运行编号、提交和补丁名。逐行核对长路径折行后的尾段。出现服务地址、凭据、账号、邮件或业务原文时更换输入重新采集。
3. **对照原图。** 逐张放大核对页脚、错误回显和标题。保留页面原尺寸，检查遮盖区域之外的像素是否与原图一致。
4. **导出可见像素。** 使用无附加文本的 RGB PNG，检查 EXIF、文本块和透明图层。原始窗口截图、工作单明细和日志只留在本机。
5. **核对提交范围。** 同时检查 Git 已暂存和未跟踪文件。确认 Markdown 只链接公开成品，未引入临时路径。旧图如果已经泄漏敏感信息，应另行处理已发布的引用、历史副本与相关凭据。

下面的只读脚本检查七个成品是否仅包含基础 PNG 数据块。像素里的敏感信息需要单独复核。

```python
from pathlib import Path
import struct

for name in ("home", "status", "setup", "tools", "skills", "retry", "accepted"):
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

[架构示意图](../docs/assets/trina-architecture.png)解释各角色如何分工。以上窗口截图记录每一步实际显示的字段。
