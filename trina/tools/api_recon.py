"""有界静态与运行时 API 侦察；候选路由不等于后端可访问或权限绕过。"""
from __future__ import annotations

import json
import re
from collections import deque
from typing import Any
from urllib.parse import parse_qs, urldefrag, urljoin, urlsplit


from .casebook import CaseTool, insert_assets
from .registry import ParamSpec as P, Tool, ToolResult, ToolSpec

_QUOTED = re.compile(r'''["'`]((?:https?://|/|\./|\.\./)[^\s"'`<>\\]{1,300})["'`]''')
_ROUTES = re.compile(r'''\b(?:path|route)\s*:\s*["'`]([^"'`]{1,200})["'`]''')
_PERMISSIONS = re.compile(r'''\b(?:permission|permissions|authority|roles?)\s*:\s*(\[[^\]\n]{1,300}\]|["'][^"']{1,100}["'])''')
_STATIC = re.compile(r"\.(?:png|jpe?g|gif|svg|ico|woff2?|ttf|css|map)(?:\?|$)", re.I)


def route_tree(routes: list[str]) -> dict[str, Any]:
    tree: dict[str, Any] = {}
    for route in sorted(set(routes)):
        node = tree
        for part in route.strip("/").split("/"):
            if part:
                node = node.setdefault(part, {})
    return tree


class ApiReconStatic(Tool):
    spec = ToolSpec(name="api_recon_static", category="web", action_level="detect", produces=["paths"],
        summary="从HTML/MPA、JS、manifest递归采集同源资源、API候选、前端路由和权限线索；有请求/深度预算",
        params={"url": P("str", "HTTP(S)入口"),
            "max_requests": P("int", "最多请求数，1..60", required=False, default=20),
            "max_depth": P("int", "资源/页面递归深度，0..4", required=False, default=2),
            "headers": P("dict", "可选会话请求头", required=False, default={})})

    def run(self, ctx, url, max_requests=20, max_depth=2, headers=None):
        if not 1 <= max_requests <= 60 or not 0 <= max_depth <= 4 or urlsplit(url).scheme not in {"http", "https"}:
            return ToolResult(ok=False, error="需要HTTP(S)入口、1..60请求预算和0..4深度")
        origin = urlsplit(url)[:2]
        queue = deque([(url, 0)])
        visited: set[str] = set()
        assets: dict[str, dict] = {}
        routes: set[str] = set()
        permissions: list[dict] = []
        sources = []
        evidence = []
        while queue and len(visited) < max_requests:
            current, depth = queue.popleft()
            current = urldefrag(current)[0]
            if current in visited or urlsplit(current)[:2] != origin:
                continue
            visited.add(current)
            # 自动递归不跟随跨源跳转；每个请求仍独立过 ScopeGuard。
            res = ctx.http.get(current, headers=headers, allow_redirects=False, required_level=ctx.effective_level)
            sources.append({"url": current, "status": res.status, "error": res.error, "traffic_id": res.traffic_id})
            evidence.append(res.as_evidence("api_recon.source"))
            if not res.ok or not 200 <= res.status < 300:
                continue
            text = res.body
            candidates: list[tuple[str, bool]] = []
            if "<html" in text.lower() or "text/html" in res.headers.get("Content-Type", "").lower():
                from bs4 import BeautifulSoup

                soup = BeautifulSoup(text, "html.parser")
                for tag in soup.find_all(["script", "a", "link", "form"]):
                    raw = tag.get("src") or tag.get("href") or tag.get("action")
                    if isinstance(raw, str):
                        # form action 只记录，绝不自动提交或把退出/删除链接当静态资源抓取。
                        follow = tag.name == "script" or (tag.name == "link" and raw.split("?")[0].endswith((".js", ".json")))
                        follow = follow or (tag.name == "a" and urlsplit(raw).path.endswith((".html", ".htm", "/")))
                        candidates.append((raw, follow))
            candidates += [(m, bool(re.search(r"\.(?:m?js|json)(?:\?|$)", m))) for m in _QUOTED.findall(text)]
            # Vite/webpack manifest 中的相对 chunk 文件。
            candidates += [(m, True) for m in re.findall(r'''["']([^\s"'<>]+\.(?:m?js|json))["']''', text)]
            for path in _ROUTES.findall(text):
                routes.add(path)
            for permission in _PERMISSIONS.findall(text)[:100]:
                permissions.append({"source": current, "candidate": permission, "traffic_id": res.traffic_id})
            for raw, follow in candidates[:1000]:
                absolute = urldefrag(urljoin(current, raw))[0]
                parts = urlsplit(absolute)
                if parts.scheme not in {"http", "https"} or parts[:2] != origin or _STATIC.search(absolute):
                    continue
                assets.setdefault(absolute, {"target": absolute, "kind": "static" if follow else "api_candidate", "method": "GET",
                    "parameters": parse_qs(parts.query), "evidence_refs": [res.traffic_id]})
                if follow and depth < max_depth and absolute not in visited:
                    queue.append((absolute, depth + 1))
        if assets:
            # insert_assets 的批次上限防止单个 bundle 造成无限状态膨胀。
            rows = list(assets.values())[:1000]
            for offset in range(0, len(rows), 100):
                insert_assets(ctx, rows[offset:offset + 100])
        ctx.state.casebook["api_recon"] = {"routes": sorted(routes), "permissions": permissions[:500]}
        artifact = ctx.save_artifact("api-recon-static.json", json.dumps({"sources": sources, "assets": list(assets.values()),
            "routes": sorted(routes), "route_tree": route_tree(list(routes)), "permission_candidates": permissions}, ensure_ascii=False, indent=2))
        success = any(s["status"] and 200 <= s["status"] < 300 and not s["error"] for s in sources)
        return ToolResult(ok=success, summary=f"请求 {len(visited)} 个资源，采集 {len(assets)} 条候选、{len(routes)} 条前端路由",
            data={"sources": sources, "assets_count": len(assets), "routes": sorted(routes)[:100], "route_tree": route_tree(list(routes)),
                  "permission_candidates": permissions[:30], "artifact": str(artifact), "budget_exhausted": bool(queue),
                  "limitations": "静态字符串为候选；不求值动态拼接，权限标签不能证明后端授权行为"},
            evidence=evidence, facts={"paths": [{"url": a} for a in list(assets)[:1000]]})


TOOLS = [ApiReconStatic(), CaseTool("api_route_tree", "将前端路由候选按路径生成树；不作鉴权结论",
    lambda ctx, routes: ToolResult(summary="已生成路由树", data={"tree": route_tree(routes)}),
    {"routes": P("list", "静态或运行时收集的路由字符串")})]
