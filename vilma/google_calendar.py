"""Google Calendar integration for calls between the team and the family.

- Looks up the team's free slots (freebusy).
- Creates the call with a Google Meet link and invites caregivers who have an email.
  Google sends the invitation and email reminders; the bot announces it in Telegram.
- Reschedules and cancels, notifying every guest.

Privacy: the event never carries diagnosis, symptoms or the patient's full name.
Only the first name and the request number. Clinical context stays in Pipefy.

Setup (once):
1. Google Cloud Console → create a project → enable "Google Calendar API".
2. OAuth consent screen ("External", testing mode, with your email).
3. Credentials → "OAuth client ID" → "Desktop app" → download as
   `config/google_credentials.json`.
4. Run `python -m vilma.google_calendar --authorize`. The token is saved to
   `config/google_token.json` (gitignored).
5. Optional: create a "Vilma" calendar and put its ID in GOOGLE_CALENDAR_ID in .env.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/calendar"]
TZ_NAME = os.environ.get("VILMA_TZ", "America/Sao_Paulo")
DEFAULT_CREDENTIALS = Path("config/google_credentials.json")
DEFAULT_TOKEN = Path("config/google_token.json")


@dataclass
class Call:
    calendar_event_id: str
    start: datetime
    end: datetime
    event_link: str
    call_link: str | None
    guests: list[str]

    def as_data(self) -> dict:
        """Shape used in audit events."""
        return {
            "calendar_event_id": self.calendar_event_id,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "event_link": self.event_link,
            "call_link": self.call_link,
            "guests": len(self.guests),
        }


def build_service(credentials: Path = DEFAULT_CREDENTIALS, token: Path = DEFAULT_TOKEN):
    """Authenticates via OAuth (opens the browser the first time) and returns the service."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = None
    if token.exists():
        creds = Credentials.from_authorized_user_file(str(token), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not credentials.exists():
                raise FileNotFoundError(
                    f"{credentials} not found. See the instructions at the top of vilma/google_calendar.py."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials), SCOPES)
            creds = flow.run_local_server(port=0)
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text(creds.to_json(), encoding="utf-8")
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


class GoogleCalendar:
    def __init__(self, service, calendar_id: str | None = None):
        self.svc = service
        self.cal = calendar_id or os.getenv("GOOGLE_CALENDAR_ID") or "primary"

    # ------------------------------------------------------------ read

    def free_slots(
        self,
        team_calendars: list[str],
        start: datetime,
        end: datetime,
        duration: timedelta = timedelta(minutes=20),
        step: timedelta = timedelta(minutes=30),
        working_hours: tuple[int, int] = (8, 20),
    ) -> list[datetime]:
        """Slots when ALL given calendars are free, within working hours."""
        resp = self.svc.freebusy().query(body={
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "timeZone": TZ_NAME,
            "items": [{"id": c} for c in team_calendars],
        }).execute()
        busy = [
            (datetime.fromisoformat(b["start"].replace("Z", "+00:00")),
             datetime.fromisoformat(b["end"].replace("Z", "+00:00")))
            for cal in resp.get("calendars", {}).values()
            for b in cal.get("busy", [])
        ]
        free = []
        t = start
        while t + duration <= end:
            local = t.astimezone(start.tzinfo)
            opens = local.replace(hour=working_hours[0], minute=0, second=0, microsecond=0)
            closes = local.replace(hour=working_hours[1], minute=0, second=0, microsecond=0)
            in_hours = opens <= local and local + duration <= closes
            clash = any(t < e and t + duration > s for s, e in busy)
            if in_hours and not clash:
                free.append(t)
            t += step
        return free

    # ------------------------------------------------------------ write

    def schedule_call(
        self,
        request_id: str,
        patient_first_name: str,
        start: datetime,
        duration: timedelta,
        clinician_email: str,
        caregiver_emails: list[str],
        video: bool = True,
    ) -> Call:
        guests = [clinician_email, *[e for e in caregiver_emails if e]]
        body = {
            "summary": f"Vilma · call with the care team ({patient_first_name}) #{request_id}",
            "description": (
                "Call scheduled by the palliative care team through Vilma.\n"
                "If you can't make it, say so in the chat and we will reschedule.\n"
                "If things get worse before the call, follow the crisis plan "
                "the team left in the chat."
            ),
            "start": {"dateTime": start.isoformat(), "timeZone": TZ_NAME},
            "end": {"dateTime": (start + duration).isoformat(), "timeZone": TZ_NAME},
            "attendees": [{"email": e} for e in guests],
            "guestsCanModify": False,
            "guestsCanInviteOthers": False,
            "visibility": "private",
            "reminders": {"useDefault": False, "overrides": [
                {"method": "email", "minutes": 120},
                {"method": "popup", "minutes": 15},
            ]},
            "extendedProperties": {"private": {"vilma_request": request_id}},
        }
        if video:
            body["conferenceData"] = {"createRequest": {
                "requestId": uuid.uuid4().hex,
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }}
        ev = self.svc.events().insert(
            calendarId=self.cal, body=body, sendUpdates="all",
            conferenceDataVersion=1 if video else 0,
        ).execute()
        return self._to_call(ev)

    def reschedule(self, calendar_event_id: str, new_start: datetime, duration: timedelta) -> Call:
        ev = self.svc.events().patch(
            calendarId=self.cal, eventId=calendar_event_id, sendUpdates="all",
            body={
                "start": {"dateTime": new_start.isoformat(), "timeZone": TZ_NAME},
                "end": {"dateTime": (new_start + duration).isoformat(), "timeZone": TZ_NAME},
            },
        ).execute()
        return self._to_call(ev)

    def cancel(self, calendar_event_id: str) -> None:
        self.svc.events().delete(
            calendarId=self.cal, eventId=calendar_event_id, sendUpdates="all"
        ).execute()

    @staticmethod
    def _to_call(ev: dict) -> Call:
        meet = next(
            (p["uri"] for p in ev.get("conferenceData", {}).get("entryPoints", [])
             if p.get("entryPointType") == "video"),
            ev.get("hangoutLink"),
        )
        return Call(
            calendar_event_id=ev["id"],
            start=datetime.fromisoformat(ev["start"]["dateTime"]),
            end=datetime.fromisoformat(ev["end"]["dateTime"]),
            event_link=ev.get("htmlLink", ""),
            call_link=meet,
            guests=[a["email"] for a in ev.get("attendees", [])],
        )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--authorize", action="store_true", help="run the OAuth login and save the token")
    if p.parse_args().authorize:
        build_service()
        print(f"Authorized. Token saved to {DEFAULT_TOKEN}.")
