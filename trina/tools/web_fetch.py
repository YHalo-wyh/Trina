"""OMP 风格网页正文抓取工具（web_fetch）：100% 经 ctx.http 过 ScopeGuard，去 HTML 噪声转纯净文本。"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Any

from .registry import ParamSpec, Tool, ToolContext, ToolResult, ToolSpec, denied_result

_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "template"})
_BLOCK_TAGS = frozenset({"p", "div", "section", "article", "li", "tr", "br", "hr", "pre", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"})
_HEADING_PREFIX = {"h1": "# ", "h2": "## ", "h3": "### ", "h4": "#### ", "h5": "##### ", "h6": "###### "}


class _HtmlToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title = ""
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        low = tag.lower()
        if low in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if low == "title":
            self._in_title = True
        elif low in _HEADING_PREFIX:
            self._parts.append("\n\n" + _HEADING_PREFIX[low])
        elif low == "li":
            self._parts.append("\n- ")
        elif low in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if low == "title":
            self._in_title = False
        elif low in _BLOCK_TAGS and not self._skip_depth:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self.title += data
            return
        self._parts.append(data)

    def render(self) -> str:
        raw = html.unescape("".join(self._parts))
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
        cleaned: list[str] = []
        blank = 0
        for line in lines:
            if not line:
                blank += 1
                if blank <= 1 and cleaned:
                    cleaned.append("")
            else:
                blank = 0
                cleaned.append(line)
        return "\n".join(cleaned).strip()


def extract_clean_text(body: str, content_type: str = "") -> tuple[str, str]:
    """将 HTML 响应转换为 (title, 纯净 Markdown/文本)；非 HTML 原样返回。"""
    low_ct = (content_type or "").casefold()
    if low_ct and ("json" in low_ct or "text/plain" in low_ct or "markdown" in low_ct):
        return "", body.strip()
    if "<html" not in body[:2000].casefold() and "<body" not in body[:4000].casefold() and "text/html" not in low_ct:
        return "", body.strip()
    parser = _HtmlToText()
    parser.feed(body)
    parser.close()
    return " ".join(parser.title.split()), parser.render()


class WebFetch(Tool):
    spec = ToolSpec(
        name="web_fetch",
        summary="抓取指定 URL 的网页或文档正文，自动剥离 HTML/脚本噪声返回纯净可读文本（经 ScopeGuard 审计）",
        category="web",
        action_level="detect",
        read_only=True,
        params={
            "url": ParamSpec("str", "目标 HTTP/HTTPS URL"),
            "max_chars": ParamSpec("int", "最大返回字符数（默认 12000，上限 48000）", required=False, default=12000),
            "timeout": ParamSpec("int", "请求超时秒数（默认 15）", required=False, default=15),
        },
    )

    def run(self, ctx: ToolContext, url: str, max_chars: int = 12000, timeout: int = 15) -> ToolResult:
        target = str(url or "").strip()
        if not target.startswith(("http://", "https://")):
            return ToolResult(ok=False, error="url 必须以 http:// 或 https:// 开头")
        limit = max(500, min(int(max_chars), 48000))
        res = ctx.http.request("GET", target, timeout=max(3, min(int(timeout), 60)), required_level="detect")
        decision = getattr(res, "decision", None)
        if decision is not None and getattr(decision, "denied", False):
            return denied_result(decision)
        if not res.ok:
            return ToolResult(ok=False, error=res.error or f"请求失败（HTTP {res.status}）")
        ct = next((v for k, v in res.headers.items() if k.lower() == "content-type"), "")
        title, text = extract_clean_text(res.body or "", ct)
        truncated = len(text) > limit
        excerpt = text[:limit]
        return ToolResult(
            summary=f"HTTP {res.status} · {title or target}（{len(excerpt)} 字符{'，已截断' if truncated else ''}）",
            data={
                "url": res.url,
                "status": res.status,
                "title": title,
                "content_type": ct,
                "text": excerpt,
                "truncated": truncated,
            },
        )


TOOLS = [WebFetch()]
