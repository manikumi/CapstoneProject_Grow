"""A scripted model client: no network, no real model. Records every call."""
import json

from pydantic import BaseModel

from app.agents.llm import ModelReply, ToolCall


class FakeModel:
    def __init__(self, script: dict[str, list]):
        """`script` maps a role to replies, consumed in order. A reply is a pydantic model or dict (structured
        output), a ModelReply, or a list of (tool name, input) pairs for a tool-use turn."""
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: list[dict] = []

    def create(self, *, role, system, messages, tools=None, schema=None):
        self.calls.append({"role": role, "system": system, "messages": json.dumps(messages, default=str),
                           "tools": tools, "schema": schema})
        queue = self.script.get(role)
        assert queue, f"unexpected model call for role {role}"
        item = queue.pop(0)
        if callable(item):                       # computed from the request, for example to label review ids
            item = item(self.calls[-1]["messages"])
        if isinstance(item, ModelReply):
            return item
        if isinstance(item, list):
            calls = [ToolCall(f"t{len(self.calls)}_{i}", name, args) for i, (name, args) in enumerate(item)]
            return ModelReply("tool_use", "", calls,
                              [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls])
        data = item.model_dump() if isinstance(item, BaseModel) else item
        return ModelReply("end_turn", json.dumps(data))

    @property
    def roles(self) -> list[str]:
        return [c["role"] for c in self.calls]
