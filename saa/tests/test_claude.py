"""Asking Claude: the request's shape and every kind of answer, with a fake client."""
import json
from types import SimpleNamespace

from saa import claude

SCHEMA = {"type": "object", "properties": {"regime": {"type": "string"}}, "required": ["regime"], "additionalProperties": False}


class FakeApi:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.sent = response, error, None
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.sent = kwargs
        if self.error:
            raise self.error
        return self.response


def _response(text, stop="end_turn", model="claude-opus-5-5"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop,
        stop_details=SimpleNamespace(category="cyber") if stop == "refusal" else None,
        model=model,
        usage=SimpleNamespace(input_tokens=1200, output_tokens=300),
        _request_id="req_invented",
    )


def test_the_request_pins_the_model_effort_schema_and_fallback():
    api = FakeApi(_response('{"regime": "expansion"}'))
    answer = claude.ask("instructions", {"growth": 1.2}, SCHEMA, api)
    sent = api.sent
    assert sent["model"] == "claude-opus-5-5" and sent["fallbacks"] == "default"
    assert sent["betas"] == [claude.FALLBACK_BETA]
    assert sent["output_config"] == {"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}}
    assert "temperature" not in sent and "thinking" not in sent
    assert json.loads(sent["messages"][0]["content"]) == {"growth": 1.2}
    assert answer.parsed == {"regime": "expansion"} and answer.problem is None
    assert (answer.input_tokens, answer.output_tokens, answer.request_id) == (1200, 300, "req_invented")


def test_a_fallback_says_which_model_served():
    answer = claude.ask("x", {}, SCHEMA, FakeApi(_response('{"regime": "recovery"}', model="claude-opus-4-8")))
    assert answer.model_asked == "claude-opus-5-5" and answer.model_served == "claude-opus-4-8"


def test_a_refusal_a_cut_off_and_bad_json_are_problems_not_answers():
    for text, stop, said in (
        ("", "refusal", "declined (cyber)"),
        ('{"regime": "exp', "max_tokens", "cut off"),
        ("not json", "end_turn", "not valid JSON"),
    ):
        answer = claude.ask("x", {}, SCHEMA, FakeApi(_response(text, stop)))
        assert answer.parsed is None and said in answer.problem


def test_an_api_error_is_a_problem_with_its_status():
    import anthropic
    import httpx2 as httpx

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.RateLimitError("slow down", response=httpx.Response(429, request=request), body=None)
    answer = claude.ask("x", {}, SCHEMA, FakeApi(error=error))
    assert answer.parsed is None and answer.problem.startswith("the API answered 429")
