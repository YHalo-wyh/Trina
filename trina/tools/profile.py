"""按任务动态裁剪工具可见面，避免把整套 CTF/企业工具注入每轮上下文。"""
from __future__ import annotations

from typing import Any, Iterable


# CTF 默认不暴露的企业审计、资产图和重复执行工具。实现仍保留，显式能力租约
# 或专用企业配置可以继续使用它们。
CTF_PRUNED_TOOLS = frozenset({
    "port_scan", "service_probe", "tls_info",
    "traffic_blob", "traffic_get", "traffic_search",
    "bind_finding_traffic", "get_finding_retest_context", "get_finding_traffic",
    "record_finding_retest_result",
    "insert_assets", "list_assets", "list_untested_assets", "mark_asset_tested",
    "api_route_tree", "record_intelligence",
    "shared_context", "shared_trace_get", "shared_trace_search",
    "terminal_start", "terminal_status", "terminal_stop",
    "flag_hunt", "rce_exec",
})

CTF_CORE_TOOLS = frozenset({
    "http_fingerprint", "web_search", "terminal_exec", "bash", "ssh", "eval",
    "workspace_read", "workspace_write", "workspace_edit", "workspace_find", "workspace_search", "workspace_git",
    "record_fact", "report_finding", "prove_goal", "list_goals",
    "sqli_test", "lfi_test", "cmd_inject_test", "file_upload_test",
    "http_form_login", "weak_password_brute",
    "worker_tasks", "todo", "list_skills", "read_skill", "query_engagement",
})

CTF_FILE_TOOLS = frozenset({
    "terminal_exec", "bash", "eval", "workspace_read", "workspace_read_many", "workspace_search", "workspace_write", "workspace_edit", "workspace_edit_many", "todo",
})

CTF_WEB_TOOLS = frozenset({
    "api_recon_static", "dir_bruteforce", "param_reflect_scan", "web_surface",
})

BROWSER_TOOLS = frozenset({"browser"})

CTF_BINARY_WEB_TOOLS = frozenset({
    "web_search", "http_fingerprint",
    "api_recon_static", "api_route_tree", "web_surface",
    "dir_bruteforce", "param_reflect_scan",
    "sqli_test", "lfi_test", "cmd_inject_test", "file_upload_test",
    "http_form_login", "weak_password_brute", "rce_exec",
    *CTF_WEB_TOOLS, *BROWSER_TOOLS,
})

CTF_BINARY_COORDINATION_TOOLS = frozenset({"list_goals", "workspace_git", "worker_tasks"})

CODE_CORE_TOOLS = frozenset({
    "terminal_exec", "bash", "workspace_read", "workspace_read_many", "workspace_find", "workspace_search",
    "workspace_write", "workspace_edit", "workspace_edit_many", "todo", "list_skills", "read_skill",
})

CODE_OPTIONAL = {
    "workspace_git": ("git ", "git\n", "commit", "diff", "worktree", "git仓库", "版本控制", "提交", "分支", "推送", "暂存", "变更历史"),
    "eval": ("ipython", "notebook", "jupyter", "eval 工具", "代码内核", "持久化内核"),
}


def code_tools_for_turn(text: str) -> set[str]:
    """只按本轮用户输入选择编程扩展，避免工具输出触发下一轮挂载。"""
    request = text.casefold() + " "
    return {name for name, terms in CODE_OPTIONAL.items() if any(term in request for term in terms)}


def needs_preview(text: str, target: str = "") -> bool:
    """本地渲染需求独立于首轮固定的代码工具集合。"""
    value = f"{text} {target}".casefold()
    return any(word in value for word in (
        ".htm", "html", "css", "frontend", "front-end", "browser", "playwright",
        "screenshot", "web page", "webpage", "前端", "浏览器", "页面", "网页", "截图", "渲染",
    ))


def visible_tool_names(registry: Any, route: str = "general", *, browser: bool | None = None,
                       terminal_session: bool = False) -> set[str]:
    """返回当前 Worker 的工具白名单。

    自定义小注册表原样保留，避免测试替身和 Capability 租约被默认 CTF 剪裁。
    本地预览只在 Web 路由或显式渲染需求下加入。
    """
    available = set(registry.names())
    if browser is None:
        browser = route == "web"
    if not browser or route not in {"web", "code", "general"}:
        available.difference_update(BROWSER_TOOLS)
    if not available.intersection(CTF_CORE_TOOLS | CTF_PRUNED_TOOLS | CTF_WEB_TOOLS):
        return available
    selected = (available & CTF_CORE_TOOLS) - CTF_PRUNED_TOOLS
    if route == "ctf":
        # 题目文件型 CTF 只需要读取、执行、登记和验证。隐藏 Web、浏览器、
        # 爆破及企业台账 Schema，避免模型在首轮选择无关能力。
        selected = available & CTF_FILE_TOOLS
    if route == "web":
        selected.update(available & CTF_WEB_TOOLS)
    if route == "code":
        # 编程任务只需要读、搜、改、测试和可选 Git 操作。
        # 当注册表已提供 bash 时，收敛掉重叠的 terminal_exec 避免模型犹豫与多余 Schema 开销；
        # 仅含 workspace 子集（如沙箱或精简测试注册表）时自动保留 terminal_exec。
        selected = available & CODE_CORE_TOOLS
        if "bash" in selected and "terminal_exec" in selected:
            selected.discard("terminal_exec")
    if route == "binary":
        selected.update(available & {"workspace_read_many"})
        selected.difference_update(available & CTF_BINARY_WEB_TOOLS)
        selected.difference_update(available & CTF_BINARY_COORDINATION_TOOLS)
    if browser:
        selected.update(available & BROWSER_TOOLS)
    if terminal_session:
        selected.update(available & {"terminal_start", "terminal_status", "terminal_stop"})
    return selected & available


def excluded_from_prompt(registry: Any, visible: Iterable[str], *, hidden: Iterable[str] = ()) -> set[str]:
    """把按需白名单转换成现有 prompt/schema 接口的排除集合。"""
    return set(registry.names()) - set(visible) | set(hidden)


__all__ = ["needs_preview", "CTF_PRUNED_TOOLS", "CTF_CORE_TOOLS", "CTF_FILE_TOOLS", "visible_tool_names", "excluded_from_prompt"]

