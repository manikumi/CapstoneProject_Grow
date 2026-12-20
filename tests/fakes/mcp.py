"""A fake MCP server for tests (task 5.4): records calls, can fail or time out. Nothing leaves the process."""


class FakeMcp:
    def __init__(self, fail: Exception | None = None, reply: str = "ok"):
        self.calls: list[tuple[str, dict]] = []
        self.fail, self.reply = fail, reply

    def call_tool(self, name: str, arguments: dict) -> str:
        self.calls.append((name, dict(arguments)))
        if self.fail:
            raise self.fail
        return {"append_to_google_doc": "Text appended successfully to document.",
                "create_gmail_draft": "Draft created. Draft ID: d1"}.get(name, self.reply)
