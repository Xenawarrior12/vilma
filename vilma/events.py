"""Vilma event log (audit trail).

Every interaction between caregivers, AI, system and team becomes an immutable event:
- append-only: SQLite triggers block UPDATE and DELETE;
- hash-chained (SHA-256): any later change breaks the chain and shows up in
  `verify_integrity()`;
- deduplicated by `source_id`: events imported from Pipefy are never stored twice.

`ts` is when the fact happened; `recorded_at` is when it entered the log.
They can differ for events imported from Pipefy.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Event types and the label used in the report.
EVENT_TYPES: dict[str, str] = {
    "caregiver_linked": "Caregiver linked",
    "caregiver_unlinked": "Caregiver unlinked",
    "request_opened": "Request opened",
    "family_message": "Message from the family",
    "attachment_received": "Attachment received",
    "urgency_reported": "Urgency set by the family",
    "urgent_alert": "Urgent alert sent to the team",
    "ai_question": "Follow-up question (AI)",
    "ai_summary": "Summary generated (AI)",
    "owner_suggested": "Owner suggested (AI)",
    "urgency_reviewed": "Urgency reviewed by the team",
    "owner_assigned": "Owner assigned by the team",
    "phase_changed": "Phase changed",
    "team_note": "Internal team note",
    "team_answer": "Answer from the team",
    "team_request": "Team request to the family",
    "message_delivered": "Message delivered to caregivers",
    "call_scheduled": "Call scheduled",
    "call_rescheduled": "Call rescheduled",
    "call_canceled": "Call canceled",
    "call_held": "Call held",
    "exams_requested": "Lab tests requested",
    "exams_received": "Lab results received",
    "ai_exam_gaps": "Possible missing lab results (AI)",
    "status_shared": "Status shared with the family",
    "care_plan_updated": "Care plan updated",
    "request_resolved": "Request resolved",
}

ACTORS = {"family", "team", "ai", "system"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL,
    recorded_at  TEXT NOT NULL,
    patient_id   TEXT NOT NULL,
    request_id   TEXT,
    type         TEXT NOT NULL,
    actor_type   TEXT NOT NULL,
    actor_name   TEXT NOT NULL,
    content      TEXT NOT NULL DEFAULT '',
    data         TEXT NOT NULL DEFAULT '{}',
    source_id    TEXT UNIQUE,
    prev_hash    TEXT NOT NULL,
    hash         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_patient ON events (patient_id, ts);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'audit trail: events cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'audit trail: events cannot be deleted'); END;
"""

GENESIS_HASH = "0" * 64
_HASHED = ("ts", "recorded_at", "patient_id", "request_id", "type",
           "actor_type", "actor_name", "content", "data", "source_id")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("datetimes must be timezone-aware")
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Event:
    ts: datetime
    patient_id: str
    type: str
    actor_type: str
    actor_name: str
    content: str = ""
    request_id: str | None = None
    data: dict = field(default_factory=dict)
    source_id: str | None = None
    # Filled in by the log:
    seq: int | None = None
    recorded_at: datetime | None = None
    hash: str | None = None

    @property
    def label(self) -> str:
        return EVENT_TYPES.get(self.type, self.type)


def _hash(prev: str, fields: dict) -> str:
    payload = json.dumps(fields, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256((prev + payload).encode("utf-8")).hexdigest()


class EventLog:
    """Stores and queries events in SQLite."""

    def __init__(self, path: str | Path = "data/events.db"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(self.path)
        self._con.row_factory = sqlite3.Row
        self._con.executescript(_SCHEMA)

    def close(self) -> None:
        self._con.close()

    # ---------- write ----------

    def record(self, ev: Event) -> Event | None:
        """Stores the event. Returns None if `source_id` already exists (duplicate)."""
        if ev.type not in EVENT_TYPES:
            raise ValueError(f"unknown event type: {ev.type}")
        if ev.actor_type not in ACTORS:
            raise ValueError(f"invalid actor_type: {ev.actor_type}")
        if ev.source_id and self._con.execute(
            "SELECT 1 FROM events WHERE source_id = ?", (ev.source_id,)
        ).fetchone():
            return None

        recorded_at = now_utc()
        fields = {
            "ts": _iso(ev.ts),
            "recorded_at": _iso(recorded_at),
            "patient_id": ev.patient_id,
            "request_id": ev.request_id,
            "type": ev.type,
            "actor_type": ev.actor_type,
            "actor_name": ev.actor_name,
            "content": ev.content,
            "data": json.dumps(ev.data, sort_keys=True, ensure_ascii=False),
            "source_id": ev.source_id,
        }
        with self._con:
            last = self._con.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
            prev = last["hash"] if last else GENESIS_HASH
            h = _hash(prev, fields)
            cur = self._con.execute(
                """INSERT INTO events (ts, recorded_at, patient_id, request_id, type,
                   actor_type, actor_name, content, data, source_id, prev_hash, hash)
                   VALUES (:ts, :recorded_at, :patient_id, :request_id, :type,
                   :actor_type, :actor_name, :content, :data, :source_id, :prev, :h)""",
                {**fields, "prev": prev, "h": h},
            )
        return Event(
            **{k: getattr(ev, k) for k in (
                "ts", "patient_id", "type", "actor_type", "actor_name", "content",
                "request_id", "data", "source_id")},
            seq=cur.lastrowid, recorded_at=recorded_at, hash=h,
        )

    # ---------- read ----------

    def patient_events(self, patient_id: str, since: datetime | None = None,
                       until: datetime | None = None) -> list[Event]:
        sql = "SELECT * FROM events WHERE patient_id = ?"
        params: list = [patient_id]
        if since:
            sql += " AND ts >= ?"
            params.append(_iso(since))
        if until:
            sql += " AND ts <= ?"
            params.append(_iso(until))
        sql += " ORDER BY ts, seq"
        return [self._to_event(r) for r in self._con.execute(sql, params)]

    def verify_integrity(self) -> tuple[bool, str]:
        """Recomputes the hash chain. Returns (ok, message)."""
        prev = GENESIS_HASH
        total = 0
        for r in self._con.execute("SELECT * FROM events ORDER BY seq"):
            fields = {k: r[k] for k in _HASHED}
            if r["prev_hash"] != prev or _hash(prev, fields) != r["hash"]:
                return False, f"chain broken at event #{r['seq']}"
            prev = r["hash"]
            total += 1
        return True, f"{total} events verified, chain intact"

    @staticmethod
    def _to_event(r: sqlite3.Row) -> Event:
        return Event(
            ts=datetime.fromisoformat(r["ts"]),
            patient_id=r["patient_id"],
            type=r["type"],
            actor_type=r["actor_type"],
            actor_name=r["actor_name"],
            content=r["content"],
            request_id=r["request_id"],
            data=json.loads(r["data"]),
            source_id=r["source_id"],
            seq=r["seq"],
            recorded_at=datetime.fromisoformat(r["recorded_at"]),
            hash=r["hash"],
        )
