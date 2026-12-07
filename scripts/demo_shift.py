"""Generates a fictional night shift and its handoff report.

    .venv/bin/python scripts/demo_shift.py

Output: docs/examples/shift-report.md (100% synthetic data).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vilma.events import Event, EventLog  # noqa: E402
from vilma.pipefy_sync import import_card  # noqa: E402
from vilma.report import TZ, build_report  # noqa: E402

PID = "TEST-0001"
SON, DAUGHTER = "Son (fictional)", "Daughter (fictional)"
NURSE_ANA, NURSE_CARLA = "Nurse Ana (fictional)", "Nurse Carla (fictional)"
DR_MARCOS, DR_SAMPLE = "Dr. Marcos (fictional)", "Dr. Sample (fictional)"
BOT, AI = "Vilma bot", "Claude"


def t(day: int, hour: str) -> datetime:
    h, m = map(int, hour.split(":"))
    return datetime(2026, 12, day, h, m, tzinfo=TZ)


def scenario() -> list[Event]:
    E = Event
    return [
        # Before the shift
        E(t(6, "08:00"), PID, "caregiver_linked", "family", SON, data={"caregiver": SON}),
        E(t(6, "08:05"), PID, "caregiver_linked", "family", DAUGHTER, data={"caregiver": DAUGHTER}),
        E(t(6, "10:00"), PID, "request_opened", "team", NURSE_ANA, "Follow-up lab tests",
          "R-0007", {"source": "team"}),
        E(t(6, "10:00"), PID, "exams_requested", "team", NURSE_ANA,
          "Complete blood count, creatinine, potassium", "R-0007"),
        E(t(6, "10:01"), PID, "message_delivered", "system", BOT,
          "Lab order sent", "R-0007", {"recipients": 2}),
        E(t(6, "15:20"), PID, "exams_received", "family", DAUGHTER, "", "R-0007",
          {"file": "lab-results.pdf"}),
        E(t(6, "15:21"), PID, "ai_exam_gaps", "ai", AI,
          "Ordered: blood count, creatinine, potassium. Received: blood count, creatinine. "
          "Possibly missing: potassium.", "R-0007"),
        E(t(6, "15:21"), PID, "phase_changed", "system", BOT, "", "R-0007",
          {"from": "Waiting for family", "to": "Lab results under review"}),

        # Night shift: Dec 6 19:00 to Dec 7 07:00
        E(t(6, "19:42"), PID, "request_opened", "family", DAUGHTER,
          "Mom threw up twice after dinner and won't drink water.", "R-0008"),
        E(t(6, "19:42"), PID, "urgency_reported", "family", DAUGHTER, "", "R-0008", {"urgency": "amber"}),
        E(t(6, "19:43"), PID, "ai_question", "ai", AI,
          "Since what time has she been vomiting? Did she take the ondansetron today?", "R-0008"),
        E(t(6, "19:45"), PID, "family_message", "family", DAUGHTER,
          "Since about 7 pm. She took ondansetron at 8 am.", "R-0008"),
        E(t(6, "19:46"), PID, "ai_summary", "ai", AI,
          "Family reports 2 episodes of vomiting after dinner (since ~7 pm) and refusing fluids. "
          "Last ondansetron at 8 am (prescription: every 8 h if nauseous).", "R-0008",
          {"subject": "Vomiting after dinner and refusing fluids"}),
        E(t(6, "19:46"), PID, "owner_suggested", "ai", AI, "", "R-0008", {"owner": "Nursing"}),
        E(t(6, "19:46"), PID, "phase_changed", "system", BOT, "", "R-0008",
          {"from": "New request", "to": "Waiting for team"}),
        E(t(6, "20:30"), PID, "urgency_reviewed", "team", NURSE_CARLA, "", "R-0008", {"urgency": "amber"}),
        E(t(6, "20:30"), PID, "owner_assigned", "team", NURSE_CARLA, "", "R-0008", {"owner": "Nursing"}),
        E(t(6, "20:41"), PID, "team_answer", "team", NURSE_CARLA,
          "You can give the ondansetron now, as prescribed. Offer fluids in small sips "
          "every 15 minutes. If she vomits again in the next 2 hours, write here.", "R-0008"),
        E(t(6, "20:41"), PID, "message_delivered", "system", BOT, "Team answer delivered",
          "R-0008", {"recipients": 2}),
        E(t(6, "20:41"), PID, "phase_changed", "team", NURSE_CARLA, "", "R-0008",
          {"from": "Waiting for team", "to": "Answered"}),
        E(t(6, "21:00"), PID, "caregiver_linked", "family", "Hired caregiver (fictional)",
          data={"caregiver": "Hired caregiver (fictional)"}),
        E(t(6, "21:05"), PID, "status_shared", "system", BOT, data={"open": 2}),

        E(t(6, "23:05"), PID, "request_opened", "family", SON,
          "The catheter bag has had no urine since the afternoon and she complains of belly pain.", "R-0009"),
        E(t(6, "23:05"), PID, "urgency_reported", "family", SON, "", "R-0009", {"urgency": "red"}),
        E(t(6, "23:05"), PID, "urgent_alert", "system", BOT,
          "Fixed message with the crisis plan sent to the family; email to the on-call clinician.",
          "R-0009"),
        E(t(6, "23:06"), PID, "attachment_received", "family", SON, "", "R-0009", {"file": "bag-photo.jpg"}),
        E(t(6, "23:07"), PID, "ai_summary", "ai", AI,
          "Family reports no urine output in the catheter bag since the afternoon and abdominal pain. "
          "Photo of the bag attached.", "R-0009", {"subject": "No catheter output and abdominal pain"}),
        E(t(6, "23:07"), PID, "owner_suggested", "ai", AI, "", "R-0009", {"owner": "Nursing"}),
        E(t(6, "23:12"), PID, "owner_assigned", "team", DR_MARCOS, "", "R-0009", {"owner": "Physician"}),
        E(t(6, "23:14"), PID, "team_answer", "team", DR_MARCOS, "I'll call you right now.", "R-0009"),
        E(t(6, "23:14"), PID, "message_delivered", "system", BOT, "Team answer delivered",
          "R-0009", {"recipients": 3}),
        E(t(6, "23:28"), PID, "call_held", "team", DR_MARCOS,
          "12-minute call. The catheter was kinked under her leg; after repositioning it drained again. "
          "Family asked to watch pain and output over the next hour.", "R-0009", {"clinician": DR_MARCOS}),
        E(t(7, "00:35"), PID, "family_message", "family", SON,
          "It drained a lot and she's calmer, she fell asleep.", "R-0009"),
        E(t(7, "00:40"), PID, "request_resolved", "team", DR_MARCOS, "", "R-0009"),

        E(t(7, "01:30"), PID, "request_opened", "family", DAUGHTER,
          "A purple bruise showed up on her left arm.", "R-0010"),
        E(t(7, "01:30"), PID, "urgency_reported", "family", DAUGHTER, "", "R-0010", {"urgency": "amber"}),
        E(t(7, "01:31"), PID, "attachment_received", "family", DAUGHTER, "", "R-0010", {"file": "arm-photo.jpg"}),
        E(t(7, "01:32"), PID, "ai_question", "ai", AI, "Did she bump her arm or fall in the last few hours?", "R-0010"),
        E(t(7, "01:34"), PID, "family_message", "family", DAUGHTER, "Not that we saw.", "R-0010"),
        E(t(7, "01:35"), PID, "ai_summary", "ai", AI,
          "Purple bruise on the left arm noticed at 1:30 am, no known injury. Photo attached.",
          "R-0010", {"subject": "Purple bruise on the left arm"}),
        E(t(7, "01:35"), PID, "owner_suggested", "ai", AI, "", "R-0010", {"owner": "Physician"}),

        E(t(7, "02:10"), PID, "request_opened", "family", SON,
          "Can we move the lactulose to the morning?", "R-0011"),
        E(t(7, "02:10"), PID, "urgency_reported", "family", SON, "", "R-0011", {"urgency": "green"}),
        E(t(7, "02:11"), PID, "ai_summary", "ai", AI, "Family asks whether the lactulose time can change.",
          "R-0011", {"subject": "Changing the lactulose time"}),
        E(t(7, "02:11"), PID, "owner_suggested", "ai", AI, "", "R-0011", {"owner": "Physician"}),

        E(t(7, "06:00"), PID, "request_opened", "team", NURSE_CARLA,
          "Skin over the sacrum", "R-0012", {"source": "team"}),
        E(t(7, "06:00"), PID, "team_request", "team", NURSE_CARLA,
          "Please send a photo of the skin over the tailbone so we can assess it.", "R-0012"),
        E(t(7, "06:01"), PID, "message_delivered", "system", BOT, "Team request delivered",
          "R-0012", {"recipients": 3}),
        E(t(7, "06:50"), PID, "call_scheduled", "team", NURSE_CARLA, "", "R-0008", {
            "calendar_event_id": "demo-evt-1", "start": t(7, "10:00").isoformat(),
            "clinician": DR_SAMPLE, "call_link": "https://meet.google.com/xxx-demo-xxx"}),
    ]


def demo_pipefy_card() -> dict:
    """Simulates Pipefy's JSON for R-0012 (phase moved by the team in the interface)."""
    return {
        "id": "R-0012",
        "phases_history": [
            {"phase": {"name": "New request"}, "firstTimeIn": "2026-12-07T09:00:00Z"},
            {"phase": {"name": "Waiting for family"}, "firstTimeIn": "2026-12-07T09:01:30Z"},
        ],
        "comments": [{"id": "c1", "created_at": "2026-12-07T09:02:00Z",
                      "text": "Patient bedbound for 5 days, assess pressure injury risk.",
                      "author": {"name": NURSE_CARLA}}],
    }


def main() -> None:
    db = ROOT / "data" / "demo-events.db"
    db.unlink(missing_ok=True)
    log = EventLog(db)
    for ev in scenario():
        log.record(ev)
    import_card(log, demo_pipefy_card(), PID)
    chart = json.loads((ROOT / "data" / "sample-patient.json").read_text(encoding="utf-8"))
    md = build_report(log, chart, since=t(6, "19:00"), until=t(7, "07:00"),
                      generated_by=f"{DR_SAMPLE}, day shift", now=t(7, "07:00"))
    out = ROOT / "docs" / "examples" / "shift-report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    log.close()
    print(f"Report saved to {out}")


if __name__ == "__main__":
    main()
