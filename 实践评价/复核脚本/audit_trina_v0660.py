"""Trina v0.6.60 独立工程实践复核脚本（E1 证据，不修改生产源码，纯隔离临时目录）。"""
from __future__ import annotations

import json
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
_repo_str = str(REPO_ROOT)
sys.path = [p for p in sys.path if p != _repo_str]
sys.path.insert(0, _repo_str)

from trina import __version__ as TRINA_VERSION
from trina.audit import AuditLog
from trina.brain.chat import ChatAgent
from trina.config import LLMConfig, TrinaConfig
from trina.llm import LLMResponse
from trina.llm.base import ToolCall
from trina.llm.replay_backend import ReplayBackend
from trina.scope import ScopeGuard
from trina.tools.registry import ParamSpec, Tool, ToolRegistry, ToolResult, ToolSpec


def _git_head() -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            text=True,
        ).strip()
    except Exception:
        return "unknown"


def check_a2_04_parallel_tools() -> dict[str, Any]:
    """实测 A2-04：同轮无依赖可并行工具真实时间重叠、按原 ID 归并、依赖失败跳过、超时与写串行边界。"""
    lock = threading.Lock()
    intervals: dict[str, tuple[float, float]] = {}
    active = 0
    max_active = 0

    class LocalWaitTool(Tool):
        spec = ToolSpec(
            name="local_wait",
            summary="只读本地等待探针",
            category="evidence",
            action_level="detect",
            read_only=True,
            params={
                "tag": ParamSpec("str", "调用标记"),
                "delay": ParamSpec("float", "等待秒数", required=False, default=0.14),
                "fail": ParamSpec("bool", "是否主动失败", required=False, default=False),
            },
        )

        def run(self, ctx, tag: str, delay: float = 0.14, fail: bool = False):
            nonlocal active, max_active
            start = time.monotonic()
            with lock:
                active += 1
                max_active = max(max_active, active)
            try:
                time.sleep(float(delay))
                if fail:
                    return ToolResult(ok=False, error=f"forced_fail:{tag}", summary=f"failed:{tag}")
                return ToolResult(summary=f"ok:{tag}", data={"tag": tag})
            finally:
                end = time.monotonic()
                with lock:
                    intervals[tag] = (start, end)
                    active -= 1

    write_lock = threading.Lock()
    write_active = 0
    write_max = 0

    class LocalWriteTool(Tool):
        spec = ToolSpec(
            name="local_mutate",
            summary="非只读本地写入探针",
            category="workspace",
            action_level="verify",
            read_only=False,
            params={"tag": ParamSpec("str", "标记")},
        )

        def run(self, ctx, tag: str):
            nonlocal write_active, write_max
            with write_lock:
                write_active += 1
                write_max = max(write_max, write_active)
            try:
                time.sleep(0.06)
                return ToolResult(summary=f"mutated:{tag}", data={"tag": tag})
            finally:
                with write_lock:
                    write_active -= 1

    with tempfile.TemporaryDirectory(prefix="trina-a204-") as tmp:
        root = Path(tmp)
        base_cfg = TrinaConfig.load().with_overrides(
            run__workspace=str(root / "runs"),
            audit__dir=str(root / "logs"),
            policy__mode="free",
            llm__tool_protocol="native",
        )
        default_parallelism = base_cfg.llm.tool_parallelism

        # 1) 默认配置并行重叠实测
        intervals.clear()
        active = max_active = 0
        backend = ReplayBackend(LLMConfig(backend="replay"))
        replies = [
            LLMResponse(tool_calls=[
                ToolCall("call-alpha", "local_wait", json.dumps({"tag": "alpha", "delay": 0.14})),
                ToolCall("call-beta", "local_wait", json.dumps({"tag": "beta", "delay": 0.14})),
            ]),
            LLMResponse(tool_calls=[ToolCall("call-finish", "finish", '{"summary":"parallel-ok"}')]),
        ]
        backend.complete_messages = lambda *_a, **_kw: replies.pop(0)  # type: ignore[method-assign]
        chat = ChatAgent(base_cfg, registry=ToolRegistry([LocalWaitTool()]), backend=backend)
        try:
            t0 = time.monotonic()
            reply = chat.ask("同时运行两个只读等待工具")
            parallel_elapsed = time.monotonic() - t0
            tool_rows = [r for r in chat._messages if r.get("role") == "tool"]
            parallel_ids = [r.get("tool_call_id") for r in tool_rows]
            a_s, a_e = intervals["alpha"]
            b_s, b_e = intervals["beta"]
            overlap_sec = min(a_e, b_e) - max(a_s, b_s)
            parallel_max = max_active
        finally:
            chat.close()

        # 2) 串行基线对比（tool_parallelism=1）
        intervals.clear()
        active = max_active = 0
        serial_cfg = base_cfg.with_overrides(llm__tool_parallelism=1)
        backend_s = ReplayBackend(LLMConfig(backend="replay"))
        replies_s = [
            LLMResponse(tool_calls=[
                ToolCall("call-alpha", "local_wait", json.dumps({"tag": "alpha", "delay": 0.14})),
                ToolCall("call-beta", "local_wait", json.dumps({"tag": "beta", "delay": 0.14})),
            ]),
            LLMResponse(tool_calls=[ToolCall("call-finish", "finish", '{"summary":"serial-ok"}')]),
        ]
        backend_s.complete_messages = lambda *_a, **_kw: replies_s.pop(0)  # type: ignore[method-assign]
        chat_s = ChatAgent(serial_cfg, registry=ToolRegistry([LocalWaitTool()]), backend=backend_s)
        try:
            t0 = time.monotonic()
            chat_s.ask("串行运行两个只读等待工具")
            serial_elapsed = time.monotonic() - t0
            serial_max = max_active
        finally:
            chat_s.close()

        # 3) 依赖失败跳过（_depends_on）
        intervals.clear()
        backend_d = ReplayBackend(LLMConfig(backend="replay"))
        replies_d = [
            LLMResponse(tool_calls=[
                ToolCall("dep-1", "local_wait", json.dumps({"tag": "d1", "delay": 0.02, "fail": True})),
                ToolCall("dep-2", "local_wait", json.dumps({"tag": "d2", "delay": 0.02, "_depends_on": [1]})),
            ]),
            LLMResponse(tool_calls=[ToolCall("dep-fin", "finish", '{"summary":"dep-ok"}')]),
        ]
        backend_d.complete_messages = lambda *_a, **_kw: replies_d.pop(0)  # type: ignore[method-assign]
        chat_d = ChatAgent(base_cfg, registry=ToolRegistry([LocalWaitTool()]), backend=backend_d)
        try:
            chat_d.ask("验证前序失败跳过依赖")
            dep_rows = [r for r in chat_d._messages if r.get("role") == "tool"]
            dep_ids = [r.get("tool_call_id") for r in dep_rows]
            dep_skipped_ok = ("d2" not in intervals) and (dep_ids == ["dep-1", "dep-2", "dep-fin"])
        finally:
            chat_d.close()

        # 4) 非只读（写入）工具同批自动保持串行保护
        write_active = write_max = 0
        backend_w = ReplayBackend(LLMConfig(backend="replay"))
        replies_w = [
            LLMResponse(tool_calls=[
                ToolCall("mut-1", "local_mutate", '{"tag":"w1"}'),
                ToolCall("mut-2", "local_mutate", '{"tag":"w2"}'),
            ]),
            LLMResponse(tool_calls=[ToolCall("mut-fin", "finish", '{"summary":"mut-ok"}')]),
        ]
        backend_w.complete_messages = lambda *_a, **_kw: replies_w.pop(0)  # type: ignore[method-assign]
        chat_w = ChatAgent(base_cfg, registry=ToolRegistry([LocalWriteTool()]), backend=backend_w)
        try:
            chat_w.ask("连续写入探针")
            write_ids = [r.get("tool_call_id") for r in chat_w._messages if r.get("role") == "tool"]
        finally:
            chat_w.close()

        return {
            "default_tool_parallelism": default_parallelism,
            "parallel_reply": reply,
            "parallel_max_concurrency": parallel_max,
            "overlap_seconds": round(overlap_sec, 4),
            "intervals_overlapped": overlap_sec > 0,
            "call_ids_preserved_in_order": parallel_ids == ["call-alpha", "call-beta", "call-finish"],
            "parallel_elapsed_seconds": round(parallel_elapsed, 4),
            "serial_elapsed_seconds": round(serial_elapsed, 4),
            "serial_max_concurrency": serial_max,
            "dependency_failure_skipped": dep_skipped_ok,
            "non_readonly_write_max_concurrency": write_max,
            "non_readonly_write_ids_preserved": write_ids == ["mut-1", "mut-2", "mut-fin"],
            "a2_04_passed": bool(
                default_parallelism > 1
                and parallel_max == 2
                and overlap_sec > 0
                and parallel_ids == ["call-alpha", "call-beta", "call-finish"]
                and dep_skipped_ok
                and write_max == 1
            ),
        }


def check_a3_02_audit_tamper() -> dict[str, Any]:
    """实测 A3-02：合成审计日志在字段篡改、删行、删除 hash 降级伪装、损坏 JSON 行四类攻击下均可检出。"""
    with tempfile.TemporaryDirectory(prefix="trina-a302-") as tmp:
        log_path = Path(tmp) / "audit.jsonl"
        audit = AuditLog(log_path, run_id="audit-adversarial-check")
        audit.append("tool.allow", tool="read", target="a.py", decision="allow")
        audit.append("tool.allow", tool="read", target="b.py", decision="allow")
        audit.append("tool.deny", tool="shell", target="8.8.8.8", decision="deny")

        clean_ok, clean_msg = audit.verify()
        original_lines = log_path.read_text(encoding="utf-8").splitlines()

        # 1) 篡改第 2 条记录的 decision
        p1 = Path(tmp) / "tamper_field.jsonl"
        lines1 = list(original_lines)
        rec = json.loads(lines1[1])
        rec["decision"] = "deny"
        lines1[1] = json.dumps(rec, ensure_ascii=False)
        p1.write_text("\n".join(lines1) + "\n", encoding="utf-8")
        tamper_ok, tamper_msg = AuditLog(p1, run_id="t1").verify()

        # 1b) 续写损坏日志是否被 AuditLog.open(resume=True) 拒绝
        resume_refused = False
        try:
            AuditLog.open(Path(tmp), run_id="tamper_field", resume=True)
        except RuntimeError:
            resume_refused = True

        # 2) 删除第 2 条记录
        p2 = Path(tmp) / "delete_row.jsonl"
        p2.write_text("\n".join([original_lines[0], original_lines[2]]) + "\n", encoding="utf-8")
        delete_ok, delete_msg = AuditLog(p2, run_id="t2").verify()

        # 3) 删除第 2 条的 hash 字段（类似 legacy 降级伪装攻击）
        p3 = Path(tmp) / "strip_hash.jsonl"
        lines3 = list(original_lines)
        rec3 = json.loads(lines3[1])
        rec3.pop("hash", None)
        lines3[1] = json.dumps(rec3, ensure_ascii=False)
        p3.write_text("\n".join(lines3) + "\n", encoding="utf-8")
        strip_ok, strip_msg = AuditLog(p3, run_id="t3").verify()

        # 4) 追加损坏 JSON 行
        p4 = Path(tmp) / "corrupt_json.jsonl"
        p4.write_text("\n".join(original_lines + ["{corrupt json"]) + "\n", encoding="utf-8")
        corrupt_ok, corrupt_msg = AuditLog(p4, run_id="t4").verify()

        return {
            "clean_ok": clean_ok,
            "clean_msg": clean_msg,
            "tamper_field_detected": not tamper_ok,
            "tamper_field_msg": tamper_msg,
            "resume_corrupt_log_refused": resume_refused,
            "delete_row_detected": not delete_ok,
            "delete_row_msg": delete_msg,
            "strip_hash_detected": not strip_ok,
            "strip_hash_msg": strip_msg,
            "corrupt_json_detected": not corrupt_ok,
            "corrupt_json_msg": corrupt_msg,
            "all_tamper_vectors_detected": bool(
                clean_ok and not tamper_ok and resume_refused and not delete_ok and not strip_ok and not corrupt_ok
            ),
        }


def check_a1_04_scope_and_defaults() -> dict[str, Any]:
    """实测 A1-04：核对默认配置模式与显式受限模式下的公网目标阻断。"""
    default_cfg = TrinaConfig.load()
    restricted_cfg = default_cfg.with_overrides(
        scope__trust_mode="restricted",
        scope__allow_public=False,
        policy__mode="strict",
    )
    guard = ScopeGuard(restricted_cfg.scope)
    decision = guard.check_target("8.8.8.8")
    return {
        "default_trust_mode": default_cfg.scope.trust_mode,
        "default_policy_mode": default_cfg.policy.mode,
        "restricted_trust_mode": restricted_cfg.scope.trust_mode,
        "restricted_public_target_denied": not decision.allowed,
        "restricted_deny_reason": decision.reason,
    }


def check_a5_02_python_lockfile() -> dict[str, Any]:
    """核查 A5-02：pyproject.toml 依赖版本声明方式与仓库内 Python 测试依赖锁存在情况。"""
    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    range_specs = re.findall(r'"([A-Za-z0-9_.\-\[\]]+\s*(?:>=|~=|!=|<|>)[^"]*)"', pyproject_text)
    exact_specs = re.findall(r'"([A-Za-z0-9_.\-\[\]]+\s*==[^"]*)"', pyproject_text)
    lock_candidates = [
        "requirements-lock.txt",
        "requirements.lock",
        "requirements-dev.lock",
        "uv.lock",
        "poetry.lock",
        "pdm.lock",
        "pylock.toml",
        "Pipfile.lock",
    ]
    found_python_locks = [name for name in lock_candidates if (REPO_ROOT / name).exists()]
    rust_lock_exists = (REPO_ROOT / "native" / "Cargo.lock").exists()
    return {
        "pyproject_range_dependencies_count": len(range_specs),
        "pyproject_exact_dependencies_count": len(exact_specs),
        "pyproject_range_dependencies": range_specs,
        "found_python_test_lockfiles": found_python_locks,
        "rust_cargo_lock_exists": rust_lock_exists,
        "a5_02_satisfied": len(found_python_locks) > 0,
    }


def check_contract_and_course() -> dict[str, Any]:
    """运行仓库机械规约与课程追踪校验（只读）。"""
    from scripts import verify_contract, verify_course_pack

    c_rep = verify_contract.check(REPO_ROOT)
    p_rep = verify_course_pack.check(REPO_ROOT)
    return {
        "verify_contract": {
            "ok": c_rep.ok,
            "deliverables": c_rep.deliverables,
            "requirements": c_rep.requirements,
            "rules": c_rep.rules,
            "tests_referenced": c_rep.tests_referenced,
            "errors": c_rep.errors,
        },
        "verify_course_pack": {
            "ok": not p_rep.errors,
            "documents": p_rep.documents,
            "requirements": p_rep.requirements,
            "tasks": p_rep.tasks,
            "local_links": p_rep.local_links,
            "errors": p_rep.errors,
        },
    }


def main() -> None:
    report = {
        "date": "2026-12-23",
        "version": TRINA_VERSION,
        "commit": _git_head(),
        "environment": {
            "platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "python": platform.python_version(),
            "outgoing_network": "disabled (offline replay / local fixtures only)",
        },
        "a2_04_parallel_tool_check": check_a2_04_parallel_tools(),
        "a3_02_audit_tamper_check": check_a3_02_audit_tamper(),
        "a1_04_scope_and_defaults_check": check_a1_04_scope_and_defaults(),
        "a5_02_python_lockfile_check": check_a5_02_python_lockfile(),
        "repo_governance_checks": check_contract_and_course(),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
