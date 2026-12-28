"""Asking Claude one question, with an answer in a fixed shape.

The engine's only door to a model. Each call:

- sends the instructions (a stored prompt version) and the figures, as JSON;
- asks for an answer that fits a JSON schema (structured outputs), so code can
  check every field before anything uses it;
- runs Claude Opus 5.5 at effort ``high``; it always thinks, and takes no
  temperature. If it declines (a refusal), the API reruns the request on a
  suitable model in the same call (server-side fallback, ``fallbacks: default``);
  the answer then says which model served it;
- returns everything about the call for storing (``saa.agent_call``): the model
  that answered, tokens, stop reason and request id.

The key is the engine's own (``ANTHROPIC_API_KEY`` in its environment); with none
set, the SDK's other credentials are used, such as an ``ant auth login`` profile.
Nothing about clients or accounts is ever sent: only market and macro figures.
"""
import json
from dataclasses import dataclass
from typing import Any, Dict, Optional

MODEL = "claude-opus-5-5"
EFFORT = "high"
MAX_TOKENS = 16000
FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class Answer:
    model_asked: str
    model_served: Optional[str]
    effort: str
    text: Optional[str]
    parsed: Optional[Dict[str, Any]]
    stop_reason: Optional[str]
    input_tokens: Optional[int]
    output_tokens: Optional[int]
    request_id: Optional[str]
    problem: Optional[str] = None  # why there is no usable answer


def client():
    import anthropic

    from saa.config import settings

    return anthropic.Anthropic(api_key=settings.anthropic_api_key or None)


def ask(system: str, figures: Dict[str, Any], schema: Dict[str, Any], api=None) -> Answer:
    """One question. ``api`` is a client (tests hand in a fake one)."""
    import anthropic

    api = api or client()
    try:
        response = api.beta.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
            system=system,
            messages=[{"role": "user", "content": json.dumps(figures, sort_keys=True)}],
        )
    except anthropic.APIConnectionError as exc:
        return Answer(MODEL, None, EFFORT, None, None, None, None, None, None, f"no connection ({type(exc).__name__})")
    except anthropic.APIStatusError as exc:
        return Answer(MODEL, None, EFFORT, None, None, None, None, None, getattr(exc, "request_id", None), f"the API answered {exc.status_code}: {exc.message}"[:500])
    usage = getattr(response, "usage", None)
    text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), None)
    answer = Answer(
        model_asked=MODEL,
        model_served=getattr(response, "model", None),
        effort=EFFORT,
        text=text,
        parsed=None,
        stop_reason=response.stop_reason,
        input_tokens=getattr(usage, "input_tokens", None),
        output_tokens=getattr(usage, "output_tokens", None),
        request_id=getattr(response, "_request_id", None),
    )
    if response.stop_reason == "refusal":
        details = getattr(response, "stop_details", None)
        answer.problem = f"declined ({getattr(details, 'category', None) or 'no category'})"
    elif response.stop_reason == "max_tokens":
        answer.problem = "the answer was cut off at the token limit"
    elif text is None:
        answer.problem = "no text in the answer"
    else:
        try:
            answer.parsed = json.loads(text)
        except json.JSONDecodeError:
            answer.problem = "the answer is not valid JSON"
    return answer
