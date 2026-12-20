"""MCP client over SSE (task 5.3). Only the executor module uses it.

It can call two tools: append to a Google Doc and create a Gmail DRAFT. `send_gmail` is not allowed here,
whatever the server offers: this system never sends email.
"""
import asyncio

ALLOWED_TOOLS = {"append_to_google_doc", "create_gmail_draft"}


class McpToolError(Exception):
    """The server reported an error for the tool call."""


def sse_url(address: str) -> str:
    address = address.strip().rstrip("/")
    if not address.startswith(("http://", "https://")):
        address = "https://" + address
    return address if address.endswith("/sse") else address + "/sse"


class McpClient:
    def __init__(self, url: str, token: str, timeout: float = 30.0):
        self.url, self.token, self.timeout = sse_url(url), token, timeout

    def call_tool(self, name: str, arguments: dict) -> str:
        if name not in ALLOWED_TOOLS:
            raise PermissionError(f"tool {name} is not allowed")
        return asyncio.run(asyncio.wait_for(self._call(name, arguments), self.timeout))

    async def _call(self, name: str, arguments: dict) -> str:
        from mcp import ClientSession
        from mcp.client.sse import sse_client
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else None
        async with sse_client(self.url, headers=headers, timeout=self.timeout) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(name, arguments)
        text = " ".join(getattr(c, "text", "") for c in getattr(result, "content", []) or []).strip()
        # mcp 2.x names the field is_error; 1.x named it isError
        if getattr(result, "is_error", False) or getattr(result, "isError", False):
            raise McpToolError(text[:200] or "tool error")
        return text
