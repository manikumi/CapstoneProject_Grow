"""Model clients (task 3.2): Ollama for the agents, Groq for the reviewer; effort per role, structured output.

Agents talk to the `ModelClient` protocol, so tests pass a fake and make no model call.
Every structured output is validated against its pydantic schema before use.
"""
import json
import ssl
import time
from dataclasses import dataclass, field
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

EFFORT = {"orchestrator": "low", "rag": "medium", "reviewer": "medium",
          "labeller": "low", "themes": "high", "confusion": "high", "pulse": "high", "explainer": "high"}
# Which provider serves each role. The reviewer deliberately uses a different one from the agent it checks.
PROVIDER = {role: "ollama" for role in EFFORT} | {"reviewer": "groq"}
MAX_TOKENS = 4000
# Reasoning models spend output tokens on reasoning first, so harder efforts get more room.
TOKEN_LIMIT = {"low": MAX_TOKENS, "medium": 2 * MAX_TOKENS, "high": 3 * MAX_TOKENS}
GROQ_URL = "https://api.groq.com/openai/v1"
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRIES = 4
MAX_WAIT = 30.0
GROQ_MAX_TOKENS = 3000

T = TypeVar("T", bound=BaseModel)


class ModelRefused(Exception):
    """The model declined to answer (stop_reason "refusal"), even after the fallback."""


class InvalidOutput(Exception):
    """The model's output did not match its schema, or was cut off."""


class ModelError(Exception):
    """The provider could not be reached or rejected the request. The message never holds a key or a prompt."""


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class ModelReply:
    stop_reason: str                      # end_turn | tool_use | refusal | max_tokens | ...
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    content: list[dict] = field(default_factory=list)   # assistant blocks, echoed back in the next turn
    input_tokens: int = 0
    output_tokens: int = 0


class ModelClient(Protocol):
    def create(self, *, role: str, system: str, messages: list[dict],
               tools: list[dict] | None = None, schema: type[BaseModel] | None = None) -> ModelReply: ...


def _post(http, url: str, key: str, body: dict, sleep=time.sleep):
    """POST with retries on rate limits, server errors and dropped connections."""
    import httpx
    for attempt in range(RETRIES + 1):
        wait = 2.0 ** attempt
        try:
            response = http.post(url, json=body, headers={"Authorization": f"Bearer {key}"})
        except httpx.TransportError as exc:
            if attempt == RETRIES:
                raise ModelError(f"could not reach the model provider: {type(exc).__name__}") from exc
        else:
            if response.status_code not in RETRY_STATUS or attempt == RETRIES:
                return response
            try:
                wait = min(float(response.headers.get("retry-after", wait)), MAX_WAIT)
            except ValueError:
                pass
        sleep(wait)


def _http(timeout: float):
    import httpx
    # the operating system's certificate store, so that HTTPS inspection software on the machine is trusted
    return httpx.Client(timeout=timeout, verify=ssl.create_default_context())


def _error(provider: str, response) -> ModelError:
    try:
        detail = response.json().get("error", "")
        detail = detail.get("message", "") if isinstance(detail, dict) else str(detail)
    except ValueError:
        detail = ""
    return ModelError(f"{provider} returned HTTP {response.status_code}: {detail[:200]}".rstrip(": "))


def _json_only(text: str) -> str:
    """The JSON object in a reply that may wrap it in a code fence or a sentence."""
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else text


def _ollama_messages(system: str, messages: list[dict]) -> list[dict]:
    """Translate the agents' message blocks into Ollama's chat format."""
    out: list[dict] = [{"role": "system", "content": system}]
    names: dict[str, str] = {}
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            out.append({"role": message["role"], "content": content})
        elif message["role"] == "assistant":
            turn: dict = {"role": "assistant",
                          "content": "".join(b["text"] for b in content if b["type"] == "text")}
            thinking = "".join(b["thinking"] for b in content if b["type"] == "thinking")
            if thinking:
                turn["thinking"] = thinking
            calls = [b for b in content if b["type"] == "tool_use"]
            if calls:
                names.update({b["id"]: b["name"] for b in calls})
                turn["tool_calls"] = [{"function": {"name": b["name"], "arguments": b["input"]}} for b in calls]
            out.append(turn)
        else:
            out.extend({"role": "tool", "tool_name": names.get(b["tool_use_id"], ""), "content": b["content"]}
                       for b in content)
    return out


class OllamaClient:
    """Ollama chat API, either ollama.com (with a key) or a local Ollama server."""

    def __init__(self, api_key: str, model: str, base_url: str = "https://ollama.com", timeout: float = 60.0,
                 http=None):
        self.api_key, self.base_url = api_key, base_url.rstrip("/")
        # "-cloud" is how a local server names a cloud model; ollama.com itself lists it without the suffix
        self.model = model.removesuffix("-cloud") if "//ollama.com" in self.base_url else model
        self.http, self.timeout = http, timeout

    def create(self, *, role, system, messages, tools=None, schema=None) -> ModelReply:
        if not self.api_key and "//ollama.com" in self.base_url:
            raise ModelError("OLLAMA_API_KEY is not set")
        if schema is not None:
            # cloud models do not enforce `format`, so the schema is also stated in the prompt
            system += ("\n\nYour final answer must be one JSON object matching this JSON schema, with no other "
                       f"text:\n{json.dumps(schema.model_json_schema())}")
        effort = EFFORT[role]
        body: dict = {"model": self.model, "stream": False, "think": effort,
                      "messages": _ollama_messages(system, messages),
                      "options": {"num_predict": TOKEN_LIMIT[effort]}}
        if tools:
            body["tools"] = [{"type": "function", "function": {
                "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
                for t in tools]
        elif schema is not None:
            body["format"] = schema.model_json_schema()
        self.http = self.http or _http(self.timeout)
        response = _post(self.http, f"{self.base_url}/api/chat", self.api_key, body)
        if response.status_code != 200:
            raise _error("Ollama", response)
        data = response.json()
        message = data.get("message", {})
        text, thinking = message.get("content") or "", message.get("thinking") or ""
        blocks: list[dict] = [{"type": "thinking", "thinking": thinking}] if thinking else []
        if text:
            blocks.append({"type": "text", "text": text})
        calls = []
        for i, item in enumerate(message.get("tool_calls") or []):
            function = item.get("function", {})
            args = function.get("arguments")
            call = ToolCall(f"call_{len(messages)}_{i}", function.get("name", ""),
                            args if isinstance(args, dict) else {})
            calls.append(call)
            blocks.append({"type": "tool_use", "id": call.id, "name": call.name, "input": call.input})
        if calls:
            stop = "tool_use"
        else:
            stop = "max_tokens" if data.get("done_reason") == "length" else "end_turn"
        return ModelReply(stop, _json_only(text) if schema is not None and not calls else text, calls, blocks,
                          data.get("prompt_eval_count", 0), data.get("eval_count", 0))


def _strict_schema(node):
    """Groq's strict mode wants every property required, no extra properties and no length limits."""
    if isinstance(node, list):
        return [_strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key in ("title", "default", "maxLength", "minLength", "maxItems", "minItems"):
            continue
        if key in ("properties", "$defs"):              # the keys here are names, not schema keywords
            out[key] = {name: _strict_schema(sub) for name, sub in value.items()}
        else:
            out[key] = _strict_schema(value)
    if out.get("type") == "object":
        out["additionalProperties"] = False
        out["required"] = list(out.get("properties", {}))
    return out


class GroqClient:
    """Groq's OpenAI-compatible chat API. Single calls only: the role it serves uses no tools."""

    def __init__(self, api_key: str, model: str, base_url: str = GROQ_URL, timeout: float = 60.0, http=None):
        self.api_key, self.model, self.base_url = api_key, model, base_url.rstrip("/")
        self.http, self.timeout = http, timeout

    def create(self, *, role, system, messages, tools=None, schema=None) -> ModelReply:
        if not self.api_key:
            raise ModelError("GROQ_API_KEY is not set")
        if tools:
            raise ModelError("the Groq client does not support tools")
        effort = EFFORT[role]
        body: dict = {"model": self.model, "reasoning_effort": effort,
                      "max_completion_tokens": GROQ_MAX_TOKENS,
                      "messages": [{"role": "system", "content": system}, *messages]}
        if schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": schema.__name__, "strict": True, "schema": _strict_schema(schema.model_json_schema())}}
        self.http = self.http or _http(self.timeout)
        response = _post(self.http, f"{self.base_url}/chat/completions", self.api_key, body)
        if response.status_code == 400 and "json_validate_failed" in response.text:
            return ModelReply("end_turn", "")          # unusable output: the caller retries it
        if response.status_code != 200:
            raise _error("Groq", response)
        data = response.json()
        choice = data["choices"][0]
        message, usage = choice.get("message", {}), data.get("usage", {})
        if message.get("refusal"):
            stop = "refusal"
        else:
            stop = "max_tokens" if choice.get("finish_reason") == "length" else "end_turn"
        return ModelReply(stop, message.get("content") or "", [], [],
                          usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))


class RoutedClient:
    """Sends each role to its provider (see PROVIDER)."""

    def __init__(self, clients: dict[str, ModelClient]):
        self.clients = clients

    def create(self, *, role, system, messages, tools=None, schema=None) -> ModelReply:
        return self.clients[PROVIDER[role]].create(role=role, system=system, messages=messages,
                                                   tools=tools, schema=schema)


def build_client(settings) -> RoutedClient:
    """The real model client, from settings. A missing key fails on first use, not at start-up."""
    return RoutedClient({
        "ollama": OllamaClient(settings.ollama_api_key, settings.ollama_model, settings.ollama_base_url),
        "groq": GroqClient(settings.groq_api_key, settings.groq_model),
    })


def check_stop(reply: ModelReply) -> None:
    """Look at stop_reason before reading any content."""
    if reply.stop_reason == "refusal":
        raise ModelRefused("the model declined")
    if reply.stop_reason == "max_tokens":
        raise InvalidOutput("output was cut off")


def parse(reply: ModelReply, schema: type[T]) -> T:
    check_stop(reply)
    try:
        return schema.model_validate(json.loads(reply.text))
    except (ValueError, ValidationError) as exc:
        raise InvalidOutput(f"output does not match {schema.__name__}: {type(exc).__name__}") from exc


def run_structured(client: ModelClient, role: str, system: str, user: str, schema: type[T],
                   attempts: int = 2) -> T:
    """One structured call, validated. An invalid output is retried once."""
    last: Exception | None = None
    for _ in range(attempts):
        reply = client.create(role=role, system=system, schema=schema,
                              messages=[{"role": "user", "content": user}])
        try:
            return parse(reply, schema)
        except InvalidOutput as exc:
            last = exc
    raise last  # type: ignore[misc]
