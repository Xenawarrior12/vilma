import time
from pathlib import Path

import pytest

from vilma.bot import Bot
from vilma.events import EventLog
from vilma.pipefy import Caregiver, Patient
from vilma.triage import Triage

PAT = Patient("P1", {"Name": "Helena Sample", "Record number": "TEST-0001", "Status": "Active",
                     "Consent to share with caregivers": "Patient",
                     "Link code": "HX4K9P", "Medications": "Morphine · 10 mg · every 4 h",
                     "Crisis plan": "Call the on-call line 0000-0000."})


class FakeTg:
    def __init__(self):
        self.sent = []

    def send(self, chat_id, text, buttons=None):
        self.sent.append((str(chat_id), text, buttons))
        return {}

    def answer_button(self, *a): pass
    def remove_buttons(self, *a): pass
    def download(self, file_id): return b"img", "photos/x.jpg"

    def texts(self, chat):
        return [t for c, t, _ in self.sent if c == str(chat)]


class FakePf:
    def __init__(self):
        self.cgs = [Caregiver("C1", "Son", None, None, True, ["P1"])]
        self.cards, self.moved, self.fields, self.phases = {}, [], [], {}
        self.open, self.comments = [], []

    def patient_by_code(self, code): return PAT if code.upper() == "HX4K9P" else None
    def patient(self, rid): return PAT
    def caregivers(self, pid=None): return [c for c in self.cgs if pid is None or pid in c.patient_ids]

    def caregiver_by_chat(self, chat):
        return next((c for c in self.cgs if c.telegram_id == str(chat)), None)

    def link_caregiver(self, pat, name, chat):
        for c in self.cgs:
            if c.name.lower() == name.lower() and not c.telegram_id:
                c.telegram_id = str(chat)
                return c
        c = Caregiver(f"C{len(self.cgs)+1}", name, str(chat), None, True, ["P1"])
        self.cgs.append(c)
        return c

    def create_card(self, title, values, labels=()):
        cid = f"K{len(self.cards)+1}"
        self.cards[cid] = {"title": title, "values": values, "labels": list(labels)}
        return cid

    def move_card(self, cid, phase): self.moved.append((cid, phase))
    def update_field(self, cid, label, val): self.fields.append((cid, label))
    def upload_attachment(self, name, data, kind): return f"orgs/1/uploads/{name}"
    def cards_in_phase(self, phase): return self.phases.get(phase, [])
    def open_cards(self, pid): return list(self.open)
    def comment(self, cid, text): self.comments.append((cid, text))


class FakeAi:
    def __init__(self, questions=("Since what time?",)):
        self.questions = list(questions)
        self.calls = []
        self.suggestion = None

    def suggest_request(self, msgs, open_reqs):
        return self.suggestion

    def organize(self, msgs, ctx, urg, attachments=0, already_asked=False):
        self.calls.append((list(msgs), already_asked))
        return Triage([] if already_asked else self.questions, "Family reports vomiting.",
                      "Vomiting after dinner", "Symptom", "Nursing", "")


def msg(chat, text, mid=1, **extra):
    return {"update_id": mid, "message": {"message_id": mid, "chat": {"id": chat}, "text": text, **extra}}


def button(chat, data, mid=99):
    return {"update_id": mid, "callback_query": {"id": "cb", "data": data,
                                                 "message": {"message_id": mid, "chat": {"id": chat}}}}


@pytest.fixture
def bot(tmp_path: Path):
    return Bot(FakeTg(), FakePf(), FakeAi(), EventLog(":memory:"), tmp_path / "state.json")


def later(b, seconds=61):
    b.process_due(now=time.time() + seconds)


def link(b, chat, name):
    b.handle(msg(chat, "/link hx4k9p"))
    b.handle(msg(chat, name))
    b.handle(button(chat, "terms:yes"))


def test_linking_reuses_record_and_logs(bot):
    link(bot, 111, "Son")
    assert bot.pf.cgs[0].telegram_id == "111"
    assert "linked" in bot.tg.texts(111)[-1]
    assert bot.log.patient_events("TEST-0001")[-1].type == "caregiver_linked"


def test_invalid_code(bot):
    bot.handle(msg(5, "/link XXXX"))
    assert "couldn't find" in bot.tg.texts(5)[-1]


def test_amber_request_with_question_becomes_card(bot):
    link(bot, 111, "Son")
    link(bot, 222, "Daughter")
    bot.handle(msg(111, "Mom threw up twice", 10))
    bot.handle(button(111, "urg:y"))
    bot.handle(msg(111, "and won't drink water", 12))
    assert not bot.ai.calls  # still inside the 60 s window
    later(bot)
    assert bot.ai.calls[0][0] == ["Mom threw up twice", "and won't drink water"]
    assert "Since what time?" in bot.tg.texts(111)[-1]
    assert not bot.pf.cards
    bot.handle(msg(111, "Since 7 pm", 11))
    bot.handle(msg(111, "and she's drowsy", 13))
    assert not bot.pf.cards
    later(bot)
    card = bot.pf.cards["K1"]
    assert card["labels"] == ["🟡 Today"]
    assert card["values"]["Urgency set by family"] == "🟡 Today"
    assert "Since 7 pm" in card["values"]["Original message"]
    assert "and she's drowsy" in card["values"]["Original message"]
    assert len(bot.pf.cards) == 1
    assert bot.pf.moved == [("K1", "Waiting for team")]
    assert bot.ai.calls[-1][1] is True  # the second call doesn't ask again
    assert "#R-0001" in bot.tg.texts(111)[-1]
    assert any("opened request #R-0001" in t for t in bot.tg.texts(222))


def test_red_shows_team_plan_without_questions(bot):
    link(bot, 111, "Son")
    bot.handle(msg(111, "She is very short of breath", 10))
    bot.handle(button(111, "urg:r"))
    assert any("Call the on-call line 0000-0000." in t for t in bot.tg.texts(111))
    assert bot.pf.cards["K1"]["labels"] == ["🔴 Urgent"]
    assert all(asked for _, asked in bot.ai.calls)  # no questions on red
    assert "urgent_alert" in [e.type for e in bot.log.patient_events("TEST-0001")]


def test_photo_goes_as_attachment(bot):
    link(bot, 111, "Son")
    bot.handle({"update_id": 3, "message": {"message_id": 3, "chat": {"id": 111}, "caption": "bruise on the arm",
                                            "photo": [{"file_id": "a"}, {"file_id": "b"}]}})
    bot.handle(button(111, "urg:g"))
    later(bot)
    bot.handle(msg(111, "showed up today", 4))
    later(bot)
    assert bot.pf.cards["K1"]["values"]["Attachments"] == ["orgs/1/uploads/photo-3.jpg"]


def test_team_answer_reaches_everyone_once(bot):
    link(bot, 111, "Son")
    link(bot, 222, "Daughter")
    bot.pf.phases["Answered"] = [{"id": "K9", "title": "x", "fields": {
        "Answer to family": "You can give the ondansetron.", "Patient": ["P1"],
        "Request code": "R-0007 · Nausea", "Assigned owner": "Nursing"}}]
    assert bot.deliver_answers() == 1
    assert bot.deliver_answers() == 0
    for chat in (111, 222):
        assert any("You can give the ondansetron." in t for t in bot.tg.texts(chat))
    assert ("K9", "Delivered to caregivers at") in bot.pf.fields


def test_cancel_discards_draft(bot):
    link(bot, 111, "Son")
    bot.handle(msg(111, "question", 10))
    bot.handle(msg(111, "/cancel", 11))
    bot.handle(button(111, "urg:y"))
    assert not bot.pf.cards


def test_answer_cites_code_without_subject(bot):
    link(bot, 111, "Son")
    bot.pf.phases["Answered"] = [{"id": "K9", "title": "x", "fields": {
        "Answer to family": "Ok.", "Patient": ["P1"], "Request code": "R-0007 · Nausea"}}]
    bot.deliver_answers()
    assert any("#R-0007" in t and "Nausea" not in t for t in bot.tg.texts(111))


def test_unanswered_questions_go_on_after_10_min(bot):
    link(bot, 111, "Son")
    bot.handle(msg(111, "question about the catheter", 10))
    bot.handle(button(111, "urg:g"))
    later(bot)
    assert not bot.pf.cards
    later(bot, 120)
    assert not bot.pf.cards
    later(bot, 601)
    assert "K1" in bot.pf.cards


OPEN = {"id": "K7", "rid": "R-0003", "subject": "Vomiting after dinner", "phase": "Answered",
        "attachments": ["orgs/1/uploads/a.jpg"]}


def test_open_request_same_subject_becomes_comment(bot):
    link(bot, 111, "Son")
    link(bot, 222, "Daughter")
    bot.pf.open = [OPEN]
    bot.ai.suggestion = "K7"
    bot.handle(msg(111, "she threw up again", 10))
    _, text, buttons = bot.tg.sent[-1]
    assert "#R-0003" in text and buttons[0][0][1] == "same:K7" and buttons[-1][0][1] == "new"
    bot.handle(msg(111, "now with blood?", 11))  # arrives before choosing: joins the batch
    bot.handle(button(111, "same:K7"))
    bot.handle({"update_id": 12, "message": {"message_id": 12, "chat": {"id": 111}, "photo": [{"file_id": "f"}]}})
    assert not bot.pf.comments
    later(bot)
    (cid, text), = bot.pf.comments
    assert cid == "K7" and "she threw up again" in text and "now with blood?" in text
    assert ("K7", "Waiting for team") in bot.pf.moved  # was Answered: goes back to the team
    assert ("K7", "Attachments") in bot.pf.fields
    assert not bot.pf.cards  # no new card
    assert any("added information to request #R-0003" in t for t in bot.tg.texts(222))
    assert ("family_message", "R-0003") in [(e.type, e.request_id) for e in bot.log.patient_events("TEST-0001")]


def test_open_request_but_new_subject(bot):
    link(bot, 111, "Son")
    bot.pf.open = [dict(OPEN, phase="In progress")]
    bot.handle(msg(111, "we need a new prescription", 10))
    bot.handle(button(111, "new"))
    assert bot.tg.sent[-1][2] == [[("🔴 Now", "urg:r"), ("🟡 Today", "urg:y"), ("🟢 Can wait", "urg:g")]]
    bot.handle(button(111, "urg:g"))
    later(bot)
    later(bot, 601)  # the AI asked and nobody answered
    assert "K1" in bot.pf.cards and not bot.pf.comments


def test_follow_up_does_not_move_card_in_progress(bot):
    link(bot, 111, "Son")
    bot.pf.open = [dict(OPEN, phase="In progress")]
    bot.handle(msg(111, "thank you", 10))
    bot.handle(button(111, "same:K7"))
    later(bot)
    assert bot.pf.comments and not bot.pf.moved
