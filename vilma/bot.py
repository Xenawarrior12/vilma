"""Vilma's Telegram bot (v1).

    .venv/bin/python -m vilma.bot

Flows:
- /link CODE → name → terms → caregiver linked to the patient
- message (text, photo, PDF) → urgency buttons → AI asks follow-ups and summarizes → Pipefy card
- messages sent in a row become one request: the bot waits 60 s without a new message before acting
- if the patient already has an open request, the family picks with a button whether it is the same
  subject (the AI only suggests); if so, it becomes a comment on the card, which goes back to
  "Waiting for team" if it had been answered
- 🔴 → crisis plan written by the team (fixed text, no AI) + card with a red label
- every 30 s: answers and requests from the team in Pipefy are delivered to every caregiver
- /urgent, /status, /cancel, /help
"""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

from .events import Event, EventLog, now_utc  # noqa: E402
from .notifications import Notifier  # noqa: E402
from .pipefy import Pipefy  # noqa: E402
from .telegram import Telegram  # noqa: E402
from .triage import Triager  # noqa: E402

log = logging.getLogger("vilma")
STATE = ROOT / "data" / "bot_state.json"
BOT = "Vilma bot"
WINDOW = 60           # seconds without a new message before assuming the family finished writing
ANSWER_WAIT = 600     # with no answer to the AI's questions, the request goes to the team anyway
BACK_TO_TEAM = ("Answered", "Waiting for family")

URG = {"r": ("🔴 Urgent now", "red"), "y": ("🟡 Today", "amber"), "g": ("🟢 Can wait", "green")}
LABEL = {"r": "🔴 Urgent", "y": "🟡 Today", "g": "🟢 Can wait"}
URG_BUTTONS = [[("🔴 Now", "urg:r"), ("🟡 Today", "urg:y"), ("🟢 Can wait", "urg:g")]]

HELP = ("How to use Vilma:\n"
        "• Write your question or request. You can send photos and PDFs.\n"
        "• Choose the urgency with the buttons.\n"
        "• The team's answer arrives here, for every caregiver.\n\n"
        "/urgent shows the team's plan for emergencies\n"
        "/status shows your open requests\n"
        "/cancel discards a request that hasn't been sent yet\n\n"
        "Vilma is not an emergency service.")


def terms(patient_name: str) -> str:
    return (f"Before we start, an agreement:\n\n"
            f"• Vilma is a channel to talk with {patient_name}'s palliative care team. "
            f"It is not an emergency service.\n"
            f"• Your messages are recorded and shared with the team and with the other "
            f"linked caregivers.\n"
            f"• An AI organizes requests for the team. It does not give advice: the team always answers.\n\n"
            f"Do you agree?")


class Bot:
    def __init__(self, tg: Telegram, pipefy: Pipefy, triager: Triager, log_: EventLog,
                 state_path: Path = STATE):
        self.tg, self.pf, self.ai, self.log = tg, pipefy, triager, log_
        self.state_path = state_path
        self.st = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        self.st.setdefault("offset", None)
        self.st.setdefault("chats", {})
        self.st.setdefault("seq", 0)
        self.st.setdefault("delivered", [])
        self.notifier = Notifier(log_, _TgChannel(tg))

    # ------------------------------------------------------------ state

    def save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.st, ensure_ascii=False, indent=1), encoding="utf-8")

    def chat(self, chat_id) -> dict:
        return self.st["chats"].setdefault(str(chat_id), {"stage": "start"})

    def link(self, chat_id) -> dict | None:
        c = self.chat(chat_id)
        if c.get("patient_id"):
            return c
        cg = self.pf.caregiver_by_chat(str(chat_id))
        if cg and cg.patient_ids:
            pat = self.pf.patient(cg.patient_ids[0])
            c.update(stage="idle", patient_id=pat.record_id, record_number=pat.record_number,
                     caregiver_id=cg.record_id, name=cg.name)
            return c
        return None

    def ev(self, record: str, type_: str, actor: str, name: str, content: str = "", rid: str | None = None,
           **data) -> None:
        self.log.record(Event(now_utc(), record, type_, actor, name, content, rid, data))

    def caregivers(self, patient_id: str) -> list[dict]:
        return [c.as_dict() for c in self.pf.caregivers(patient_id)]

    # ------------------------------------------------------------ input

    def handle(self, upd: dict) -> None:
        if "callback_query" in upd:
            return self._button(upd["callback_query"])
        msg = upd.get("message")
        if not msg:
            return
        chat_id = msg["chat"]["id"]
        text = (msg.get("text") or msg.get("caption") or "").strip()
        c = self.chat(chat_id)

        if text.startswith("/start") or text.startswith("/help"):
            if self.link(chat_id):
                return self.tg.send(chat_id, HELP)
            return self.tg.send(chat_id, "Hi! I'm Vilma, the channel between the family and the palliative "
                                         "care team.\n\nTo start, send /link followed by the code the team "
                                         "gave you. Example: /link HX4K9P")
        if text.startswith("/link"):
            parts = text.split()
            if len(parts) < 2:
                return self.tg.send(chat_id, "Send the code with it. Example: /link HX4K9P")
            pat = self.pf.patient_by_code(parts[1])
            if not pat or not pat.active:
                return self.tg.send(chat_id, "I couldn't find an active patient with that code. Please check with the team.")
            if not pat.consent_ok:
                return self.tg.send(chat_id, "This record isn't open to caregivers yet. Please talk to the team.")
            c.clear()
            c.update(stage="link_name", patient_id=pat.record_id, record_number=pat.record_number,
                     patient_name=pat.first_name)
            return self.tg.send(chat_id, f"I found {pat.first_name}'s record. What's your name?")

        if c.get("stage") == "link_name" and text:
            c.update(stage="link_terms", name=text[:80])
            return self.tg.send(chat_id, terms(c["patient_name"]), [[("I agree", "terms:yes"), ("I don't agree", "terms:no")]])

        v = self.link(chat_id)
        if not v or v.get("stage", "").startswith("link"):
            return self.tg.send(chat_id, "To start, send /link and the code the team gave you.")

        if text.startswith("/urgent"):
            return self._show_crisis_plan(chat_id, v)
        if text.startswith("/status"):
            self.notifier.share_status(v["record_number"], [d for d in self.caregivers(v["patient_id"])
                                                            if d["telegram_id"] == str(chat_id)], asked_by=v["name"])
            return
        if text.startswith("/cancel"):
            had = v.pop("draft", None) or v.pop("pending", None)
            if v.get("stage") == "follow_up":
                return self.tg.send(chat_id, "The messages are already being added to the request. "
                                             "If something went wrong, write it here and the team will see it.")
            v["stage"] = "idle"
            return self.tg.send(chat_id, "Request discarded." if had else "There's no request in progress.")

        att = _attachment(msg)
        if not text and not att:
            return
        stage = v.get("stage", "idle")
        now = time.time()

        # Request still being put together: everything goes into the same draft.
        if stage in ("awaiting_urgency", "awaiting_ai", "awaiting_answers"):
            d = v["draft"]
            _add(d, text, att)
            if stage == "awaiting_answers" and text:
                self.ev(v["record_number"], "family_message", "family", v["name"], text, d["rid"])
            if stage != "awaiting_urgency":
                d["last"] = now  # restarts the 60 s window
            return
        if stage in ("choosing_subject", "follow_up"):
            p = v["pending"]
            _add(p, text, att)
            if stage == "follow_up":
                p["last"] = now
            return

        # New message: if the patient already has an open request, the family says if it's the same subject.
        batch = {"messages": [text] if text else [], "attachments": [att] if att else [], "last": now}
        open_reqs = self.pf.open_cards(v["patient_id"])
        if not open_reqs:
            return self._new_draft(chat_id, v, batch)
        open_reqs = open_reqs[:3]
        suggestion = self.ai.suggest_request(batch["messages"] or ["(photo or document with no text)"], open_reqs)
        if suggestion and suggestion != "new":
            open_reqs.sort(key=lambda a: a["id"] != suggestion)
        v["pending"] = batch
        v["stage"] = "choosing_subject"
        v["open"] = {a["id"]: a for a in open_reqs}
        if suggestion == "new":
            intro = "This looks like a new subject, but please confirm:"
        elif suggestion:
            a = open_reqs[0]
            intro = f"This looks like it's about request #{a['rid']} ({a['subject']}). Please confirm:"
        else:
            intro = "Is this about a request that's already open?"
        buttons = [[(f"#{a['rid']} · {a['subject']}"[:60], f"same:{a['id']}")] for a in open_reqs]
        buttons.append([("It's a new subject", "new")])
        self.tg.send(chat_id, intro, buttons)

    def _new_draft(self, chat_id, v: dict, batch: dict) -> None:
        self.st["seq"] += 1
        v["draft"] = {"rid": f"R-{self.st['seq']:04d}", "messages": batch["messages"],
                      "attachments": batch["attachments"], "opened_at": now_utc().isoformat(), "last": batch["last"]}
        v["stage"] = "awaiting_urgency"
        self.tg.send(chat_id, "Got it. How urgent is it?", URG_BUTTONS)

    def _button(self, cb: dict) -> None:
        chat_id = cb["message"]["chat"]["id"]
        self.tg.answer_button(cb["id"])
        self.tg.remove_buttons(chat_id, cb["message"]["message_id"])
        data = cb.get("data", "")
        c = self.chat(chat_id)

        if data.startswith("terms:") and c.get("stage") == "link_terms":
            if data == "terms:no":
                c.clear()
                c["stage"] = "start"
                return self.tg.send(chat_id, "That's fine. If you change your mind, send /link and the code again.")
            pat = self.pf.patient(c["patient_id"])
            cg = self.pf.link_caregiver(pat, c["name"], str(chat_id))
            c.update(stage="idle", caregiver_id=cg.record_id)
            self.ev(pat.record_number, "caregiver_linked", "family", cg.name, caregiver=cg.name)
            return self.tg.send(chat_id, f"All set, {cg.name.split()[0]}! You're now linked to "
                                         f"{pat.first_name}'s care.\n\n{HELP}")

        v = self.link(chat_id)
        if v and v.get("stage") == "choosing_subject" and (data == "new" or data.startswith("same:")):
            batch = v.pop("pending")
            open_reqs = v.pop("open", {})
            if data == "new" or data.split(":", 1)[1] not in open_reqs:
                return self._new_draft(chat_id, v, batch)
            target = open_reqs[data.split(":", 1)[1]]
            batch["last"] = time.time()
            v.update(stage="follow_up", pending=batch, target=target)
            return self.tg.send(chat_id, f"OK, I'll add it to request #{target['rid']}. Send more details now "
                                         f"if you like. In 1 minute I'll pass everything to the team.")

        if not (data.startswith("urg:") and v and v.get("stage") == "awaiting_urgency"):
            return
        k = data.split(":")[1]
        d = v["draft"]
        d["urgency"] = k
        rec, rid = v["record_number"], d["rid"]
        self.ev(rec, "request_opened", "family", v["name"], " / ".join(d["messages"]), rid, source="family")
        self.ev(rec, "urgency_reported", "family", v["name"], "", rid, urgency=URG[k][1])
        for a in d["attachments"]:
            self.ev(rec, "attachment_received", "family", v["name"], "", rid, file=a["name"])
        self.tg.send(chat_id, f"Urgency: {URG[k][0]}")

        if k == "r":
            self._show_crisis_plan(chat_id, v)
            self.ev(rec, "urgent_alert", "system", BOT, "Crisis plan shown; card labeled 🔴.", rid)
            return self._finish(chat_id, v, second=True)

        # 🟡/🟢: wait until the family stops writing (60 s) before the AI organizes it.
        v["stage"] = "awaiting_ai"
        d["last"] = max(d.get("last") or 0, time.time() - 50)  # gives at least ~10 s to add more
        self.tg.send(chat_id, "If you want to add anything, send it now. I'll organize the request in a moment.")

    # ------------------------------------------------------------ 60 s window

    def process_due(self, now: float | None = None) -> None:
        """Acts on chats where the family stopped writing WINDOW seconds ago."""
        now = now or time.time()
        for chat_id, v in list(self.st["chats"].items()):
            stage = v.get("stage")
            obj = v.get("pending") if stage == "follow_up" else v.get("draft")
            if stage not in ("awaiting_ai", "awaiting_answers", "follow_up") or not obj:
                continue
            if now - (obj.get("last") or now) < WINDOW:
                continue
            try:
                if stage == "awaiting_ai":
                    self._organize(chat_id, v)
                elif stage == "awaiting_answers":
                    self._finish(chat_id, v, second=True)
                else:
                    self._follow_up(chat_id, v)
            except Exception:
                log.exception("error processing chat %s (%s)", chat_id, stage)
                obj["last"] = now  # try again in the next window
            self.save()

    def _organize(self, chat_id, v: dict) -> None:
        d = v["draft"]
        k, rid, rec = d["urgency"], d["rid"], v["record_number"]
        pat = self.pf.patient(v["patient_id"])
        tri = self.ai.organize(d["messages"] or ["(attachments only)"], pat.context(), URG[k][0], len(d["attachments"]))
        if not tri.questions:
            return self._finish(chat_id, v, second=False, tri=tri)
        v["stage"] = "awaiting_answers"
        # with no answer, the request goes on by itself after ANSWER_WAIT
        d["last"] = time.time() + ANSWER_WAIT - WINDOW
        self.ev(rec, "ai_question", "ai", "Claude", " ".join(tri.questions), rid)
        self.tg.send(chat_id, "To help the team understand:\n" + "\n".join(f"• {q}" for q in tri.questions)
                     + f"\n\nIf you can't answer now, that's fine: in {ANSWER_WAIT // 60} minutes "
                       f"I'll send the request as it is.")

    def _follow_up(self, chat_id, v: dict) -> None:
        """Adds the messages to an open request: comment on the card, attachments and, if needed, a phase move."""
        batch, target, rec = v["pending"], v["target"], v["record_number"]
        rid = target["rid"]
        if batch["messages"]:
            self.pf.comment(target["id"], f"Message from the family ({v['name']}):\n" + "\n".join(batch["messages"]))
            for m in batch["messages"]:
                self.ev(rec, "family_message", "family", v["name"], m, rid)
        new = []
        for a in batch["attachments"]:
            try:
                data, _ = self.tg.download(a["file_id"])
                new.append(self.pf.upload_attachment(a["name"], data, a["type"]))
                self.ev(rec, "attachment_received", "family", v["name"], "", rid, file=a["name"])
            except Exception as e:
                log.warning("attachment %s not sent: %s", a["name"], e)
        if new:
            self.pf.update_field(target["id"], "Attachments", target.get("attachments", []) + new)
        if target["phase"] in BACK_TO_TEAM:
            self.pf.move_card(target["id"], "Waiting for team")
            self.ev(rec, "phase_changed", "system", BOT, "The family added to the request.", rid,
                    **{"from": target["phase"], "to": "Waiting for team", "card_id": target["id"]})
        for key in ("pending", "target"):
            v.pop(key, None)
        v["stage"] = "idle"
        self.tg.send(chat_id, f"Done. I added it to request #{rid} and let the team know.")
        others = [d for d in self.caregivers(v["patient_id"]) if d["telegram_id"] and d["telegram_id"] != str(chat_id)]
        if others:
            self.notifier._send_to_all(rec, others, f"{v['name']} added information to request #{rid}.",
                                       rid, "follow_up_notice")

    # ------------------------------------------------------------ actions

    def _show_crisis_plan(self, chat_id, v: dict) -> None:
        pat = self.pf.patient(v["patient_id"])
        plan = pat.crisis_plan or "In an emergency, call your local emergency number. Then let the team know here."
        self.tg.send(chat_id, f"The team's plan for {pat.first_name}:\n\n{plan}")

    def _finish(self, chat_id, v: dict, second: bool, tri=None) -> None:
        d = v["draft"]
        k, rid, rec = d["urgency"], d["rid"], v["record_number"]
        pat = self.pf.patient(v["patient_id"])
        if tri is None:
            tri = self.ai.organize(d["messages"] or ["(attachments only)"], pat.context(), URG[k][0],
                                   len(d["attachments"]), already_asked=True)
        if tri.ok:
            self.ev(rec, "ai_summary", "ai", "Claude", tri.summary, rid, subject=tri.subject)
            self.ev(rec, "owner_suggested", "ai", "Claude", "", rid, owner=tri.suggested_owner)

        paths = []
        for a in d["attachments"]:
            try:
                data, _ = self.tg.download(a["file_id"])
                paths.append(self.pf.upload_attachment(a["name"], data, a["type"]))
            except Exception as e:  # the request goes on even without the attachment
                log.warning("attachment %s not sent: %s", a["name"], e)
                d["messages"].append(f"(attachment {a['name']} could not be sent to Pipefy)")

        summary = tri.summary + (f"\n\n⚠️ For the team's attention: {tri.team_attention}" if tri.team_attention else "")
        if not tri.ok:
            summary += f"\n\n(AI unavailable: {tri.error})"
        values = {
            "Request code": f"{rid} · {tri.subject}",  # Pipefy uses this field as the card title
            "Patient": [v["patient_id"]],
            "Requesting caregiver": [v["caregiver_id"]] if v.get("caregiver_id") else None,
            "Source": "Family",
            "Suggested type": tri.type,
            "Original message": "\n".join(f"{v['name']}: {m}" for m in d["messages"]),
            "AI summary": summary,
            "Chart context": pat.context(),
            "Attachments": paths or None,
            "Urgency set by family": URG[k][0],
            "Suggested owner (AI)": tri.suggested_owner,
        }
        card_id = self.pf.create_card(f"#{rid} · {tri.subject}", values, [LABEL[k]])
        self.pf.move_card(card_id, "Waiting for team")
        self.ev(rec, "phase_changed", "system", BOT, "", rid,
                **{"from": "New request", "to": "Waiting for team", "card_id": card_id})
        self.st.setdefault("cards", {})[card_id] = {"rid": rid, "patient_id": v["patient_id"], "record_number": rec}

        v.pop("draft", None)
        v["stage"] = "idle"
        self.tg.send(chat_id, f"Done. Request #{rid} was sent to the team. "
                              f"The answer will arrive here for every caregiver.")
        others = [x for x in self.caregivers(v["patient_id"]) if x["telegram_id"] and x["telegram_id"] != str(chat_id)]
        if others:
            self.notifier._send_to_all(rec, others, f"{v['name']} opened request #{rid}: {tri.subject} ({URG[k][0]}).",
                                       rid, "new_request_notice")

    # ------------------------------------------------------------ team answers

    def deliver_answers(self) -> int:
        sent = 0
        for phase, field, kind in (("Answered", "Answer to family", "answer"),
                                   ("Waiting for family", "Team request to family", "request")):
            for card in self.pf.cards_in_phase(phase):
                text = (card["fields"].get(field) or "").strip()
                if not text:
                    continue
                key = f"{card['id']}:{phase}:{hashlib.sha1(text.encode()).hexdigest()[:12]}"
                if key in self.st["delivered"]:
                    continue
                pats = card["fields"].get("Patient") or []
                pat_id = str((pats if isinstance(pats, list) else [pats])[0]) if pats else None
                if not pat_id:
                    continue
                pat = self.pf.patient(pat_id)
                rid = (card["fields"].get("Request code") or card["id"]).split(" · ")[0]
                who = card["fields"].get("Assigned owner") or "team"
                cgs = self.caregivers(pat_id)
                ev_type = "team_answer" if kind == "answer" else "team_request"
                self.ev(pat.record_number, ev_type, "team", f"Team ({who})", text, rid)
                if kind == "answer":
                    self.notifier.deliver_answer(pat.record_number, cgs, rid, text, who)
                    try:
                        self.pf.update_field(card["id"], "Delivered to caregivers at",
                                             datetime.now(timezone.utc).isoformat())
                    except Exception as e:
                        log.warning("could not mark delivery on card %s: %s", card["id"], e)
                else:
                    self.notifier._send_to_all(pat.record_number, cgs,
                                               f"The team asks, about request #{rid}:\n\n{text}\n\nJust reply here.",
                                               rid, "team_request")
                self.st["delivered"].append(key)
                sent += 1
        if sent:
            self.save()
        return sent

    # ------------------------------------------------------------ loop

    def run(self) -> None:
        me = self.tg.me()
        log.info("Bot @%s is running. Ctrl+C to stop.", me["username"])
        last = 0.0
        while True:
            try:
                for upd in self.tg.updates(self.st["offset"], wait=5):
                    self.st["offset"] = upd["update_id"] + 1
                    try:
                        self.handle(upd)
                    except Exception:
                        log.exception("error handling update %s", upd.get("update_id"))
                        _report_error(self.tg, upd)
                    self.save()
                self.process_due()
                if time.time() - last > 30:
                    last = time.time()
                    try:
                        n = self.deliver_answers()
                        if n:
                            log.info("%s team message(s) delivered", n)
                    except Exception:
                        log.exception("error delivering answers")
            except KeyboardInterrupt:
                raise
            except Exception:
                log.exception("error in the loop; retrying in 5 s")
                time.sleep(5)


class _TgChannel:
    def __init__(self, tg: Telegram):
        self.tg = tg

    def send(self, to: str, text: str) -> None:
        self.tg.send(to, text)


def _add(target: dict, text: str, att: dict | None) -> None:
    if text:
        target["messages"].append(text)
    if att:
        target["attachments"].append(att)


def _attachment(msg: dict) -> dict | None:
    if msg.get("photo"):
        photo = msg["photo"][-1]
        return {"file_id": photo["file_id"], "name": f"photo-{msg['message_id']}.jpg", "type": "image/jpeg"}
    doc = msg.get("document")
    if doc:
        name = doc.get("file_name") or f"file-{msg['message_id']}"
        return {"file_id": doc["file_id"], "name": name,
                "type": doc.get("mime_type") or mimetypes.guess_type(name)[0] or "application/octet-stream"}
    return None


def _report_error(tg: Telegram, upd: dict) -> None:
    chat = (upd.get("message") or upd.get("callback_query", {}).get("message") or {}).get("chat", {}).get("id")
    if chat:
        try:
            tg.send(chat, "I had a problem processing that. Please try again in a moment. "
                          "If it's urgent, use /urgent to see the team's plan.")
        except Exception:
            pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    bot = Bot(Telegram(), Pipefy(), Triager(), EventLog(ROOT / "data" / "events.db"))
    try:
        bot.run()
    except KeyboardInterrupt:
        bot.save()
        log.info("Bot stopped.")


if __name__ == "__main__":
    main()
