"""Use the same local command replay to compare Trina v0.6.2 evidence projections."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from trina import conversation
from trina.brain.chat import ChatAgent
from trina.config import TrinaConfig
from trina.llm.replay_backend import ReplayBackend
from trina.tools import build_registry


def measure() -> dict[str, int]:
    with tempfile.TemporaryDirectory(prefix="trina-context-replay-") as temporary:
        root = Path(temporary)
        config = TrinaConfig().with_overrides(
            run__workspace=str(root / "runs"),
            audit__dir=str(root / "logs"),
            llm__backend="replay",
            llm__tool_protocol="native",
            llm__context_window=256000,
        )
        backend = ReplayBackend(config.llm)
        labels = [f"fixture-{index:02d}" for index in range(1, 25)]
        backend.script = [
            {"tool_calls": [{"id": f"task-{index:02d}", "name": "shell", "arguments": {
                "argv": [sys.executable, "-c", f"print({label!r})"], "cwd": "run", "timeout": 5,
            }}]} for index, label in enumerate(labels, start=1)
        ] + [{"response": "检查完成"}]

        observed_bytes: list[int] = []
        complete = backend.complete_messages

        def record_request(messages, **options):
            observed_bytes.append(sum(
                len(conversation.encoded({k: v for k, v in row.items() if k != "cache_scope"})) + 1
                for row in messages
            ))
            return complete(messages, **options)

        backend.complete_messages = record_request
        chat = ChatAgent(config, registry=build_registry(["workspace"]), backend=backend,
                         run_id="chat-context-replay")
        try:
            assert chat.ask("检查项目代码并运行本地测试，汇报检查结果。") == "检查完成"
            assert chat.ctx.extra["tool_route"] == "code"
            assert chat.context.epoch == 0
            assert len(chat.state.evidence) == len(labels)
            assert len(observed_bytes) == len(labels) + 1
            for item, label in zip(chat.state.evidence, labels):
                output = json.loads(Path(item["path"]).read_text(encoding="utf-8"))
                assert output["stdout"].strip() == label
                assert output["exit_code"] == 0
            return {
                "requests": len(observed_bytes),
                "verified_outputs": len(chat.state.evidence),
                "state_delta_bytes": chat.context.stats["state_delta_bytes"],
                "cumulative_message_bytes": sum(observed_bytes),
            }
        finally:
            chat.close()


def main() -> None:
    projection = conversation.state_projection

    def list_projection(*args, **kwargs):
        kwargs["evidence_by_digest"] = False
        return projection(*args, **kwargs)

    with patch.object(conversation, "state_projection", list_projection):
        before = measure()
    after = measure()
    assert before["verified_outputs"] == after["verified_outputs"] == 24
    assert after["state_delta_bytes"] < before["state_delta_bytes"]
    print(json.dumps({"list_projection": before, "digest_projection": after}, indent=2))


if __name__ == "__main__":
    main()
