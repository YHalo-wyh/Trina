# Saturn 皮肤 · 字符预览与回归

## 这是什么

`trina/saturn_skin.py` 把 [Saturn](https://github.com/Saturn-Universe/Saturn) TUI 的视觉语汇搬进 Trina：盲文点阵行星、五行块状字标、金色大写分区、圆角轨道输入框、`CTX ▓▓░░` 仪表与 `◎ / ▸└─` 子 Worker 树。

只替换字符形状与配色，不改布局预算、分档规则和状态判据。

## 材料

| 文件 | 内容 |
|---|---|
| `render_preview.py` | 生成预览的脚本，直接调用 `trina.saturn_skin` 与 `trina.hud` 的公开函数 |
| `preview.txt` | `render_preview.py` 的无色输出，逐行可复核 |
| `unit-tests.log` | `python -m unittest discover -s tests` 的完整输出 |

## 覆盖范围

- `trina/saturn_skin.py`：行星字标、圆角输入框、轨道仪表、子 Worker 树；
- `trina/hud.py`：输入区下方的 24/18 段盲文圆环、压力指示与实测输出速率。

## 复现

```bash
python evidence/20261209-saturn-skin/render_preview.py
python -m unittest discover -s tests
```

## 边界

- 预览是无色输出。彩色模式只增加 SGR 前景色，同一段文字去掉 SGR 后与预览逐字符一致，`tests/test_saturn_skin.py` 断言了这一条。
- 行星帧号只改自转相位与背景星闪烁，不改变行数、列数和字符位置。
- 仪表用 `▓/░` 区分已用与未用，不依赖颜色单独表达状态；`--plain` 与 ASCII 主题下仍是同一行字符。
- 皮肤未改变任何工具执行、护栏或网络行为，属于纯展示层。

## 版本

实现见 `trina/saturn_skin.py` 与 `trina/hud.py`，接线见 `trina/ui_theme.py`、`trina/output_styles.py`、`trina/console_state.py`、`trina/terminal.py`、`trina/console_ui.py`、`trina/interactive.py`、`trina/config.py`，回归见 `tests/test_saturn_skin.py` 与 `tests/test_hud.py`。
