"""The macro agent: names the regime from the macro scores, and explains it.

Code scores (``macro_scores``); the agent judges and writes. Its answer has a fixed
shape (``SCHEMA``), and code checks it before it is accepted (``check``): each
area's score must be code's, each figure it quotes must be one it was given at the
value given, and any number in its words must be one it was given (or a year).
An answer that fails is kept on record, not accepted, with the reason. So an AI
explains a figure and never produces one.

Only the scores are sent: public macro figures, nothing about clients or accounts.
The instructions are a stored prompt (``saa.prompt``, name ``macro``); every call is
kept in ``saa.agent_call``.
"""
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from saa import claude, macro_scores, prompts
from saa.frame import Inputs
from saa.models import AgentCall

AGENT = "macro"
REGIMES = ["expansion", "late_cycle", "recession", "recovery"]
CONFIDENCE = ["low", "medium", "high"]
TOLERANCE = 0.01  # a quoted figure may be rounded to two places
MAX_NARRATIVE = 1500

SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "regime": {"type": "string", "enum": REGIMES},
        "confidence": {"type": "string", "enum": CONFIDENCE},
        "runner_up": {"anyOf": [{"type": "string", "enum": REGIMES}, {"type": "null"}]},
        "areas": {
            "type": "object",
            "properties": {
                area: {
                    "type": "object",
                    "properties": {"score": {"type": ["number", "null"]}, "reading": {"type": "string"}},
                    "required": ["score", "reading"],
                    "additionalProperties": False,
                }
                for area in macro_scores.AREAS
            },
            "required": list(macro_scores.AREAS),
            "additionalProperties": False,
        },
        "figures_relied_on": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"indicator": {"type": "string"}, "value": {"type": "number"}},
                "required": ["indicator", "value"],
                "additionalProperties": False,
            },
        },
        "narrative": {"type": "string"},
    },
    "required": ["regime", "confidence", "runner_up", "areas", "figures_relied_on", "narrative"],
    "additionalProperties": False,
}


@dataclass
class Reading:
    call: AgentCall
    answer: Optional[Dict[str, Any]]  # set only when accepted

    @property
    def accepted(self) -> bool:
        return self.call.accepted


def _given_numbers(figures: Dict[str, Any]) -> List[float]:
    """Every number the agent was given: values, area scores, thresholds."""
    out: List[float] = []
    for area in figures["areas"].values():
        if area["score"] is not None:
            out.append(float(area["score"]))
        for indicator in area["indicators"]:
            if indicator["value"] is not None:
                out.append(float(indicator["value"]))
            out += [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", indicator["rule"])]
            out += [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", indicator["describes"])]
    return out


def _matches(value: float, given: List[float]) -> bool:
    return any(abs(value - g) <= TOLERANCE or abs(abs(value) - abs(g)) <= TOLERANCE for g in given)


def check(answer: Dict[str, Any], figures: Dict[str, Any]) -> List[str]:
    """What is wrong with an answer, against the figures it was given; empty when nothing."""
    problems: List[str] = []
    if answer.get("regime") not in REGIMES:
        problems.append(f"regime {answer.get('regime')!r} is not one of {', '.join(REGIMES)}")
    if answer.get("runner_up") == answer.get("regime"):
        problems.append("the runner-up is the regime itself")
    for area, given in figures["areas"].items():
        said = (answer.get("areas") or {}).get(area, {}).get("score")
        if (said is None) != (given["score"] is None) or (said is not None and abs(float(said) - given["score"]) > 1e-6):
            problems.append(f"{area}: score {said} is not code's {given['score']}")
    values = {
        i["indicator"]: i["value"] for area in figures["areas"].values() for i in area["indicators"]
    }
    for quoted in answer.get("figures_relied_on") or []:
        name, value = quoted.get("indicator"), quoted.get("value")
        if name not in values:
            problems.append(f"quotes {name!r}, which it was not given")
        elif values[name] is None or abs(float(value) - float(values[name])) > TOLERANCE:
            problems.append(f"quotes {name} as {value}, given {values[name]}")
    narrative = answer.get("narrative") or ""
    if len(narrative) > MAX_NARRATIVE:
        problems.append(f"narrative of {len(narrative)} characters, more than {MAX_NARRATIVE}")
    given = _given_numbers(figures)
    # Dates (2026-11-01, 2026-11) and quarter labels (Q3) are not figures.
    words = re.sub(r"\b\d{4}-\d{2}(?:-\d{2})?\b|\bQ[1-4]\b", " ", narrative)
    for text in re.findall(r"-?\d+(?:\.\d+)?", words):
        number = float(text)
        if 1900 <= number <= 2100 and "." not in text:
            continue  # a year
        if not _matches(number, given):
            problems.append(f"the narrative says {text}, a figure it was not given")
    return problems


def read(db: Session, inputs: Inputs, api=None, prompt_version: Optional[int] = None) -> Reading:
    """Ask for the run's regime reading, check it, and keep the call."""
    prompt = prompts.get(db, AGENT, prompt_version)
    figures = macro_scores.score(inputs).as_dict()
    answer = claude.ask(prompt.text, figures, SCHEMA, api)
    problems = [answer.problem] if answer.problem else check(answer.parsed, figures)
    call = AgentCall(
        run_id=inputs.run.id,
        agent=AGENT,
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        model_asked=answer.model_asked,
        model_served=answer.model_served,
        effort=answer.effort,
        sent=json.dumps(figures, sort_keys=True),
        answer=answer.text,
        stop_reason=answer.stop_reason,
        input_tokens=answer.input_tokens,
        output_tokens=answer.output_tokens,
        request_id=answer.request_id,
        accepted=not problems,
        problem="; ".join(problems)[:4000] or None,
    )
    db.add(call)
    db.flush()
    return Reading(call, answer.parsed if not problems else None)


def lines(reading: Reading) -> List[str]:
    call = reading.call
    out = [f"Macro reading for run {call.run_id} (prompt {call.prompt_name} v{call.prompt_version}, "
           f"model {call.model_served or call.model_asked}, {call.input_tokens} in / {call.output_tokens} out):"]
    if not reading.accepted:
        out.append(f"  NOT ACCEPTED: {call.problem}")
        return out
    a = reading.answer
    out.append(f"  Regime: {a['regime']} ({a['confidence']} confidence)" + (f"; runner-up {a['runner_up']}" if a["runner_up"] else ""))
    for area, part in a["areas"].items():
        out.append(f"  {area:10} {part['score']}: {part['reading']}")
    out.append("")
    out.append("  " + a["narrative"])
    return out
