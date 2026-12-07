"""Imports into the audit log what the team does directly in Pipefy.

The bot records what goes through it right away (messages, attachments, deliveries).
Phase changes and comments the team makes in the Pipefy interface are brought in
here, with a stable `source_id` so nothing is recorded twice.
"""

from __future__ import annotations

import os
from datetime import datetime

from .events import Event, EventLog

URL = "https://api.pipefy.com/graphql"

CARD_QUERY = """
query($id: ID!) {
  card(id: $id) {
    id
    created_at
    phases_history { phase { name } firstTimeIn }
    comments { id created_at text author { name } }
  }
}
"""


def _dt(txt: str) -> datetime:
    return datetime.fromisoformat(txt.replace("Z", "+00:00"))


def card_events(card: dict, patient_id: str) -> list[Event]:
    """Turns a Pipefy card's JSON into audit events."""
    rid = str(card["id"])
    evs: list[Event] = []
    history = sorted(card.get("phases_history", []), key=lambda h: h["firstTimeIn"])
    prev = None
    for h in history:
        phase = h["phase"]["name"]
        if prev is not None:
            evs.append(Event(
                ts=_dt(h["firstTimeIn"]), patient_id=patient_id, request_id=rid,
                type="phase_changed", actor_type="team", actor_name="Team (Pipefy)",
                data={"from": prev, "to": phase},
                source_id=f"pipefy:{rid}:phase:{phase}:{h['firstTimeIn']}",
            ))
        prev = phase
    for c in card.get("comments", []):
        evs.append(Event(
            ts=_dt(c["created_at"]), patient_id=patient_id, request_id=rid,
            type="team_note", actor_type="team",
            actor_name=(c.get("author") or {}).get("name", "Team"),
            content=c.get("text", ""),
            source_id=f"pipefy:{rid}:comment:{c['id']}",
        ))
    return evs


def import_card(log: EventLog, card: dict, patient_id: str) -> int:
    """Stores the card's new events. Returns how many were added."""
    return sum(1 for ev in card_events(card, patient_id) if log.record(ev))


def fetch_card(card_id: str, token: str | None = None) -> dict:
    import requests

    r = requests.post(
        URL,
        json={"query": CARD_QUERY, "variables": {"id": card_id}},
        headers={"Authorization": f"Bearer {token or os.environ['PIPEFY_API_TOKEN']}"},
        timeout=30,
    )
    r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        raise RuntimeError(body["errors"])
    return body["data"]["card"]
