"""Plain-English wording for findings.

The guarantee that wording never changes a measurement or verdict is structural:
  * Findings are frozen dataclasses; this module only ever produces a separate
    {finding_id: text} mapping. Verdicts and measured values are rendered from the
    Finding itself, never from this text.
  * An LLM rewrite is accepted only if every number in it already appears in the
    finding (measured / expected / fix / page) and it does not use wording that
    contradicts the verdict. Otherwise that finding silently falls back to the
    built-in template. The word check is a coarse guard, not the guarantee.
  * With no API key (or no `anthropic` package) the built-in templates are used.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Callable

from .inspector import FAIL, PASS, REVIEW, Finding

DEFAULT_MODEL = "claude-haiku-5-5"
_NUM = re.compile(r"\d+(?:\.\d+)?")

SYSTEM_PROMPT = (
    "You rewrite print pre-flight findings for a small-business owner with no print background. "
    "Rules: (1) Output one or two short plain sentences per finding. "
    "(2) Do not change, round, convert or add any number; reuse numbers exactly as written. "
    "(3) Do not change the verdict: a 'fail' stays a problem, 'needs_review' stays unverified, "
    "'pass' stays fine. (4) Keep the practical fix. (5) No jargon without a few words of explanation. "
    'Reply with only a JSON object mapping each finding id to its rewritten text.'
)


@dataclass
class Explanations:
    texts: dict[str, str]
    source: str                      # "built-in templates" or "LLM (model)"
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- offline templates

def template_text(f: Finding) -> str:
    where = f"Page {f.page}: "
    if f.status == PASS:
        return where + "nothing to do here."
    verb = "is a problem" if f.status == FAIL else "could not be verified"
    text = f"{where}{f.title} {verb}. We measured {f.measured}, but the printer needs {f.expected}."
    if f.fix and f.fix != "None needed.":
        text += f" What to do: {f.fix}"
    return text


# --------------------------------------------------------------------------- validation

def _numbers(text: str) -> set[float]:
    return {round(float(n), 2) for n in _NUM.findall(text)}


def _allowed_numbers(f: Finding) -> set[float]:
    return _numbers(" ".join([f.measured, f.expected, f.fix, f.title, f"{f.page}"]))


_CONTRADICTS = {
    FAIL: re.compile(r"\b(passes|passed|is fine|looks fine|looks good|no problem|all good|nothing to fix|ok to print)\b", re.I),
    REVIEW: re.compile(r"\b(passes|passed|is fine|looks fine|looks good|all good|ok to print)\b", re.I),
    PASS: re.compile(r"\b(fails?|failed|must fix|needs? (?:to be )?fix|not acceptable|will be rejected)\b", re.I),
}


def validate_rewrite(f: Finding, text: str) -> str | None:
    """Return a reason the rewrite is rejected, or None if it is acceptable."""
    if not text or not isinstance(text, str) or len(text) > 700:
        return "empty or too long"
    extra = _numbers(text) - _allowed_numbers(f)
    if extra:
        return f"introduced numbers {sorted(extra)}"
    if _CONTRADICTS[f.status].search(text):
        return "wording contradicts the verdict"
    return None


# --------------------------------------------------------------------------- LLM

def llm_available() -> bool:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def _anthropic_call(system: str, user: str) -> str:
    import anthropic

    client = anthropic.Anthropic()
    msg = client.messages.create(
        model=os.environ.get("PREFLIGHT_LLM_MODEL", DEFAULT_MODEL),
        max_tokens=2000,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    return "".join(block.text for block in msg.content if getattr(block, "type", "") == "text")


def _parse_json_object(raw: str) -> dict:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    return json.loads(raw[start:end + 1])


def explain(findings: list[Finding], use_llm: bool = False,
            call_llm: Callable[[str, str], str] | None = None) -> Explanations:
    """Plain-English text for every finding. `call_llm(system, user) -> str` is injectable for tests."""
    texts = {f.id: template_text(f) for f in findings}
    if not use_llm:
        return Explanations(texts, "built-in templates")
    if call_llm is None:
        if not llm_available():
            return Explanations(texts, "built-in templates",
                                ["AI rewording was requested but no ANTHROPIC_API_KEY / anthropic package is available."])
        call_llm = _anthropic_call

    payload = [{"id": f.id, "page": f.page, "verdict": f.status, "what": f.title,
                "measured": f.measured, "expected": f.expected, "fix": f.fix} for f in findings]
    try:
        rewritten = _parse_json_object(call_llm(SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False)))
    except Exception as exc:
        return Explanations(texts, "built-in templates",
                            [f"AI rewording failed ({type(exc).__name__}); built-in templates were used instead."])

    notes, accepted = [], 0
    for f in findings:
        candidate = rewritten.get(f.id)
        reason = validate_rewrite(f, candidate) if candidate is not None else "no rewrite returned"
        if reason is None:
            texts[f.id] = candidate.strip()
            accepted += 1
        else:
            notes.append(f"{f.id}: AI wording rejected ({reason}); template used.")
    model = os.environ.get("PREFLIGHT_LLM_MODEL", DEFAULT_MODEL)
    source = f"AI reworded {accepted} of {len(findings)} (model {model}); rest built-in templates" if call_llm is _anthropic_call \
        else f"AI reworded {accepted} of {len(findings)}; rest built-in templates"
    return Explanations(texts, source, notes)
