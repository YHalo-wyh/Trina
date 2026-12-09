"""生成 Saturn 皮肤的无色字符预览，供 `preview.txt` 复核。"""
from __future__ import annotations

from pathlib import Path

from trina import saturn_skin as skin


def main() -> int:
    lines: list[str] = []
    lines.append("== logo · width 80 ==")
    lines.extend(skin.render_logo(80))
    lines.append("")
    lines.append("== compact · width 24 ==")
    lines.extend(skin.render_logo(24))
    lines.append("")
    lines.append("== composer · width 64 ==")
    lines.append(skin.composer_top("Trina", 64))
    lines.append(skin.composer_row("输入任务或 / 命令...", 64))
    lines.append(skin.composer_bottom(64))
    lines.append("")
    lines.append("== dock ==")
    lines.append(skin.dock(" 运行中 · qwen3",
                           skin.context_telemetry(41_000, 100_000, cache=88), 80))
    lines.append("")
    lines.append("== sidebar ==")
    lines.append(skin.section_header("session"))
    lines.append(skin.rule(40))
    lines.append(skin.field("轮次", "3") + "  " + skin.field("步数", "12"))
    lines.append(skin.section_header("satellites (3)"))
    lines.extend(skin.satellite_rows([
        ("main", "active", "main"),
        ("reviewer", "thinking", "worker"),
        ("helper-a", "queued", "worker"),
    ], selected=1))
    text = "\n".join(lines) + "\n"
    Path(__file__).with_name("preview.txt").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
