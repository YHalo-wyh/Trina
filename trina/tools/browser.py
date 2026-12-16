"""单次、离线的本地前端预览工具。"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from .external import run_external, which
from .registry import ParamSpec, Tool, ToolContext, ToolResult, ToolSpec

_DRIVER = Path(__file__).resolve().parents[1] / "browser" / "preview.cjs"
_HTML_LIMIT = 1024 * 1024


def _playwright() -> Path | None:
    """从已安装的命令定位 npm 包，不在项目目录自动安装或搜索脚本。"""
    for command in ("playwright-cli", "playwright"):
        executable = which(command)
        if not executable:
            continue
        launcher = Path(executable)
        for parent in (launcher.resolve().parent, launcher.parent):
            for modules in (parent / "node_modules", parent.parent / "lib" / "node_modules"):
                for package in (modules / "@playwright/cli/node_modules/playwright", modules / "playwright"):
                    if (package / "package.json").is_file():
                        return package.resolve()
            if parent.name == "playwright" and (parent / "package.json").is_file():
                return parent
    return None


def _available() -> tuple[bool, str]:
    if not which("node") or not _playwright():
        return False, "本地页面预览需要 Node.js 和已安装的 Playwright 或 @playwright/cli"
    if not _DRIVER.is_file():
        return False, "安装包中缺少 browser/preview.cjs"
    return True, ""


def _html(ctx: ToolContext, path: str) -> str:
    root = Path.cwd().resolve()
    src = Path(path)
    if not path.strip() or src.is_absolute() or src.drive or ":" in path or path.startswith(("/", "\\")):
        raise ValueError("只接受项目内 HTML 相对路径")
    try:
        resolved = (root / src).resolve(strict=True)
    except RuntimeError as exc:
        raise ValueError("路径无法解析") from exc
    if not resolved.is_relative_to(root) or resolved.suffix.lower() not in (".html", ".htm") or not resolved.is_file():
        raise ValueError("只接受项目内的 .html 或 .htm 文件")
    checked = ctx.guard.check_workspace_path(str(resolved), ctx.workspace, ctx.config.runtime_root)
    with Path(checked).open("rb") as stream:
        data = stream.read(_HTML_LIMIT + 1)
    if len(data) > _HTML_LIMIT:
        raise ValueError("HTML 文件超过 1 MiB")
    return data.decode("utf-8-sig")


class Browser(Tool):
    spec = ToolSpec(
        name="browser", category="browser", action_level="detect",
        summary="离线预览项目内自包含 HTML。snapshot 读可见文本，screenshot 截取视口，preview 同时返回两者。无脚本、外部资源或会话。",
        params={
            "action": ParamSpec("str", "预览方式", enum=["snapshot", "screenshot", "preview"]),
            "path": ParamSpec("str", "项目内 HTML 相对路径"),
            "width": ParamSpec("int", "视口宽度 240–2560", required=False, default=1280),
            "height": ParamSpec("int", "视口高度 240–2560", required=False, default=800),
        },
    )

    def available(self) -> tuple[bool, str]:
        return _available()

    def run(self, ctx: ToolContext, action: str, path: str, width: int = 1280, height: int = 800) -> ToolResult:
        if not ctx.config.scope.full_trust or not ctx.config.browser.enabled:
            return ToolResult(ok=False, denied=True, error="RESTRICTED_UNSUPPORTED" if not ctx.config.scope.full_trust
                              else "BROWSER_DISABLED", summary="当前配置禁止浏览器预览")
        if not all(240 <= value <= 2560 for value in (width, height)):
            return ToolResult(ok=False, error="视口宽高应在 240–2560 之间")
        try:
            html = _html(ctx, path)
        except (ValueError, OSError) as exc:
            return ToolResult(ok=False, error=str(exc), summary="无法读取本地页面")
        package = _playwright()
        if package is None:
            return ToolResult(ok=False, error="没有找到 Playwright")
        output = ctx.workspace.resolve() / f"preview-{uuid.uuid4().hex}.png"
        request = dict(action=action, html=html, width=width, height=height, output=str(output))
        env = {key: value for key, value in os.environ.items() if key.upper() in {
            "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LOCALAPPDATA",
            "APPDATA", "LANG", "PLAYWRIGHT_BROWSERS_PATH", "XDG_CACHE_HOME", "COMSPEC", "PATHEXT",
        }}
        run = run_external(
            ["node", str(_DRIVER), str(package)], ctx, tool="browser", cwd=str(ctx.workspace),
            input_data=json.dumps(request), env=env, stream_output=False, timeout=ctx.config.browser.command_timeout,
        )
        if not run.ok:
            return ToolResult(ok=False, error=(run.error or run.stderr or "Chromium 启动失败")[:600],
                              summary="页面预览失败，请检查本地 Chromium 安装")
        try:
            data = json.loads(run.stdout)
            if not isinstance(data, dict) or (data.get("width"), data.get("height")) != (width, height):
                raise ValueError("视口尺寸不符")
            if action != "screenshot" and not isinstance(data.get("text"), str):
                raise ValueError("缺少页面文本")
            if action != "snapshot":
                with output.open("rb") as png:
                    if png.read(8) != b"\x89PNG\r\n\x1a\n":
                        raise ValueError("未生成有效的 PNG")
                data["screenshot"] = str(output)
        except (OSError, ValueError) as exc:
            return ToolResult(ok=False, summary="页面预览结果无效", error=str(exc))
        return ToolResult(summary=f"已预览 {path}（{width}×{height}）", data=data,
                          artifact_ref=data.get("screenshot", ""), truncated=bool(data.get("truncated")))


TOOLS: list[Tool] = [Browser()]
