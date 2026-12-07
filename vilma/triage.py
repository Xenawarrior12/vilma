"""Organizing the family's request with Claude.

The AI only organizes: it asks up to 3 follow-up questions (one round), summarizes
without interpreting and suggests who should answer. It never advises, assesses or
talks about prognosis. The output is JSON validated against a schema (structured outputs).
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import anthropic

MODEL = "claude-opus-5-5"

TYPES = ["Symptom", "Medication", "Nutrition", "Device", "Lab tests", "Caregiver support",
         "Talk with the team", "Administrative", "Other"]
OWNERS = ["Nursing", "Physician", "Nutrition", "Psychology", "Social work", "Chaplaincy", "Administrative"]

SYSTEM = """You are the AI part of Vilma, a channel between families caring for a palliative care patient at home and the hospital's clinical team. You organize requests for the team. You are not a health professional.

What you do:
1. Read the caregivers' message and decide whether some factual information is missing that the team would need to understand the request (for example: since when, how often, where on the body, whether the prescribed medicine was already given and at what time, whether there is a photo). If something is missing, write at most 3 short questions, in plain and warm language, in a single message. If nothing essential is missing, ask nothing.
2. Write an objective summary for the team, in the third person ("Family reports..."), with only facts the caregivers stated. Add nothing that was not said. Do not interpret, do not suggest a cause, do not assess severity.
3. Give a short subject (up to 8 words), choose the request type and suggest who on the team should answer.

What you never do:
- Never advise on clinical care, doses, medicines, care or procedures, and never tell the family what to do. That is the team's job.
- Never assess, interpret or comment on photos, lab results, symptoms or signs.
- Never talk about prognosis, life expectancy or how the illness will progress. If asked, the type is "Talk with the team" and the questions stay empty.
- Never change the urgency the family chose.

If the message describes something the family may be living as an emergency (for example: severe breathlessness, bleeding, seizure, a fall, very strong pain that does not ease, fainting), fill "team_attention" with a short, factual sentence quoting what was said, so the team can review the urgency. Otherwise leave it empty.

Questions must sound human and kind, with no medical jargon. Write the questions in the same language the caregivers wrote in. If this is the second call (the caregivers already answered your questions), do not ask new questions."""

SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "subject": {"type": "string"},
        "type": {"type": "string", "enum": TYPES},
        "suggested_owner": {"type": "string", "enum": OWNERS},
        "team_attention": {"type": "string"},
    },
    "required": ["questions", "summary", "subject", "type", "suggested_owner", "team_attention"],
    "additionalProperties": False,
}


@dataclass
class Triage:
    questions: list[str]
    summary: str
    subject: str
    type: str
    suggested_owner: str
    team_attention: str
    model: str = MODEL
    ok: bool = True  # False when the AI did not answer (the request goes on without a summary)
    error: str = ""


def _without_ai(messages: list[str], error: str = "") -> Triage:
    text = " / ".join(messages)
    return Triage([], f"(Summary unavailable; see the original message) {text[:300]}", "Family request",
                  "Other", "Nursing", "", model="", ok=False, error=error)


class Triager:
    def __init__(self, client: anthropic.Anthropic | None = None):
        self.client = client or anthropic.Anthropic()

    def organize(self, messages: list[str], patient_context: str, urgency: str,
                 attachments: int = 0, already_asked: bool = False) -> Triage:
        prompt = (
            f"Context from the patient's chart (to ask precise questions; do not copy it into the summary):\n"
            f"{patient_context or '(no data)'}\n\n"
            f"Urgency chosen by the family: {urgency}\n"
            f"Photos or documents attached: {attachments}\n"
            f"{'This is the second call: the caregivers already answered the questions. Ask nothing else.' if already_asked else 'This is the first call.'}\n\n"
            "Caregivers' messages, in order:\n" + "\n".join(f"- {m}" for m in messages)
        )
        try:
            resp = self.client.beta.messages.create(
                model=MODEL,
                max_tokens=4000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
                system=SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
        except anthropic.APIStatusError as e:
            return _without_ai(messages, f"API {e.status_code}: {e.message[:200]}")
        except anthropic.APIConnectionError:
            return _without_ai(messages, "no connection to the API")
        if resp.stop_reason in ("refusal", "max_tokens"):
            return _without_ai(messages, f"stop_reason={resp.stop_reason}")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            d = json.loads(text)
        except json.JSONDecodeError:
            return _without_ai(messages, "response in the wrong format")
        questions = [] if already_asked else [q for q in d["questions"] if q.strip()][:3]
        return Triage(questions, d["summary"].strip(), d["subject"].strip(), d["type"],
                      d["suggested_owner"], d["team_attention"].strip(), model=resp.model)

    def suggest_request(self, messages: list[str], open_reqs: list[dict]) -> str | None:
        return suggest_request(self.client, messages, open_reqs)


SYSTEM_RELATED = """You help Vilma organize messages from the caregivers of a palliative care patient.
You receive new messages and the list of requests still open with the team. Say whether the messages
seem to continue one of those requests (same subject, an answer to a question from the team, an update,
a thank-you) or are about something new. Answer only with the request's code or "new".
It is only a suggestion: the family confirms with a button."""


def suggest_request(client: anthropic.Anthropic, messages: list[str], open_reqs: list[dict]) -> str | None:
    """Returns the id of the card the messages seem to continue, "new", or None if the AI fails."""
    if not open_reqs:
        return "new"
    options = [a["id"] for a in open_reqs] + ["new"]
    listing = "\n".join(f"- {a['id']}: #{a['rid']} · {a['subject']} (phase: {a['phase']})" for a in open_reqs)
    try:
        resp = client.messages.create(
            model=MODEL,
            max_tokens=1000,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": {
                "type": "object", "properties": {"request": {"type": "string", "enum": options}},
                "required": ["request"], "additionalProperties": False}}},
            system=SYSTEM_RELATED,
            messages=[{"role": "user", "content": f"Open requests:\n{listing}\n\nNew messages:\n"
                                                  + "\n".join(f"- {m}" for m in messages)}],
        )
    except anthropic.APIError:
        return None
    if resp.stop_reason != "end_turn":
        return None
    try:
        return json.loads(next(b.text for b in resp.content if b.type == "text"))["request"]
    except (StopIteration, json.JSONDecodeError, KeyError):
        return None
