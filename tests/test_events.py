"""统一事件协议：并发顺序、持久游标、重放续流、工具生命周期与实时调度。"""
from __future__ import annotations

import contextlib
import io
import json
import multiprocessing
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from trina.audit import AuditLog
from trina.config import TrinaConfig
from trina.events import EventBus
from trina.event_view import EventTranscript
from trina.scope import ScopeGuard
from trina.state import RunState
from trina.tools.http import HttpClient
from trina.tools.registry import ParamSpec, Tool, ToolContext, ToolRegistry, ToolResult, ToolSpec


def _publish_in_process(path: str) -> None:
    EventBus.open_existing(path).publish("other.process", text="已提交")


class _EventTool(Tool):
    spec = ToolSpec(name="event_test", summary="事件测试", params={"mode": ParamSpec("str")})

    def run(self, ctx, mode):
        if mode == "crash":
            raise ValueError("测试异常")
        if mode == "expired":
            # 让工作线程在下一次 ctx.log 时先看到租约到期。
            ctx.extra["_execution_owner"].deadline = 0
        if mode == "cancelled":
            ctx.extra["_execution_owner"].cancelled.set()
        if mode == "unrelated":
            raise RuntimeError("本次工具调用已超时或取消")
        if mode == "late":
            time.sleep(.15)
            ctx.emit("tool.output", delta="LATE")
        ctx.log("正在读取")
        return ToolResult(summary="已读取", raw="原始输出", facts={"ports": [{"host": "127.0.0.1", "port": 80}]})


class EventTests(unittest.TestCase):
    def test_scoped_connection_is_reused_nested_and_closed_after_failure(self):
        import sqlite3
        with patch.object(self.bus, "_connect", wraps=self.bus._connect) as connect:
            with self.assertRaisesRegex(RuntimeError, "scope exit"):
                with self.bus.keep_open() as connection:
                    for index in range(4):
                        with self.bus.keep_open() as nested:
                            self.assertIs(connection, nested)
                            self.bus.publish("test", index=index)
                            self.assertEqual(self.bus.last_seq, index + 1)
                            self.assertEqual(len(self.bus.replay()), index + 1)
                    self.assertEqual(connect.call_count, 1)
                    raise RuntimeError("scope exit")
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
        self.assertEqual(self.bus.publish("after").seq, 5)

    def test_scoped_connections_are_thread_local_and_committed_cross_thread(self):
        connections, errors = [], []
        def publish():
            try:
                with self.bus.keep_open() as connection:
                    connections.append(connection)
                    self.bus.publish("worker")
            except Exception as exc:
                errors.append(exc)
        with self.bus.keep_open() as main:
            threads = [threading.Thread(target=publish) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(5)
                self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(len({id(item) for item in [main, *connections]}), 5)
            self.assertFalse(main.in_transaction)
            self.assertEqual(self.bus.last_seq, 4)
            self.assertEqual(EventBus.open_existing(self.bus.path).last_seq, 4)

    def test_failed_event_transaction_does_not_poison_reused_connection(self):
        import sqlite3
        with self.bus.keep_open() as connection:
            connection.execute("CREATE TRIGGER reject_event BEFORE INSERT ON events "
                               "WHEN json_extract(NEW.body, '$.kind')='reject' "
                               "BEGIN SELECT RAISE(ABORT, 'controlled rejection'); END")
            with self.assertRaises(sqlite3.IntegrityError):
                self.bus.publish("reject")
            self.assertFalse(connection.in_transaction)
            self.assertEqual(self.bus.publish("accepted").seq, 1)
            self.assertEqual(len(self.bus.replay()), 1)

    def test_chat_turn_connection_keeps_committed_events_visible(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            bus = EventBus(Path(tmp) / "events.db", "chat")
            with bus.keep_open() as anchor:
                bus.publish("user.message", text="hello")
                self.assertFalse(anchor.in_transaction)
                self.assertEqual(EventBus.open_existing(bus.path).last_seq, 1)
            with self.assertRaises(sqlite3.ProgrammingError):
                anchor.execute("SELECT 1")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bus = EventBus(self.root / "events.sqlite3", "stream-test")

    def context(self, run_id="test", *, bus=None):
        config = TrinaConfig().with_overrides(run__workspace=str(self.root / "runs"),
                                            audit__dir=str(self.root / "logs"),
                                            report__output_dir=str(self.root / "reports"))
        audit = AuditLog.open(config.audit_dir, run_id=run_id, resume=False)
        guard = ScopeGuard(config.scope, audit=audit)
        return ToolContext(config=config, guard=guard, audit=audit, state=RunState(run_id, "127.0.0.1"),
                           http=HttpClient(guard), workspace=config.workspace_dir / run_id, event_bus=bus or self.bus)

    def test_concurrent_publish_is_ordered_and_payload_is_a_snapshot(self):
        seen = []
        self.bus.subscribe(lambda event: seen.append(event.seq))
        threads = [threading.Thread(target=lambda: [self.bus.publish("test", number=i) for i in range(15)]) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(seen, list(range(1, 61)))
        data = {"nested": {"token": "do-not-persist", "values": [1]}}
        event = self.bus.publish("snapshot", data=data)
        data["nested"]["values"].append(2)
        self.assertEqual(event.payload["data"]["nested"]["values"], [1])
        self.assertNotIn("do-not-persist", json.dumps(event.to_dict()))

    def test_deep_checkpoint_data_is_preserved_and_redaction_is_idempotent(self):
        data = {"child": {"child": {"child": {"child": {"child": {"child": {"port": 80, "password": "secret"}}}}}}}
        first = self.bus.publish("snapshot", data=data)
        second = self.bus.publish("snapshot", **first.payload)
        self.assertEqual(first.payload, second.payload)
        self.assertNotIn("max-depth", json.dumps(second.payload))
        self.assertNotIn('"secret"', json.dumps(second.payload))

    def test_acknowledged_cursor_survives_reopen_unacked_delivery_repeats(self):
        for i in range(5):
            self.bus.publish("test", number=i)
        consumer = self.bus.subscribe(name="ui")
        self.assertEqual([event.seq for event in consumer.poll(limit=2)], [1, 2])
        consumer.ack()
        self.assertEqual([event.seq for event in consumer.poll(limit=2)], [3, 4])
        consumer.close()
        resumed = EventBus.open_existing(self.bus.path).subscribe(name="ui")
        self.assertEqual([event.seq for event in resumed.poll()], [3, 4, 5])
        resumed.ack()
        reopened = EventBus.open_existing(self.bus.path)
        reopened.publish("test", number=5)
        self.assertEqual([event.seq for event in reopened.subscribe(name="ui").poll()], [6])

    def test_replay_to_live_handoff_has_no_gap_and_failure_can_retry(self):
        self.bus.publish("before")
        inside, release = threading.Event(), threading.Event()
        seen = []
        def receive(event):
            if event.seq == 1:
                inside.set()
                self.assertTrue(release.wait(5))
            seen.append(event.seq)
        subscribing = threading.Thread(target=lambda: self.bus.subscribe(receive))
        subscribing.start()
        self.assertTrue(inside.wait(5))
        self.bus.publish("during")
        release.set()
        subscribing.join(5)
        self.bus.publish("after")
        self.assertEqual(seen, [1, 2, 3])
        failed = []
        def broken(event):
            if not failed:
                failed.append(event.seq)
                raise ValueError("重试")
            failed.append(event.seq)
        subscription = self.bus.subscribe(broken, after=3)
        self.bus.publish("retry")
        self.bus.publish("next")
        self.assertEqual(failed, [4, 4, 5])
        self.assertEqual(subscription.cursor, 5)
        self.assertTrue(self.bus.errors)

    def test_cross_process_wait_and_filtered_cursor(self):
        consumer = self.bus.subscribe(kinds=("other.*",), name="filtered")
        self.bus.publish("unrelated")
        self.assertEqual(consumer.poll(), [])
        consumer.ack()
        self.assertEqual(consumer.cursor, 1)
        process = multiprocessing.get_context("spawn").Process(target=_publish_in_process, args=(str(self.bus.path),))
        process.start()
        try:
            batch = consumer.poll(timeout=10)
            self.assertEqual([event.kind for event in batch], ["other.process"])
        finally:
            process.join(10)
            if process.is_alive():
                process.terminate()
                process.join()
        self.assertEqual(process.exitcode, 0)

    def test_identity_and_invalid_cursor_are_rejected(self):
        with self.assertRaises(ValueError):
            EventBus(self.bus.path, "other-stream")
        with self.assertRaises(ValueError):
            self.bus.subscribe(after=1)
        with self.assertRaises(FileNotFoundError):
            EventBus.open_existing(self.root / "missing.sqlite3")

    def test_tool_success_invalid_exception_and_timeout_have_one_terminal(self):
        ctx, registry = self.context(), ToolRegistry([_EventTool()])
        self.assertTrue(registry.execute("event_test", {"mode": "ok"}, ctx).ok)
        self.assertFalse(registry.execute("event_test", {}, ctx).ok)
        self.assertFalse(registry.execute("missing", {}, ctx).ok)
        self.assertFalse(registry.execute("event_test", {"mode": "crash"}, ctx).ok)
        self.assertFalse(registry.execute("event_test", {"mode": "late"}, ctx, timeout=.03).ok)
        time.sleep(.2)
        events = self.bus.replay()
        calls = {}
        for event in events:
            if event.kind.startswith("tool."):
                calls.setdefault(event.call_id, []).append(event)
        self.assertEqual(len(calls), 5)
        for call in calls.values():
            self.assertEqual(call[0].kind, "tool.requested")
            self.assertEqual(call[-1].kind, "tool.finished")
            self.assertEqual(sum(event.kind == "tool.finished" for event in call), 1)
        self.assertEqual([event.payload["status"] for event in events if event.kind == "tool.finished"],
                         ["completed", "invalid", "invalid", "failed", "timed_out"])
        self.assertNotIn("LATE", json.dumps([event.to_dict() for event in events]))
        self.assertTrue(ctx.audit.verify()[0])

    def test_lease_expiry_cancellation_and_runtime_error_have_distinct_terminals(self):
        ctx, registry = self.context(), ToolRegistry([_EventTool()])
        for mode, expected in (("expired", "timed_out"), ("cancelled", "cancelled"), ("unrelated", "failed")):
            with self.subTest(mode=mode):
                result = registry.execute("event_test", {"mode": mode}, ctx, call_id=mode, timeout=5)
                self.assertFalse(result.ok)
                if expected != "failed":
                    self.assertEqual(result.category, expected)
                events = [e for e in self.bus.replay(kinds=("tool.finished", "tool.output")) if e.call_id == mode]
                self.assertEqual([(e.kind, e.payload.get("status")) for e in events], [("tool.finished", expected)])
                self.assertEqual(events[0].payload["category"], result.category)
        self.assertTrue(ctx.audit.verify()[0])

    def test_cli_outer_tool_timeout_has_one_timed_out_receipt(self):
        from trina.cli import main

        config = self.root / "config.yaml"
        config.write_text("llm:\n  backend: replay\n  tool_protocol: native\nrun:\n  tool_timeout: 1\n",
                          encoding="utf-8")
        replay = self.root / "replay.json"
        replay.write_text(json.dumps([
            {"tool_calls": [{"id": "sleep", "name": "terminal_exec", "arguments": {
                "argv": [sys.executable, "-c", "import time; time.sleep(2.5)"], "cwd": "run", "timeout": 10,
            }}]},
            {"tool_calls": [{"id": "done", "name": "finish", "arguments": {"summary": "回放结束"}}]},
        ]), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["run", "--config", str(config), "--target", str(self.root), "--goal", "验证本地 Python 脚本超时",
                  "--backend", "replay", "--replay", str(replay), "--max-steps", "3", "--no-report"])
        (stream,) = (self.root / "runs").glob("*/events.sqlite3")
        events = EventBus.open_existing(stream).replay(kinds=("tool.started", "tool.finished"))
        self.assertEqual([(e.kind, e.call_id) for e in events], [("tool.started", "sleep"), ("tool.finished", "sleep")])
        self.assertEqual(events[-1].payload["tool"], "terminal_exec")
        self.assertEqual(events[-1].payload["status"], "timed_out")
        self.assertEqual(events[-1].payload["category"], "timed_out")
        self.assertFalse(events[-1].payload["ok"])

    def test_external_stdout_and_stderr_arrive_before_process_completion(self):
        from trina.tools.workspace import TerminalExec
        ctx = self.context()
        live, done, errors = threading.Event(), threading.Event(), []
        self.bus.subscribe(lambda event: live.set() if event.kind == "tool.output" and "FIRST" in event.payload.get("delta", "") else None)
        def execute():
            try:
                result = ToolRegistry([TerminalExec()]).execute("terminal_exec", {
                    "argv": [sys.executable, "-u", "-c", "import time,sys; print('FIRST'); time.sleep(.4); print('ERR', file=sys.stderr); print('LAST')"],
                    "timeout": 5, "cwd": "run"}, ctx)
                self.assertTrue(result.ok, result.error)
                self.assertIn("LAST", result.data["stdout"])
            except BaseException as exc:
                errors.append(exc)
            finally:
                done.set()
        thread = threading.Thread(target=execute)
        thread.start()
        try:
            self.assertTrue(live.wait(5))
            self.assertFalse(done.is_set(), "首个 stdout 必须在命令结束前可见")
        finally:
            thread.join(10)
        self.assertFalse(errors, errors)
        outputs = [event for event in self.bus.replay() if event.kind == "tool.output"]
        self.assertTrue(any(event.payload.get("stream") == "stderr" for event in outputs))
        from trina.command_output import read_command_record
        finished = self.bus.replay(kinds=("tool.finished",))[-1].payload
        key = finished["data"]["evidence_id"]
        self.assertEqual(Path(finished["artifact_ref"]), ctx.workspace / (key + ".json"))
        stdout, stderr = read_command_record(ctx.workspace, key, finished["metadata"]["command_output"]["sha256"])
        self.assertIn("FIRST", stdout)
        self.assertIn("LAST", stdout)
        self.assertIn("ERR", stderr)

    def test_foreground_and_background_tool_outputs_decode_windows_code_page(self):
        from unittest.mock import patch
        from trina.tools.terminal import TerminalStart, TerminalStatus
        from trina.tools.workspace import TerminalExec

        ctx = self.context()
        jobs = ctx.extra["background_jobs"]
        self.addCleanup(jobs.close)
        registry = ToolRegistry([TerminalExec(), TerminalStart(), TerminalStatus()])
        stdout, stderr = "编译完成 ✓", "请按任意键继续. . ."
        argv = [sys.executable, "-c", "import sys; "
                f"sys.stdout.buffer.write({stdout.encode('utf-8')!r}); "
                f"sys.stderr.buffer.write({stderr.encode('cp936')!r})"]

        with patch("trina.process_output._windows_legacy_encoding", return_value="cp936"):
            result = registry.execute("terminal_exec", {"argv": argv, "cwd": "run"}, ctx)
            self.assertTrue(result.ok, result.error)
            self.assertEqual((result.data["stdout"], result.data["stderr"]), (stdout, stderr))
            started = registry.execute("terminal_start", {"argv": argv}, ctx)
            self.assertTrue(started.ok, started.error)
            job_id = started.data["job_id"]
            jobs.wait(job_id, 5)
            snapshot = registry.execute("terminal_status", {"job_id": job_id}, ctx)

        job = snapshot.data["jobs"][0]
        self.assertEqual((job["stdout_tail"], job["stderr_tail"]), (stdout, stderr))
        for kind in ("tool.output", "job.output"):
            events = self.bus.replay(kinds=(kind,))
            for stream, expected in (("stdout", stdout), ("stderr", stderr)):
                visible = "".join(event.payload["delta"] for event in events if event.payload["stream"] == stream)
                self.assertEqual(visible, expected)

    def test_recovery_marks_open_call_interrupted_without_reexecuting(self):
        self.bus.publish("tool.requested", call_id="lost", tool="terminal_exec", params={"argv": ["never-run"]})
        self.bus.publish("job.started", call_id="lost-job", tool="terminal_start", params={"argv": ["never-run"]})
        reopened = EventBus.open_existing(self.bus.path)
        reopened.interrupt_open_calls()
        reopened.interrupt_open_calls()
        finished = reopened.replay(kinds=("tool.finished",))
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0].payload["status"], "interrupted")
        jobs = reopened.replay(kinds=("job.finished",))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].payload["status"], "interrupted")

    def test_real_command_timeout_is_terminal_and_background_close_finishes_stream(self):
        from trina.tools.workspace import TerminalExec
        from trina.tools.terminal import TerminalStart
        ctx = self.context()
        registry = ToolRegistry([TerminalExec(), TerminalStart()])
        # Windows 高负载时解释器启动可能超过 200 ms。保留首段输出断言，确保内层先超时。
        result = registry.execute("terminal_exec", {
            "argv": [sys.executable, "-S", "-u", "-c", "import time; print('BEFORE'); time.sleep(10)"],
            "timeout": 1, "cwd": "run"}, ctx, timeout=5)
        self.assertFalse(result.ok)
        self.assertEqual(result.category, "timed_out")
        terminal = self.bus.replay(kinds=("tool.finished",))[-1]
        self.assertEqual(terminal.payload["status"], "timed_out")
        self.assertIn("BEFORE", result.data["stdout"])
        jobs = ctx.extra["background_jobs"]
        self.addCleanup(jobs.close)
        started = registry.execute("terminal_start", {
            "argv": [sys.executable, "-u", "-c", "import time; print('STARTED'); time.sleep(10)"],
            "timeout": 10}, ctx)
        self.assertTrue(started.ok, started.error)
        count, elapsed = jobs.running_activity()
        self.assertEqual(count, 1)
        self.assertGreaterEqual(elapsed, 0)
        jobs.close()
        self.assertEqual(jobs.running_activity(), (0, 0.0))
        high_water = self.bus.last_seq
        time.sleep(.05)
        self.assertEqual(self.bus.last_seq, high_water)
        events = self.bus.replay(kinds=("job.*",))
        self.assertEqual(events[0].kind, "job.started")
        self.assertEqual(events[-1].kind, "job.finished")
        self.assertEqual(events[-1].payload["status"], "cancelled")
        self.assertEqual(sum(event.kind == "job.finished" for event in events), 1)

    def test_task_native_prose_and_final_are_visible_with_paired_model_events(self):
        from trina.brain.agent import PentestAgent
        from trina.config import LLMConfig
        from trina.llm import LLMResponse
        from trina.llm.base import ToolCall
        from trina.llm.replay_backend import ReplayBackend
        backend = ReplayBackend(LLMConfig(backend="replay"))
        backend.supports_native_tools = True
        replies = [
            LLMResponse(text="先检查服务。", tool_calls=[ToolCall("c1", "event_test", '{"mode":"ok"}')]),
            LLMResponse(tool_calls=[ToolCall("c2", "finish", '{"summary":"检查完成。"}')]),
        ]
        backend.complete_messages = lambda *_args, **_kwargs: replies.pop(0)
        agent = PentestAgent(self.context().config, backend=backend, registry=ToolRegistry([_EventTool()]), event_bus=self.bus)
        agent.run("127.0.0.1", max_steps=3, run_id="native-test")
        events = self.bus.replay()
        self.assertEqual([event.payload["text"] for event in events if event.kind == "assistant.message"],
                         ["先检查服务。", "检查完成。"])
        starts = [event.payload["request_id"] for event in events if event.kind == "model.started"]
        finishes = [event.payload["request_id"] for event in events if event.kind == "model.finished"]
        self.assertEqual(starts, finishes)
        self.assertEqual(len(starts), 2)

    def test_model_error_projects_immediately_and_replays_once_without_losing_draft(self):
        from prompt_toolkit.application.current import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        from trina.console_ui import EnhancedConsoleInput
        from trina.events import ModelEventStream
        from trina.llm import LLMResponse, LLMStreamEvent
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            editor = EnhancedConsoleInput(status=lambda: "ready", running=lambda: True, dynamic_values=lambda *_: (), plain=True)
            editor.buffer.text = "保留我的补充"
            view = EventTranscript(editor.write, editor=editor)
            self.bus.subscribe(view.consume)
            stream = ModelEventStream(self.bus.publish)
            stream.on_event(LLMStreamEvent("error", delta="HTTP 403: forbidden"))
            self.assertIn("HTTP 403", "".join(editor._chunks))
            self.assertEqual(self.bus.replay()[-1].kind, "model.error")
            stream.finish(LLMResponse(ok=False, error="HTTP 403: forbidden"))
            self.assertEqual("".join(editor._chunks).count("HTTP 403"), 1)
            self.assertEqual(editor.buffer.text, "保留我的补充")
            live = "".join(editor._chunk_text(chunk, 90) for chunk in editor._chunks)
            editor.clear_transcript()
            replay = EventTranscript(editor.write, editor=editor)
            for event in self.bus.replay():
                replay.consume(event)
            self.assertEqual("".join(editor._chunk_text(chunk, 90) for chunk in editor._chunks), live)

    def test_cli_consumer_replays_then_resumes_without_executing_tools(self):
        from trina.cli import build_parser
        self.bus.publish("tool.requested", call_id="one", tool="never-execute")
        parser = build_parser()
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            args = parser.parse_args(["events", str(self.bus.path), "--json", "--consumer", "cli"])
            self.assertEqual(args.func(args), 0)
            self.assertEqual(args.func(args), 0)
            self.bus.publish("test.next")
            self.assertEqual(args.func(args), 0)
        self.assertEqual([json.loads(line)["seq"] for line in stream.getvalue().splitlines()], [1, 2])

    def test_cli_run_uses_tool_windows_and_plain_final_text(self):
        from trina.cli import build_parser
        from trina.config import LLMConfig
        from trina.llm import LLMResponse
        from trina.llm.replay_backend import ReplayBackend
        backend = ReplayBackend(LLMConfig(backend="replay"))
        responses = [LLMResponse(text=json.dumps({"action": "event_test", "params": {"mode": "ok"}})),
                     LLMResponse(text=json.dumps({"final": {"summary": "服务检查完成。"}}))]
        backend.complete_messages = lambda *_args, **_kwargs: responses.pop(0)
        args = build_parser().parse_args(["run", "--target", "127.0.0.1", "--max-steps", "2", "--no-report"])
        stream = io.StringIO()
        with patch("trina.cli.build_config", return_value=self.context().config), \
             patch("trina.llm.make_backend", return_value=backend), \
             patch("trina.tools.build_registry", return_value=ToolRegistry([_EventTool()])), \
             contextlib.redirect_stdout(stream):
            self.assertEqual(args.func(args), 0)
        output = stream.getvalue()
        self.assertIn("event_test · 完成", output)
        self.assertIn("─── Output ───", output)
        self.assertIn("原始输出", output)
        self.assertIn("服务检查完成。", output)
        self.assertNotIn("[Trina] 输出", output)
        self.assertNotIn("[1/2]", output)

    def test_tool_window_updates_in_place_and_replay_matches_live(self):
        from prompt_toolkit.application.current import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        from trina.console_ui import EnhancedConsoleInput
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            editor = EnhancedConsoleInput(status=lambda: "ready", running=lambda: True, dynamic_values=lambda *_: (), plain=True)
            editor.buffer.text = "尚未发送"
            view = EventTranscript(editor.write, editor=editor)
            self.bus.subscribe(view.consume)
            self.bus.publish("assistant.message", text="先检查输入。", final=True, message_id="m1")
            self.bus.publish("tool.requested", call_id="one", tool="terminal_exec", params={"argv": ["python", "-V"]})
            self.bus.publish("tool.started", call_id="one", tool="terminal_exec")
            running = editor._chunk_text(editor._chunks[-1], 90)
            self.assertLess(running.index("python -V"), running.index("─── Output"))
            self.bus.publish("tool.output", call_id="one", stream="stdout", delta="Python ")
            self.bus.publish("tool.output", call_id="one", stream="stdout", delta="3.11")
            self.bus.publish("tool.finished", call_id="one", tool="terminal_exec", status="completed", ok=True,
                             duration=.2, data={"stdout": "Python 3.11", "exit_code": 0})
            self.bus.publish("assistant.message", text="检查完成。", final=True, message_id="m2")
            self.assertEqual(len(editor._chunks), 3)
            self.assertEqual(editor.buffer.text, "尚未发送")
            live = "".join(editor._chunk_text(chunk, 90) for chunk in editor._chunks)
            self.assertEqual(live.count("shell · 完成"), 1)
            self.assertNotIn("terminal_exec", live)
            self.assertLess(live.index("python -V"), live.index("─── Output"))
            self.assertLess(live.index("─── Output"), live.index("Python 3.11"))
            self.assertNotIn("[Trina] 输出", live)
            editor.clear_transcript()
            replay = EventTranscript(editor.write, editor=editor)
            for event in self.bus.replay():
                replay.consume(event)
                replay.consume(event)  # 续流重复投递按 stream/seq 去重。
            self.assertEqual("".join(editor._chunk_text(chunk, 90) for chunk in editor._chunks), live)

    def test_silent_tools_and_replay_preserve_model_notes_without_inserting_summaries(self):
        live = []
        self.bus.subscribe(EventTranscript(live.append).consume)
        self.bus.publish("user.message", text="检查项目")
        self.bus.publish("model.started", request_id="a")
        self.bus.publish("assistant.message", text="先看入口文件。", final=True, message_id="a")
        self.bus.publish("tool.finished", call_id="with-note", tool="read", status="completed")
        self.bus.publish("model.started", request_id="b")
        self.bus.publish("job.finished", call_id="job", tool="job", status="completed")
        self.bus.publish("tool.finished", call_id="worker", worker_id="other", tool="edit", status="completed")
        for i in range(3):
            self.bus.publish("tool.finished", call_id=f"r-{i}", tool="workspace_read", status="completed")
        self.assertNotIn("工具进度", "".join(live))
        self.bus.publish("tool.finished", call_id="shell", tool="terminal_exec", status="timed_out")
        self.assertIn("超时", live[-1])
        self.assertNotIn("工具进度", "".join(live))
        self.assertEqual("".join(live).count("先看入口文件。"), 1)
        replayed = []
        view = EventTranscript(replayed.append)
        for event in self.bus.replay():
            view.consume(event)
            view.consume(event)
        self.assertEqual(live, replayed)

    def test_read_cards_show_source_and_only_long_results_offer_expansion(self):
        from prompt_toolkit.application.current import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        from trina.console_ui import EnhancedConsoleInput

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            editor = EnhancedConsoleInput(status=lambda: "ready", running=lambda: True, dynamic_values=lambda *_: (), plain=True)
            view = EventTranscript(editor.write, editor=editor)
            self.bus.subscribe(view.consume)
            source = "\n".join(f"{i:02d} | value = {i}" for i in range(1, 13))
            data = {"path": "sample.py", "text": source, "total_lines": 12}
            self.bus.publish("tool.started", call_id="r", tool="workspace_read",
                             params={"path": "sample.py", "root": "project", "start_line": 1, "line_count": 12})
            self.bus.publish("tool.finished", call_id="r", tool="workspace_read", status="completed", data=data)
            card = editor._chunk_text(editor._chunks[0], 90)
            for line in source.splitlines():
                self.assertIn(line, card)
            self.assertIn("sample.py  第 1 行起  最多 12 行", card)
            for extra in ("Ctrl+O", "Ctrl+Y", "total_lines", "省略", "\\n", '"path"'):
                self.assertNotIn(extra, card)
            self.assertEqual(self.bus.replay(kinds=("tool.finished",))[0].payload["data"], data)

            stdout = "\n".join(f"sample-{i:02d}" for i in range(20))
            self.bus.publish("tool.finished", call_id="s", tool="terminal_exec", status="completed",
                             data={"stdout": stdout})
            self.bus.publish("tool.finished", call_id="tiny", tool="read", status="completed", data={"text": "ok"})
            editor.transcript_control.create_content(90, 60)
            preview = editor._chunk_text(editor._chunks[1], 90)
            self.assertIn("省略 8 行", preview)
            self.assertIn("sample-19", preview)
            self.assertNotIn("sample-09", preview)
            self.assertTrue(editor._tool_action(copy=False))
            self.assertIn("sample-09", editor._chunk_text(editor._chunks[1], 90))
            self.assertFalse(editor._chunks[-1].tool_card.expanded)

    def test_tool_output_preview_keeps_the_ends_and_preserves_original_events(self):
        from prompt_toolkit.application.current import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        from trina.console_ui import EnhancedConsoleInput

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            editor = EnhancedConsoleInput(status=lambda: "ready", running=lambda: True, dynamic_values=lambda *_: (), plain=True)
            view = EventTranscript(editor.write, editor=editor)
            self.bus.subscribe(view.consume)
            stdout = "\n".join(f"build row {index:04d}" for index in range(600))
            stderr = "\n".join(f"notice {index:04d}" for index in range(100))
            self.bus.publish("tool.started", call_id="build", tool="terminal_exec")
            self.bus.publish("tool.output", call_id="build", stream="stdout", delta=stdout[:2400])
            self.bus.publish("tool.output", call_id="build", stream="stdout", delta=stdout[2400:])
            self.bus.publish("tool.output", call_id="build", stream="stderr", delta=stderr)
            self.bus.publish("tool.finished", call_id="build", tool="terminal_exec", status="completed",
                             data={"stdout": "", "stderr": "", "exit_code": 0}, artifact_ref="artifacts/build.log")

            self.assertEqual(len(editor._chunks), 1)
            card = editor._chunk_text(editor._chunks[0], 90)
            for expected in ("build row 0000", "build row 0599", "notice 0000", "notice 0099",
                             "中间输出已折叠", "artifacts/build.log"):
                self.assertIn(expected, card)
            self.assertNotIn("build row 0300", card)
            self.assertNotIn("notice 0051", card)
            output = self.bus.replay(kinds=("tool.output",))
            self.assertEqual(output[0].payload["delta"] + output[1].payload["delta"], stdout)
            self.assertEqual(output[2].payload["delta"], stderr)

            self.bus.publish("tool.finished", call_id="snapshot", tool="terminal_exec", status="completed",
                             data={"stdout": stdout, "exit_code": 0})
            finished = editor._chunk_text(editor._chunks[-1], 90)
            self.assertIn("build row 0599", finished)
            self.assertIn("查看运行事件的 JSON 记录", finished)
            self.assertNotIn("build row 0300", finished)

    def test_commander_consumes_live_facts_before_worker_terminal(self):
        from trina.swarm import SwarmRuntime, TaskSpec
        config = self.context().config
        produced, release = threading.Event(), threading.Event()
        runtime = None
        errors = []
        def execute(worker, task, run_id, hints, registry):
            ctx = self.context(run_id, bus=runtime.event_bus)
            ctx.extra.update(intent_id=task.id, worker_id=worker.id)
            ToolRegistry([_EventTool()]).execute("event_test", {"mode": "ok"}, ctx)
            produced.set()
            self.assertTrue(release.wait(10))
            ctx.state.status = "success"
            return ctx.state
        runtime = SwarmRuntime(config, [TaskSpec("main", "127.0.0.1", "识别服务")], max_workers=1, executor=execute)
        events = runtime.event_bus.subscribe(kinds=("coordination.facts.published",))
        def run():
            try:
                runtime.run()
            except BaseException as exc:
                errors.append(exc)
        thread = threading.Thread(target=run)
        thread.start()
        try:
            self.assertTrue(produced.wait(5))
            self.assertTrue(events.poll(timeout=5))
            self.assertEqual(runtime.records["main"].status, "running")
            self.assertTrue(runtime.coordination.facts)
            self.assertTrue(any(row["kind"] == "tool" for row in runtime.coordination.traces))
        finally:
            release.set()
            thread.join(10)
        self.assertFalse(errors, errors)
        self.assertEqual(runtime.records["main"].status, "completed")

    def test_commander_recovers_durable_checkpoint_ahead_of_json_file(self):
        from trina.swarm import SwarmRuntime, TaskSpec
        config = self.context().config
        runtime = SwarmRuntime(config, [TaskSpec("a", "127.0.0.1", "识别服务")], max_workers=1)
        runtime._save()
        old = runtime.checkpoint.read_text(encoding="utf-8")
        runtime.records["a"].result = {"password": "runtime-secret"}
        runtime.add_task(TaskSpec("b", "127.0.0.1", "验证服务", depends_on=("a",)))
        runtime.checkpoint.write_text(old, encoding="utf-8")
        restored = SwarmRuntime.resume(config, runtime.checkpoint)
        self.assertEqual({task.id for task in restored.tasks}, {"a", "b"})
        self.assertEqual(restored.coordination.todo["b"]["status"], "waiting")
        self.assertEqual(restored.records["a"].result["password"], "runtime-secret")
        self.assertNotIn("runtime-secret", json.dumps([event.to_dict() for event in runtime.event_bus.replay()]))

    def test_live_credential_identity_matches_final_state_and_public_events_are_redacted(self):
        from trina.swarm import SwarmRuntime, TaskSpec
        from trina.state import Credential
        runtime = SwarmRuntime(self.context().config, [TaskSpec("main", "127.0.0.1", "验证服务")], max_workers=1)
        record = runtime.records["main"]
        record.status, record.worker_id, record.attempt = "running", "worker-1", 1
        state = RunState(f"{runtime.run_id}-main-1", "127.0.0.1")
        state.credentials.append(Credential(service="http", target="127.0.0.1", username="user",
                                            password="runtime-secret", verified=True))
        runtime.event_bus.publish("state.updated", run_id=state.run_id, task_id="main", worker_id="worker-1", state=state.to_dict())
        runtime._consume_events()
        facts = [row for row in runtime.coordination.facts.values() if row["kind"] == "credential"]
        self.assertEqual(facts[0]["payload"]["password"], "runtime-secret")
        self.assertEqual(runtime.coordination.publish_state("main", state), [])
        self.assertNotIn("runtime-secret", json.dumps([event.to_dict() for event in runtime.event_bus.replay()]))

    def test_commander_drains_backlog_before_settling_a_worker(self):
        from trina.swarm import SwarmRuntime, TaskSpec
        runtime = SwarmRuntime(self.context().config, [TaskSpec("main", "127.0.0.1", "识别服务")], max_workers=1)
        record = runtime.records["main"]
        record.status, record.worker_id, record.attempt = "running", "worker-1", 1
        # 批次边界前有大量模型增量，工具终态不能留到任务完成后才消费。
        event = runtime.event_bus.publish("model.text_delta", delta="x")
        import sqlite3
        with sqlite3.connect(runtime.event_bus.path) as db:
            db.executemany("INSERT INTO events(body) VALUES (?)", [(json.dumps({
                key: value for key, value in event.to_dict().items() if key != "seq"}),)] * 1005)
        runtime.event_bus.publish("tool.finished", task_id="main", worker_id="worker-1",
                                  run_id=f"{runtime.run_id}-main-1", call_id="last", tool="event_test", ok=True,
                                  status="completed", summary="尾部观察")
        runtime._consume_events()
        self.assertEqual(runtime._commander_events.cursor, runtime.event_bus.last_seq)
        self.assertTrue(any(row.get("summary") == "尾部观察" for row in runtime.coordination.traces))
