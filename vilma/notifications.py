"""Caregiver notifications and flows that combine calendar, chat and audit log.

Rules:
- Every message from the team goes to ALL of the patient's active caregivers.
- Every delivery and every scheduled call becomes an event in the audit log.
- The bot never writes clinical content of its own: it only relays the team's
  text or fixed operational messages (status, call time).
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Protocol

from .events import Event, EventLog, now_utc
from .google_calendar import GoogleCalendar
from .report import TZ, _build_requests

# Plain language for the family (pipe phase → status).
FAMILY_STATUS = {
    "New request": "received, waiting for the team",
    "Waiting for team": "received, waiting for the team",
    "In progress": "the team is working on your request",
    "Waiting for family": "the team needs some information from you",
    "Lab results under review": "lab results with the team for review",
    "Call scheduled": "call scheduled with the team",
    "Answered": "answered by the team",
    "Resolved": "closed",
}


class Channel(Protocol):
    def send(self, to: str, text: str) -> None: ...


class TelegramChannel:
    """Sends through the Telegram Bot API (no extra libraries)."""

    def __init__(self, token: str | None = None):
        self.token = token or os.environ["TELEGRAM_BOT_TOKEN"]

    def send(self, to: str, text: str) -> None:
        import requests

        r = requests.post(
            f"https://api.telegram.org/bot{self.token}/sendMessage",
            json={"chat_id": to, "text": text, "disable_web_page_preview": True},
            timeout=15,
        )
        r.raise_for_status()


def _active(caregivers: list[dict]) -> list[dict]:
    return [c for c in caregivers if c.get("active", True) and c.get("telegram_id")]


def _when(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%b %d at %H:%M")


class Notifier:
    def __init__(self, log: EventLog, channel: Channel, calendar: GoogleCalendar | None = None):
        self.log = log
        self.channel = channel
        self.calendar = calendar

    # ---------------------------------------------------------- base send

    def _send_to_all(self, patient_id: str, caregivers: list[dict], text: str,
                     request_id: str | None, reason: str) -> int:
        sent, failures = 0, []
        for c in _active(caregivers):
            try:
                self.channel.send(str(c["telegram_id"]), text)
                sent += 1
            except Exception as e:  # record the failure, keep sending to the others
                failures.append(f"{c['name']}: {type(e).__name__}")
        self.log.record(Event(
            ts=now_utc(), patient_id=patient_id, request_id=request_id,
            type="message_delivered", actor_type="system", actor_name="Vilma bot",
            content=text,
            data={"recipients": sent, "reason": reason, "failures": failures},
        ))
        return sent

    # ---------------------------------------------------------- flows

    def deliver_answer(self, patient_id: str, caregivers: list[dict], request_id: str,
                       team_text: str, clinician: str) -> int:
        """Relays the answer written by the team to every caregiver."""
        msg = f"Answer from the team ({clinician}) about request #{request_id}:\n\n{team_text}"
        return self._send_to_all(patient_id, caregivers, msg, request_id, "answer")

    def share_status(self, patient_id: str, caregivers: list[dict], asked_by: str = "team") -> str:
        """Sends caregivers the status of open requests, in plain language."""
        reqs = _build_requests(self.log.patient_events(patient_id))
        open_reqs = sorted((r for r in reqs.values() if r.is_open), key=lambda r: r.opened_at)
        if not open_reqs:
            msg = "Request status: no open requests with the team right now."
        else:
            lines = ["Status of your requests with the team:"]
            for r in open_reqs:
                lines.append(f"• #{r.id} ({_when(r.opened_at)}): {FAMILY_STATUS.get(r.phase, r.phase)}")
                for call in r.calls.values():
                    if call.get("status") in ("scheduled", "rescheduled") and call.get("start"):
                        lines.append(f"   call scheduled for {_when(datetime.fromisoformat(call['start']))}")
            msg = "\n".join(lines)
        self._send_to_all(patient_id, caregivers, msg, None, "status")
        self.log.record(Event(
            ts=now_utc(), patient_id=patient_id, type="status_shared",
            actor_type="system", actor_name="Vilma bot",
            data={"asked_by": asked_by, "open": len(open_reqs)},
        ))
        return msg

    def schedule_call(self, patient: dict, caregivers: list[dict], request_id: str,
                      start: datetime, clinician: str, clinician_email: str,
                      duration: timedelta = timedelta(minutes=20)):
        """Creates the Google Calendar event, records it and announces it in the chat."""
        if self.calendar is None:
            raise RuntimeError("Notifier has no calendar configured")
        call = self.calendar.schedule_call(
            request_id=request_id,
            patient_first_name=patient["name"].split()[0],
            start=start, duration=duration,
            clinician_email=clinician_email,
            caregiver_emails=[c.get("email") for c in caregivers if c.get("active", True)],
        )
        self.log.record(Event(
            ts=now_utc(), patient_id=patient["record_number"], request_id=request_id,
            type="call_scheduled", actor_type="team", actor_name=clinician,
            data={**call.as_data(), "clinician": clinician},
        ))
        text = f"Call scheduled with {clinician} for {_when(call.start)} (request #{request_id})."
        if call.call_link:
            text += f"\nCall link: {call.call_link}"
        text += "\nIf that time doesn't work, reply here and we will reschedule."
        self._send_to_all(patient["record_number"], caregivers, text, request_id, "call")
        return call

    def reschedule_call(self, patient: dict, caregivers: list[dict], request_id: str,
                        calendar_event_id: str, new_start: datetime, clinician: str,
                        duration: timedelta = timedelta(minutes=20)):
        call = self.calendar.reschedule(calendar_event_id, new_start, duration)
        self.log.record(Event(
            ts=now_utc(), patient_id=patient["record_number"], request_id=request_id,
            type="call_rescheduled", actor_type="team", actor_name=clinician,
            data={**call.as_data(), "clinician": clinician},
        ))
        self._send_to_all(
            patient["record_number"], caregivers,
            f"The call for request #{request_id} was moved to {_when(call.start)}.",
            request_id, "call")
        return call

    def cancel_call(self, patient: dict, caregivers: list[dict], request_id: str,
                    calendar_event_id: str, clinician: str, reason: str = "") -> None:
        self.calendar.cancel(calendar_event_id)
        self.log.record(Event(
            ts=now_utc(), patient_id=patient["record_number"], request_id=request_id,
            type="call_canceled", actor_type="team", actor_name=clinician,
            content=reason, data={"calendar_event_id": calendar_event_id},
        ))
        self._send_to_all(
            patient["record_number"], caregivers,
            f"The call for request #{request_id} was canceled by the team."
            + (f" Reason: {reason}" if reason else ""),
            request_id, "call")
