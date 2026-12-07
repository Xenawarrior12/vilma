import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from vilma.events import Event, EventLog
from vilma.google_calendar import GoogleCalendar
from vilma.notifications import Notifier
from vilma.pipefy_sync import import_card
from vilma.report import TZ, build_report

PID = "TEST-0001"
CHART = {
    "name": "Helena Sample Souza", "record_number": PID, "birth_date": "1951-03-14",
    "primary_diagnosis": "Pancreatic cancer",
    "caregivers": [
        {"name": "Son", "telegram_id": "1", "email": "son@example.com", "active": True},
        {"name": "Daughter", "telegram_id": "2", "email": "daughter@example.com", "active": True},
        {"name": "Former caregiver", "telegram_id": "3", "active": False},
    ],
}


def t(day, h, m=0):
    return datetime(2026, 12, day, h, m, tzinfo=TZ)


@pytest.fixture
def log():
    r = EventLog(":memory:")
    yield r
    r.close()


def ev(ts, type_, actor="family", name="Daughter", rid="R-1", content="", **data):
    return Event(ts, PID, type_, actor, name, content, rid, data)


# ------------------------------------------------------------ audit log

def test_events_cannot_be_changed_or_deleted(log):
    log.record(ev(t(6, 20), "request_opened", content="pain"))
    with pytest.raises(sqlite3.IntegrityError):
        log._con.execute("UPDATE events SET content = 'something else'")
    with pytest.raises(sqlite3.IntegrityError):
        log._con.execute("DELETE FROM events")


def test_tampering_breaks_the_chain(log):
    log.record(ev(t(6, 20), "request_opened", content="pain"))
    log.record(ev(t(6, 21), "family_message", content="worse"))
    assert log.verify_integrity()[0]
    log._con.execute("DROP TRIGGER events_no_update")  # simulates direct database access
    log._con.execute("UPDATE events SET content = 'better' WHERE seq = 2")
    ok, msg = log.verify_integrity()
    assert not ok and "#2" in msg


def test_source_id_prevents_duplicates(log):
    card = {"id": "R-9", "phases_history": [
        {"phase": {"name": "New request"}, "firstTimeIn": "2026-12-07T09:00:00Z"},
        {"phase": {"name": "In progress"}, "firstTimeIn": "2026-12-07T09:10:00Z"}],
        "comments": [{"id": "c1", "created_at": "2026-12-07T09:11:00Z", "text": "ok",
                      "author": {"name": "Nurse Ana"}}]}
    assert import_card(log, card, PID) == 2
    assert import_card(log, card, PID) == 0


def test_unknown_type_is_rejected(log):
    with pytest.raises(ValueError):
        log.record(ev(t(6, 20), "ai_diagnosis"))


# ------------------------------------------------------------ report

def _scenario(log):
    log.record(ev(t(6, 10), "request_opened", rid="R-0", content="old"))
    log.record(ev(t(6, 11), "request_resolved", actor="team", name="Nurse Ana", rid="R-0"))
    log.record(ev(t(6, 20), "request_opened", rid="R-1", content="vomiting"))
    log.record(ev(t(6, 20), "urgency_reported", rid="R-1", urgency="amber"))
    log.record(ev(t(6, 20, 1), "ai_summary", actor="ai", name="Claude", rid="R-1",
                  content="Reports vomiting", subject="Vomiting"))
    log.record(ev(t(6, 22), "request_opened", rid="R-2", content="catheter"))
    log.record(ev(t(6, 22), "urgency_reported", rid="R-2", urgency="green"))
    log.record(ev(t(6, 22, 10), "urgency_reviewed", actor="team", name="Dr. Marcos",
                  rid="R-2", urgency="red"))


def test_report_flags_overdue_and_changed_urgency(log):
    _scenario(log)
    md = build_report(log, CHART, since=t(6, 19), until=t(7, 7), now=t(7, 7))
    assert "#R-1" in md and "no answer for 11h00" in md  # 🟡 deadline 4h
    assert "(family: 🟢)" in md
    assert "changed by the team after review:** 1" in md
    assert "AI-generated" in md
    assert "chain intact" in md


def test_report_respects_period(log):
    _scenario(log)
    md = build_report(log, CHART, since=t(6, 19), until=t(7, 7), now=t(7, 7))
    timeline = md.split("## 6.")[1]
    assert "#R-0" not in timeline
    assert "Resolved in the period:** 0" in md


def test_report_warns_missing_care_plan(log):
    md = build_report(log, CHART, since=t(6, 19), until=t(7, 7), now=t(7, 7))
    assert "Advance directives:** ⚠️ not recorded" in md


# ------------------------------------------------------------ calendar and notifications

class FakeCalendar:
    def __init__(self, busy=()):
        self.inserted = None
        self.busy = busy

    def events(self):
        fake = self

        def insert(calendarId, body, sendUpdates, conferenceDataVersion):
            fake.inserted = SimpleNamespace(body=body, sendUpdates=sendUpdates, conf=conferenceDataVersion)
            return SimpleNamespace(execute=lambda: {
                "id": "evt1", "htmlLink": "https://calendar/evt1",
                "start": body["start"], "end": body["end"], "attendees": body["attendees"],
                "conferenceData": {"entryPoints": [
                    {"entryPointType": "video", "uri": "https://meet.google.com/abc"}]},
            })
        return SimpleNamespace(insert=insert)

    def freebusy(self):
        busy = self.busy
        return SimpleNamespace(query=lambda body: SimpleNamespace(execute=lambda: {
            "calendars": {"team": {"busy": [
                {"start": a.isoformat(), "end": b.isoformat()} for a, b in busy]}}}))


class FakeChannel:
    def __init__(self):
        self.sent = []

    def send(self, to, text):
        self.sent.append((to, text))


def test_calendar_event_has_no_clinical_data():
    cal = FakeCalendar()
    GoogleCalendar(cal, "cal").schedule_call(
        "R-1", "Helena", t(7, 10), timedelta(minutes=20), "dr@example.com", ["son@example.com"])
    body = cal.inserted.body
    text = body["summary"] + body["description"]
    assert "cancer" not in text and "Souza" not in text
    assert cal.inserted.sendUpdates == "all" and cal.inserted.conf == 1
    assert body["visibility"] == "private"


def test_free_slots_respect_busy_time_and_working_hours():
    cal = FakeCalendar(busy=[(t(7, 10), t(7, 11))])
    free = GoogleCalendar(cal).free_slots(["team"], t(7, 7), t(7, 21))
    hours = {(x.hour, x.minute) for x in free}
    assert (8, 0) in hours and (10, 0) not in hours and (10, 30) not in hours
    assert (19, 30) in hours and (20, 0) not in hours and (7, 30) not in hours


def test_scheduling_a_call_notifies_active_caregivers_and_is_logged(log):
    ch = FakeChannel()
    n = Notifier(log, ch, GoogleCalendar(FakeCalendar()))
    start = datetime.now(TZ) + timedelta(days=1)
    call = n.schedule_call(CHART, CHART["caregivers"], "R-1", start, "Dr. Sample", "dr@example.com")
    assert call.call_link == "https://meet.google.com/abc"
    assert {d for d, _ in ch.sent} == {"1", "2"}
    assert [e.type for e in log.patient_events(PID)] == ["call_scheduled", "message_delivered"]
    md = build_report(log, CHART, since=datetime.now(TZ) - timedelta(hours=1))
    assert "Scheduled calls" in md and "meet.google.com/abc" in md


def test_one_caregiver_failing_does_not_block_the_others(log):
    class FlakyChannel(FakeChannel):
        def send(self, to, text):
            if to == "1":
                raise ConnectionError
            super().send(to, text)

    ch = FlakyChannel()
    Notifier(log, ch).deliver_answer(PID, CHART["caregivers"], "R-1", "You can give it.", "Nurse Ana")
    assert [d for d, _ in ch.sent] == ["2"]
    delivery = log.patient_events(PID)[-1]
    assert delivery.data["recipients"] == 1 and delivery.data["failures"]


def test_status_in_plain_language(log):
    _scenario(log)
    msg = Notifier(log, FakeChannel()).share_status(PID, CHART["caregivers"])
    assert "#R-1" in msg and "waiting for the team" in msg and "#R-0" not in msg
    assert log.patient_events(PID)[-1].type == "status_shared"
