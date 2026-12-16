"""纯 Python pi-agent-core 内核抽象单测：生命周期事件流、Steering 批内打断与 FollowUp 尾随续跑。"""
from __future__ import annotations

import unittest

from trina.brain.runtime import RETRY, ActionOutcome, AgentRuntime
from trina.llm.base import LLMResponse, ToolCall
from trina.pi_core import PiEvent, PiEventStream


class TestPiCore(unittest.TestCase):
    def test_event_stream_subscribe_unsubscribe_and_isolation(self) -> None:
        stream = PiEventStream(max_history=4)
        seen: list[str] = []
        unsub = stream.subscribe(lambda ev: seen.append(ev.type))
        stream.subscribe(lambda ev: (_ for _ in ()).throw(RuntimeError("boom")))
        stream.emit("agent_start", turn=0)
        stream.emit("turn_start", turn=1)
        unsub()
        stream.emit("agent_end", turn=1)
        self.assertEqual(seen, ["agent_start", "turn_start"])
        self.assertEqual([e.type for e in stream.history], ["agent_start", "turn_start", "agent_end"])

    def test_history_limit_does_not_limit_delivery(self) -> None:
        for limit in (0, 2):
            with self.subTest(limit=limit):
                stream = PiEventStream(max_history=limit)
                received = []
                unsubscribe = stream.subscribe(received.append)
                for turn in (1, 2, 3):
                    stream.emit("turn_start", turn=turn)
                self.assertEqual([e.turn for e in received], [1, 2, 3])
                self.assertEqual([e.turn for e in stream.history], [2, 3] if limit else [])
                unsubscribe()
                unsubscribe()
                stream.emit("agent_end", turn=3)
                self.assertEqual(len(received), 3)

    def test_agent_runtime_emits_pi_lifecycle_and_handles_steering_mid_batch(self) -> None:
        messages: list[dict] = [{"role": "user", "content": "start"}]
        executed: list[str] = []
        events: list[PiEvent] = []
        responses = [
            LLMResponse(
                ok=True,
                tool_calls=[
                    ToolCall(id="c1", name="first_tool", arguments="{}"),
                    ToolCall(id="c2", name="second_tool", arguments="{}"),
                ],
            ),
            LLMResponse(ok=True, text="已按转向指令完成。"),
        ]

        runtime: AgentRuntime

        def request(step, rnd):
            return responses[rnd - 1]

        def execute(action, step, resp, *, llm_seconds, call_id=""):
            name = action["action"]
            executed.append(name)
            if name == "first_tool":
                # 模拟用户在第 1 个工具执行期间投递高优转向指令
                runtime.steer("改查 B 目标")
            return ActionOutcome(observation=f"{name}-ok", ok=True)

        runtime = AgentRuntime(
            max_steps=10,
            messages=messages,
            request=request,
            execute=execute,
            decode_text=lambda t: (None, t),
            native=lambda: True,
        )
        runtime.subscribe(events.append)
        outcome = runtime.run()

        self.assertTrue(outcome.stop)
        self.assertEqual(outcome.answer, "已按转向指令完成。")
        # 第 2 个工具被 Steering 跳过，未实际执行
        self.assertEqual(executed, ["first_tool"])
        event_types = [ev.type for ev in events]
        self.assertEqual(event_types[0], "agent_start")
        self.assertEqual(event_types[-1], "agent_end")
        self.assertIn("steering_injected", event_types)
        self.assertTrue(any(m.get("content") == "改查 B 目标" for m in messages))
        self.assertEqual((runtime.rounds, runtime.steps), (2, 1))
        self.assertEqual([e.payload["call_id"] for e in events if e.type == "tool_execution_start"], ["c1"])
        self.assertEqual([(e.payload["call_id"], e.payload["ok"]) for e in events if e.type == "tool_execution_end"],
                         [("c1", True), ("c2", False)])
        self.assertEqual([m["tool_call_id"] for m in messages if m["role"] == "tool"], ["c1", "c2"])
        self.assertIn("未执行", messages[3]["content"])
        self.assertEqual(messages[4], {"role": "user", "content": "改查 B 目标"})

    def test_steer_preserves_submitted_parallel_group(self) -> None:
        """已提交的一组按原序收齐结果，下一组不再发出。"""
        calls = [ToolCall(f"c{i}", "read", "{}") for i in (1, 2, 3)]
        responses = iter([LLMResponse(tool_calls=calls), LLMResponse(text="done")])
        submitted, completed, messages = [], [], []

        def submit(action, step, response, *, call_id, **kwargs):
            submitted.append(call_id)

            def collect():
                completed.append(call_id)
                if call_id == "c1":
                    self.assertEqual(submitted, ["c1", "c2"])
                    runtime.steer("只汇总已读内容")
                return ActionOutcome(observation=call_id)

            return collect

        runtime = AgentRuntime(max_steps=5, messages=messages, request=lambda *_: next(responses),
                               execute=lambda *_a, **_kw: self.fail("不应串行执行"),
                               start_execute=submit, can_parallel=lambda _: True, parallel_limit=2,
                               decode_text=lambda _: None, native=lambda: True)
        runtime.run()
        self.assertEqual(submitted, ["c1", "c2"])
        self.assertEqual(completed, submitted)
        self.assertEqual(runtime.steps, 2)
        receipts = [m for m in messages if m["role"] == "tool"]
        self.assertEqual([m["tool_call_id"] for m in receipts], ["c1", "c2", "c3"])
        self.assertIn("未执行", receipts[-1]["content"])

    def test_followup_queue_continues_without_restarting_agent(self) -> None:
        messages: list[dict] = [{"role": "user", "content": "q1"}]
        events: list[PiEvent] = []
        responses = [
            LLMResponse(ok=True, text="answer-1"),
            LLMResponse(ok=True, text="answer-2"),
        ]
        runtime = AgentRuntime(
            max_steps=5,
            messages=messages,
            request=lambda step, rnd: responses[rnd - 1],
            execute=lambda *a, **kw: ActionOutcome(),
            decode_text=lambda t: (None, t),
            native=lambda: True,
        )
        runtime.subscribe(events.append)
        runtime.follow_up("继续做第二步")
        outcome = runtime.run()
        self.assertEqual(outcome.answer, "answer-2")
        self.assertIn("followup_injected", [e.type for e in events])
        self.assertTrue(any(m.get("content") == "继续做第二步" for m in messages))
        self.assertEqual((runtime.rounds, runtime.steps), (2, 0))
        self.assertEqual([e.type for e in events].count("agent_start"), 1)
        self.assertEqual([e.type for e in events].count("agent_end"), 1)

    def test_retry_and_followup_share_round_budget(self) -> None:
        requests = []
        replies = iter([RETRY, LLMResponse(text="draft")])

        def request(step, turn):
            requests.append((step, turn))
            return next(replies)

        runtime = AgentRuntime(max_steps=2, messages=[], request=request,
                               execute=lambda *_a, **_kw: self.fail("无工具调用"),
                               decode_text=lambda _: None, native=lambda: True)
        runtime.follow_up("再检查一遍")
        runtime.run()
        self.assertEqual(requests, [(1, 1), (1, 2)])
        self.assertEqual((runtime.rounds, runtime.steps), (2, 0))
        self.assertEqual([e.payload for e in runtime.pi_stream.history if e.type == "turn_end"],
                         [{"retry": True}, {"continued": True}])
        self.assertEqual(runtime.pi_stream.history[-1].type, "agent_end")

    def test_request_exception_closes_lifecycle_and_propagates(self) -> None:
        def fail(*_):
            raise RuntimeError("request failed")

        runtime = AgentRuntime(max_steps=1, messages=[], request=fail, execute=fail,
                               decode_text=lambda _: None, native=lambda: True)
        with self.assertRaisesRegex(RuntimeError, "request failed"):
            runtime.run()
        self.assertEqual([e.type for e in runtime.pi_stream.history],
                         ["agent_start", "turn_start", "message_start", "agent_end"])


if __name__ == "__main__":
    unittest.main()
