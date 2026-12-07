"""Per-patient audit and shift-handoff report.

Usage:
    python -m vilma.report --chart data/sample-patient.json --hours 12
    python -m vilma.report --chart data/sample-patient.json \
        --since "2026-12-06 19:00" --until "2026-12-07 07:00" --out report.md

The structure follows shift-handoff logic (adapted I-PASS):
1. Illness severity and what to do in a crisis (care plan, advance directives)
2. Patient summary (chart)
3. Action list: what is open, overdue or scheduled
4. Period overview
5. History of each request and the full timeline, with date and time
"""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from .events import Event, EventLog, now_utc

TZ = ZoneInfo(os.environ.get("VILMA_TZ", "America/Sao_Paulo"))

URGENCIES = {
    "red": ("🔴", "Urgent now", timedelta(minutes=30)),
    "amber": ("🟡", "Need an answer today", timedelta(hours=4)),
    "green": ("🟢", "Can wait", timedelta(hours=24)),
}
_URGENCY_ORDER = {"red": 0, "amber": 1, "green": 2, None: 3}

ACTOR_ICON = {"family": "👪", "team": "🩺", "ai": "🤖", "system": "⚙️"}


# ---------------------------------------------------------------- state


@dataclass
class Request:
    id: str
    opened_at: datetime
    source: str  # family | team
    opened_by: str
    subject: str = ""
    urgency_reported: str | None = None
    urgency_reviewed: str | None = None
    owner_suggested: str | None = None
    owner_assigned: str | None = None
    phase: str = "New request"
    first_team_action: datetime | None = None
    resolved_at: datetime | None = None
    exam_gaps: str | None = None
    calls: dict[str, dict] = field(default_factory=dict)  # calendar event id -> state
    events: list[Event] = field(default_factory=list)

    @property
    def urgency(self) -> str | None:
        return self.urgency_reviewed or self.urgency_reported

    @property
    def is_open(self) -> bool:
        return self.resolved_at is None


def _build_requests(events: list[Event]) -> dict[str, Request]:
    reqs: dict[str, Request] = {}
    for ev in events:
        if not ev.request_id:
            continue
        r = reqs.get(ev.request_id)
        if r is None:
            r = Request(
                id=ev.request_id,
                opened_at=ev.ts,
                source=ev.data.get("source", ev.actor_type if ev.actor_type in ("family", "team") else "family"),
                opened_by=ev.actor_name,
            )
            reqs[ev.request_id] = r
        r.events.append(ev)

        if ev.actor_type == "team" and r.first_team_action is None:
            r.first_team_action = ev.ts

        t = ev.type
        if t == "request_opened":
            r.opened_at = ev.ts
            r.source = ev.data.get("source", r.source)
            r.opened_by = ev.actor_name
            r.subject = r.subject or ev.content
        elif t == "ai_summary":
            r.subject = ev.data.get("subject") or r.subject or ev.content
        elif t == "urgency_reported":
            r.urgency_reported = ev.data.get("urgency")
        elif t == "urgency_reviewed":
            r.urgency_reviewed = ev.data.get("urgency")
        elif t == "owner_suggested":
            r.owner_suggested = ev.data.get("owner")
        elif t == "owner_assigned":
            r.owner_assigned = ev.data.get("owner")
        elif t == "phase_changed":
            r.phase = ev.data.get("to", r.phase)
        elif t == "ai_exam_gaps":
            r.exam_gaps = ev.content
        elif t in ("call_scheduled", "call_rescheduled", "call_canceled", "call_held"):
            eid = ev.data.get("calendar_event_id", "no-id")
            call = r.calls.setdefault(eid, {})
            call.update({k: v for k, v in ev.data.items() if v is not None})
            call["status"] = t.removeprefix("call_")
        elif t == "request_resolved":
            r.resolved_at = ev.ts
            r.phase = "Resolved"
    return reqs


def _active_caregivers(chart: dict, events: list[Event]) -> list[str]:
    active = {c["name"]: True for c in chart.get("caregivers", [])}
    for ev in events:
        if ev.type == "caregiver_linked":
            active[ev.data.get("caregiver", ev.actor_name)] = True
        elif ev.type == "caregiver_unlinked":
            active[ev.data.get("caregiver", ev.actor_name)] = False
    return [n for n, a in active.items() if a]


# ---------------------------------------------------------------- formatting


def _when(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%b %d %H:%M")


def _dur(td: timedelta) -> str:
    minutes = int(td.total_seconds() // 60)
    if minutes < 60:
        return f"{minutes} min"
    h, m = divmod(minutes, 60)
    if h < 48:
        return f"{h}h{m:02d}"
    return f"{h // 24} days"


def _deadline(code: str | None) -> timedelta:
    return URGENCIES.get(code, (None, None, timedelta(hours=24)))[2]


def _urg(code: str | None) -> str:
    if code not in URGENCIES:
        return "—"
    emoji, name, _ = URGENCIES[code]
    return f"{emoji} {name}"


def _cell(text: str, limit: int = 240) -> str:
    text = " ".join(str(text).split()).replace("|", "\\|")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _who(ev: Event) -> str:
    return f"{ACTOR_ICON.get(ev.actor_type, '')} {ev.actor_name}".strip()


def _detail(ev: Event) -> str:
    d = ev.data
    parts = []
    if ev.type in ("urgency_reported", "urgency_reviewed"):
        parts.append(_urg(d.get("urgency")))
    if ev.type in ("owner_suggested", "owner_assigned"):
        parts.append(d.get("owner", ""))
    if ev.type == "phase_changed":
        parts.append(f"{d.get('from', '?')} → {d.get('to', '?')}")
    if ev.type.startswith("call_") and d.get("start"):
        parts.append(f"for {_when(datetime.fromisoformat(d['start']))}")
        if d.get("clinician"):
            parts.append(f"with {d['clinician']}")
    if ev.type == "message_delivered" and d.get("recipients"):
        parts.append(f"to {d['recipients']} caregiver(s)")
    if ev.type == "attachment_received" and d.get("file"):
        parts.append(f"📎 {d['file']}")
    if ev.content:
        parts.append(f"“{ev.content}”")
    if ev.actor_type == "ai":
        parts.append("_(AI-generated, not a clinical assessment)_")
    return _cell(" · ".join(p for p in parts if p), limit=400)


def _event_table(events: list[Event], with_request: bool) -> list[str]:
    if with_request:
        lines = ["| Date/time | Request | Who | Event | Detail |", "|---|---|---|---|---|"]
    else:
        lines = ["| Date/time | Who | Event | Detail |", "|---|---|---|---|"]
    for ev in events:
        cols = [_when(ev.ts)]
        if with_request:
            cols.append(f"#{ev.request_id}" if ev.request_id else "—")
        cols += [_cell(_who(ev), 60), ev.label, _detail(ev)]
        lines.append("| " + " | ".join(cols) + " |")
    return lines


# ---------------------------------------------------------------- report


def build_report(log: EventLog, chart: dict, since: datetime, until: datetime | None = None,
                 generated_by: str = "", now: datetime | None = None) -> str:
    """Builds the Markdown report for the patient in `chart`, for the period [since, until]."""
    now = now or now_utc()
    until = until or now
    pid = chart["record_number"]

    everything = log.patient_events(pid, until=until)
    period = [e for e in everything if e.ts >= since]
    reqs = _build_requests(everything)
    chain_ok, chain_msg = log.verify_integrity()

    L: list[str] = []
    L.append(f"# Patient report: {chart['name']}")
    L.append("")
    L.append(f"**Record:** {pid} · **Period:** {_when(since)} to {_when(until)} ({TZ.key})  ")
    L.append(f"**Generated:** {_when(now)}" + (f" by {generated_by}" if generated_by else "") + "  ")
    L.append(f"**Audit trail integrity:** {'✅' if chain_ok else '⚠️'} {chain_msg}")
    L.append("")
    L.append(
        "> Generated from the Vilma interaction log. It does not replace the medical record. "
        "Content marked 🤖 was generated by AI; it only organizes what the family sent and is "
        "not a clinical assessment."
    )
    L.append("")

    # 1. Care plan and crisis plan
    L.append("## 1. Care plan and what to do in a crisis")
    L.append("")
    plan = chart.get("care_plan", {})
    L.append(f"- **Goals of care:** {plan.get('goals') or '⚠️ not recorded'}")
    L.append(f"- **Advance directives:** {plan.get('advance_directives') or '⚠️ not recorded'}")
    L.append(f"- **Preferred place of care:** {plan.get('preferred_place') or '—'}")
    L.append(f"- **Crisis plan:** {plan.get('crisis_plan') or '⚠️ not recorded'}")
    if chart.get("pps") is not None:
        L.append(f"- **PPS (Palliative Performance Scale):** {chart['pps']}%" + (
            f" (assessed {chart['pps_date']})" if chart.get("pps_date") else ""))
    if plan.get("updated_at"):
        L.append(f"- _Plan updated {plan['updated_at']}._")
    L.append("")

    # 2. Chart
    L.append("## 2. Patient summary")
    L.append("")
    age = ""
    if chart.get("birth_date"):
        b = date.fromisoformat(chart["birth_date"])
        today = until.astimezone(TZ).date()
        age = f", {today.year - b.year - ((today.month, today.day) < (b.month, b.day))} years old"
    L.append(f"- **Patient:** {chart['name']}{age}")
    diag = chart.get("primary_diagnosis", "—")
    if chart.get("secondary_diagnoses"):
        diag += " (" + ", ".join(chart["secondary_diagnoses"]) + ")"
    L.append(f"- **Diagnosis:** {diag}")
    if chart.get("comorbidities"):
        L.append(f"- **Comorbidities:** {', '.join(chart['comorbidities'])}")
    if chart.get("devices"):
        L.append(f"- **Devices:** {', '.join(chart['devices'])}")
    if chart.get("symptoms_and_care"):
        L.append(f"- **Symptoms and care:** {', '.join(chart['symptoms_and_care'])}")
    if chart.get("medications"):
        L.append("- **Current medications:**")
        for m in chart["medications"]:
            L.append(f"  - {m['name']} {m.get('dose', '')} · {m.get('schedule', '')}".rstrip(" ·"))
    L.append(f"- **Attending clinician:** {chart.get('attending_clinician', '—')}")
    cg = _active_caregivers(chart, everything)
    L.append(f"- **Linked caregivers ({len(cg)}):** {', '.join(cg) or '—'}")
    L.append("")

    # 3. Actions
    open_reqs = sorted((r for r in reqs.values() if r.is_open),
                       key=lambda r: (_URGENCY_ORDER.get(r.urgency, 3), r.opened_at))
    L.append("## 3. Needs attention")
    L.append("")
    if not open_reqs:
        L.append("No open requests.")
    else:
        L.append("| Urgency | Request | Subject | Phase | Owner | Opened | Status |")
        L.append("|---|---|---|---|---|---|---|")
        for r in open_reqs:
            urg = _urg(r.urgency) if r.source == "family" else "📋 Team request"
            if r.urgency_reviewed and r.urgency_reported and r.urgency_reviewed != r.urgency_reported:
                urg += f" (family: {URGENCIES[r.urgency_reported][0]})"
            elif r.urgency_reported and not r.urgency_reviewed:
                urg += " _(not reviewed)_"
            owner = r.owner_assigned or (f"{r.owner_suggested} _(AI suggestion)_" if r.owner_suggested else "—")
            if r.first_team_action is None and r.source == "family":
                waiting = until - r.opened_at
                limit = _deadline(r.urgency)
                status = (f"⏰ **no answer for {_dur(waiting)}** (deadline {_dur(limit)})"
                          if waiting > limit else f"waiting for the team for {_dur(waiting)}")
            elif r.phase == "Waiting for family":
                status = "waiting for the family"
            elif r.phase == "Answered":
                last = next((e.ts for e in reversed(r.events) if e.type == "team_answer"), None)
                status = f"answered{' ' + _when(last) if last else ''}; waiting for reply or closing"
            else:
                status = f"in progress since {_when(r.first_team_action or r.opened_at)}"
            L.append(f"| {urg} | #{r.id} | {_cell(r.subject or '—', 120)} | {r.phase} | {owner} "
                     f"| {_when(r.opened_at)} | {status} |")
    L.append("")

    upcoming = []
    for r in reqs.values():
        for call in r.calls.values():
            if call.get("status") in ("scheduled", "rescheduled") and call.get("start"):
                start = datetime.fromisoformat(call["start"])
                if start >= until - timedelta(hours=1):
                    upcoming.append((start, r, call))
    if upcoming:
        L.append("**Scheduled calls**")
        L.append("")
        for start, r, call in sorted(upcoming, key=lambda x: x[0]):
            link = f" · [call link]({call['call_link']})" if call.get("call_link") else ""
            L.append(f"- {_when(start)} · #{r.id} · {call.get('clinician', 'team')}{link}")
        L.append("")

    gaps = [r for r in open_reqs if r.exam_gaps]
    if gaps:
        L.append("**Lab results waiting for the team to check**")
        L.append("")
        for r in gaps:
            L.append(f"- #{r.id}: 🤖 {r.exam_gaps} _(list suggested by AI, please check)_")
        L.append("")

    # 4. Overview
    in_period = {e.request_id for e in period if e.request_id}
    new = [r for r in reqs.values() if since <= r.opened_at <= until]
    resolved = [r for r in reqs.values() if r.resolved_at and since <= r.resolved_at <= until]
    diverging = [r for r in reqs.values() if r.id in in_period and r.urgency_reviewed
                 and r.urgency_reported and r.urgency_reviewed != r.urgency_reported]
    answered = [r for r in new if r.first_team_action and r.source == "family"]
    count = defaultdict(int)
    for r in new:
        count[r.urgency_reported] += 1

    L.append("## 4. Period overview")
    L.append("")
    L.append(f"- **Interactions recorded:** {len(period)}")
    L.append(f"- **New requests:** {len(new)} "
             f"({', '.join(f'{URGENCIES[k][0]} {v}' for k, v in count.items() if k in URGENCIES) or 'none'})")
    L.append(f"- **Resolved in the period:** {len(resolved)} · **Open now:** {len(open_reqs)}")
    if answered:
        secs = median((r.first_team_action - r.opened_at).total_seconds() for r in answered)
        on_time = sum(1 for r in answered if r.first_team_action - r.opened_at <= _deadline(r.urgency))
        L.append(f"- **Time to the team's first action (median):** {_dur(timedelta(seconds=secs))} "
                 f"· within deadline: {on_time}/{len(answered)}")
    L.append(f"- **Urgency changed by the team after review:** {len(diverging)}")
    L.append("")

    # 5. History per request
    L.append("## 5. Requests active in the period")
    L.append("")
    if not in_period:
        L.append("No request activity in the period.")
        L.append("")
    for r in sorted((reqs[i] for i in in_period), key=lambda r: r.opened_at):
        state = "✅ resolved" if not r.is_open else f"🟠 open ({r.phase})"
        if r.source == "family" and r.first_team_action:
            t = r.first_team_action - r.opened_at
            ok = "✅" if t <= _deadline(r.urgency) else "⏰"
            state += f" · team's first action after {_dur(t)} {ok} (deadline {_dur(_deadline(r.urgency))})"
        L.append(f"### #{r.id} · {_cell(r.subject or 'no subject', 120)}")
        L.append("")
        L.append(f"Opened {_when(r.opened_at)} by {r.opened_by} ({r.source}) · {_urg(r.urgency)} · {state}")
        L.append("")
        earlier = [e for e in r.events if e.ts < since]
        if earlier:
            L.append(f"_{len(earlier)} event(s) before the period omitted. "
                     f"Last one: {_when(earlier[-1].ts)} · {earlier[-1].label}._")
            L.append("")
        L += _event_table([e for e in r.events if e.ts >= since], with_request=False)
        L.append("")

    # 6. Timeline
    L.append("## 6. Full timeline")
    L.append("")
    if period:
        L += _event_table(period, with_request=True)
    else:
        L.append("No interactions in the period.")
    L.append("")
    L.append("---")
    L.append(f"Legend: 👪 family · 🩺 team · 🤖 AI · ⚙️ system. Times in {TZ.key}. "
             "Events imported from Pipefy use Pipefy's timestamps.")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- CLI


def _parse_dt(txt: str) -> datetime:
    dt = datetime.fromisoformat(txt)
    return dt if dt.tzinfo else dt.replace(tzinfo=TZ)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Audit / shift-handoff report")
    p.add_argument("--chart", required=True, help="patient chart JSON")
    p.add_argument("--db", default="data/events.db")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--hours", type=float, default=12, help="last N hours (default 12)")
    g.add_argument("--since", help='start, e.g. "2026-12-06 19:00"')
    p.add_argument("--until", help="end of the period (default: now)")
    p.add_argument("--by", default="", help="who generated it (shown in the header)")
    p.add_argument("--out", help="output .md file (default: print)")
    a = p.parse_args(argv)

    chart = json.loads(Path(a.chart).read_text(encoding="utf-8"))
    until = _parse_dt(a.until) if a.until else now_utc()
    since = _parse_dt(a.since) if a.since else until - timedelta(hours=a.hours)
    log = EventLog(a.db)
    md = build_report(log, chart, since, until, generated_by=a.by)
    log.close()
    if a.out:
        Path(a.out).write_text(md, encoding="utf-8")
        print(f"Report saved to {a.out}")
    else:
        print(md)


if __name__ == "__main__":
    main()
