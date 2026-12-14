"""纯 Python pi-agent-core 内核抽象单测：生命周期事件流、Steering 批内打断与 FollowUp 尾随续跑。"""
from __future__ import annotations

import unittest

from trina.brain.runtime import ActionOutcome, AgentRuntime
from trina.llm.base import LLMResponse, ToolCall
from trina.pi_core import FollowUpQueue, PiEvent, PiEventStream, SteeringQueue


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


if __name__ == "__main__":
    unittest.main()
