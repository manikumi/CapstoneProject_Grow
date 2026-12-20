import json

import httpx
import pytest

from app.agents.llm import (GroqClient, InvalidOutput, ModelError, ModelRefused, ModelReply, OllamaClient,
                            RoutedClient, parse, run_structured)
from app.agents.rag import BRACKETED_URL
from app.agents.models import RouteDecision, Verdict
from tests.fakes.model import FakeModel


def test_refusal_stop_reason_is_checked_before_content():
    with pytest.raises(ModelRefused):
        parse(ModelReply("refusal", '{"passed": true}'), Verdict)


def test_cut_off_output_is_invalid():
    with pytest.raises(InvalidOutput):
        parse(ModelReply("max_tokens", '{"passed": tr'), Verdict)


def test_output_is_validated_against_the_schema():
    with pytest.raises(InvalidOutput):
        parse(ModelReply("end_turn", json.dumps({"intent": "gossip", "route": "rag"})), RouteDecision)


def test_invalid_output_is_retried_once():
    model = FakeModel({"reviewer": [ModelReply("end_turn", "oops"), Verdict(passed=True)]})
    assert run_structured(model, "reviewer", "s", "u", Verdict).passed
    assert model.roles == ["reviewer", "reviewer"]


def test_effort_per_role():
    from app.agents.llm import EFFORT
    assert {k: EFFORT[k] for k in ("orchestrator", "rag", "reviewer")} == {
        "orchestrator": "low", "rag": "medium", "reviewer": "medium"}
    assert {EFFORT[k] for k in ("themes", "confusion", "pulse", "explainer")} == {"high"}
    assert EFFORT["labeller"] == "low"


class _Http:
    """Records requests and returns scripted responses."""

    def __init__(self, *responses):
        self.responses, self.sent = list(responses), []

    def post(self, url, json, headers):
        self.sent.append((url, json))
        status, data = self.responses.pop(0)
        return httpx.Response(status, json=data)


def _ollama(*responses, **kwargs):
    return OllamaClient("k", "gpt-oss:120b-cloud", http=_Http(*responses), **kwargs)


def test_each_role_goes_to_its_provider():
    ollama, groq = FakeModel({"orchestrator": [{}], "rag": [{}]}), FakeModel({"reviewer": [{}]})
    client = RoutedClient({"ollama": ollama, "groq": groq})
    for role in ("orchestrator", "rag", "reviewer"):
        client.create(role=role, system="s", messages=[])
    assert ollama.roles == ["orchestrator", "rag"] and groq.roles == ["reviewer"]


def test_cloud_suffix_is_dropped_only_for_the_hosted_api():
    assert _ollama().model == "gpt-oss:120b"
    assert _ollama(base_url="http://localhost:11434").model == "gpt-oss:120b-cloud"


def test_ollama_tool_call_and_result_round_trip():
    client = _ollama(
        (200, {"message": {"content": "", "thinking": "t", "tool_calls": [
            {"function": {"name": "search_help", "arguments": {"query": "sip"}}}]}}),
        (200, {"message": {"content": '```json\n{"passed": true}\n```'}, "done_reason": "stop"}))
    tools = [{"name": "search_help", "description": "d", "input_schema": {"type": "object"}}]
    messages = [{"role": "user", "content": "q"}]
    first = client.create(role="rag", system="s", messages=messages, tools=tools, schema=Verdict)
    assert first.stop_reason == "tool_use" and first.tool_calls[0].input == {"query": "sip"}
    messages += [{"role": "assistant", "content": first.content},
                 {"role": "user", "content": [{"type": "tool_result", "tool_use_id": first.tool_calls[0].id,
                                               "content": "r"}]}]
    second = client.create(role="rag", system="s", messages=messages, tools=tools, schema=Verdict)
    assert parse(second, Verdict).passed
    sent = client.http.sent[1][1]["messages"]
    assert sent[2]["thinking"] == "t" and sent[2]["tool_calls"][0]["function"]["name"] == "search_help"
    assert sent[3] == {"role": "tool", "tool_name": "search_help", "content": "r"}


def test_provider_error_is_reported_without_retrying():
    client = _ollama((402, {"error": "Add usage credits"}))
    with pytest.raises(ModelError, match="402: Add usage credits"):
        client.create(role="rag", system="s", messages=[])


def test_groq_sends_a_strict_schema():
    http = _Http((200, {"choices": [{"message": {"content": '{"passed": true}'}, "finish_reason": "stop"}]}))
    client = GroqClient("k", "openai/gpt-oss-120b", http=http)
    assert run_structured(client, "reviewer", "s", "u", Verdict).passed
    schema = http.sent[0][1]["response_format"]["json_schema"]["schema"]
    assert schema["required"] == ["passed", "flags", "reason"] and schema["additionalProperties"] is False
    assert "maxLength" not in json.dumps(schema)


def test_only_a_bracketed_address_is_removed_from_a_sentence():
    assert BRACKETED_URL.sub("", "Use SCORES (https://scores.sebi.gov.in) to complain.") == "Use SCORES to complain."
    assert "https://" in BRACKETED_URL.sub("", "Go to https://scores.sebi.gov.in now.")
