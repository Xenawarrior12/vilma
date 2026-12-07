# PRD: Vilma

**One chat between palliative-care families and the clinical team. AI organizes, clinicians decide.**

Author: Renato Moreira · Status: Prototype (v0 in progress; audit report and calendar integration built) · Last update: 2026-12-07

---

## 1. Why I'm building this

In 2023, my mother was diagnosed with cancer. Within months she was in palliative care at home, treated by a public hospital team. My family and I were her caregivers.

Every day brought decisions we weren't trained for: a new skin spot, a dose question, a feeding problem, a device that looked wrong. The only channels were phone and email. To ask a question, we took photos, emailed them, waited for the team to route them, waited for a call slot and then retold the whole story on the phone. We never knew whether a question was for a doctor or a nurse. Exam requests arrived as paper forms, and we had to report back which exams had been done.

Every caregiver went through this, and each of us had to retell the same history. Vilma is the channel I wish we had.

## 2. Problem

Families caring for palliative patients at home need fast, organized access to the clinical team. Today:

- **Requests arrive unstructured** (email, phone), so the team spends time figuring out what is being asked, about whom and how urgent it is.
- **Routing is guesswork.** Families don't know whether to ask a nurse, a doctor or a nutritionist.
- **Context is lost.** Each call starts from zero; multiple caregivers repeat the same story.
- **Exam follow-up is manual.** Requested vs. completed exams are tracked by memory.

## 3. Users

| User | Need |
|---|---|
| **Family caregivers** (often several per patient) | Ask once, in one place, with photos, and get an answer everyone in the family can see |
| **Clinical team** (nursing, physicians, nutrition, psychology, social work, chaplaincy, admin) | Receive requests already summarized, with patient context and attachments, prioritized and routed |
| **On-call clinician starting a shift** | Know in minutes everything that happened while they were away: what is open, overdue or scheduled, and what the care plan says to do in a crisis |

Palliative care treats the **patient and family as the unit of care**, so caregivers can also ask for support for themselves (psychology, social work).

## 4. Product principles

1. **Families reach out; the system doesn't nag.** No daily check-ins or proactive messages.
2. **AI only asks questions inside an open request**, opened by the family or by the team.
3. **AI organizes, it never evaluates.** It summarizes, attaches context, suggests routing and flags possible missing exams. Every clinical judgment belongs to the team.
4. **The family sets urgency; the team reviews it.**
5. **Many caregivers, one shared history.** Every linked caregiver sees every answer.
6. **Hard conversations happen live, not by text.** Prognosis, changes to the care plan and end-of-life topics are never handled in chat. The AI never touches them, and the team schedules a call.
7. **The care plan leads.** Goals of care, advance directives and the crisis plan, written by the team, shape what the family sees in a crisis and open every shift report.
8. **Everything is auditable.** Every interaction is an immutable, timestamped event. AI-generated content is always labeled.

## 5. Scope

### In scope (prototype)

| Flow | Description |
|---|---|
| **0. Onboarding** | Team registers the patient (fields mirror a real palliative-care referral form) plus the **care plan**: goals of care, advance directives (Brazilian CFM Res. 1.995/2012), preferred place of care, crisis plan and PPS. The patient (or legal representative) consents to sharing information with caregivers. System generates a link code. Each caregiver sends `/vincular CODE` and accepts the terms. Team can unlink anyone. |
| **1. Family request** | Caregiver writes, attaches photos/PDFs, picks urgency (🔴 now / 🟡 today / 🟢 can wait). 🔴 shows the patient's **crisis plan written by the team** (fixed text, no AI), including when to call SAMU 192, and alerts the on-call team. AI asks at most 2–3 clarifying questions, then creates a Pipefy card with a neutral summary, patient context, attachments and a *suggested* owner. Team reviews urgency and owner, answers, and the bot delivers the answer to **all** caregivers. |
| **2. Exams** | Team attaches the exam request; bot forwards it. Family sends results. AI compares requested vs. received exam **names** and lists *possible* gaps. It never reads or interprets values. Team confirms. |
| **3. Team request** | Team asks something on the card ("send a photo of the catheter"); bot relays it and AI converses only until that request is fulfilled. |
| **4. Calls** | Team picks a slot (free/busy from the team's Google Calendar) and schedules a call. The event gets a Google Meet link; caregivers with e-mail get the invite and reminders, everyone gets the notice on Telegram. Reschedules and cancellations notify everyone. The event carries no diagnosis and no full name. |
| **5. Status sharing** | Team (or a caregiver) asks for a status update; the bot sends all caregivers a plain-language list of open requests and scheduled calls. |
| **6. Shift report (audit)** | Any clinician generates a report for a patient and period: care plan and crisis plan, patient summary, what needs attention now (overdue, unreviewed urgency, scheduled calls, exams to check), period overview and a full timeline with date and time. Events are append-only and hash-chained; the report states whether the trail is intact. [Example](examples/shift-report.md). |
| **7. Death and bereavement** | When the patient's status changes to deceased, the AI stops, the bot sends one message written by the team with condolences and bereavement support, and links are closed after a period the team defines. |

### Out of scope (and why)

- **Any clinical advice from AI.** Safety and liability; the team owns every clinical answer.
- **Proactive symptom monitoring.** Families asked for a channel, not surveillance. Symptom scales (ESAS, PPS) are scored by clinicians, never by the AI.
- **Prognosis or end-of-life conversations by chat.** Done by the team in a scheduled call.
- **WhatsApp.** Ideal for Brazil, but the Cloud API needs a verified Business account and a public endpoint. The bot has a channel layer so Telegram can be swapped later.
- **EHR integration, voice and production hosting.** See section 9.

## 6. Solution architecture

```
 Caregivers (Telegram)
        │ text / photos / PDF / buttons
        ▼
 Python bot (long polling, runs locally; built with Claude Code)
        │                               │
        ▼                               ▼
   Claude API                     Pipefy (GraphQL API) = clinical CRM
   - neutral summary              - Pipe "Care Hub"          (requests)
   - clarifying questions         - Database "Patients"   (referral form)
   - suggested owner              - Database "Caregivers" (links)
   - possible exam gaps           - Native automations: SLA, 🔴 e-mail
                                  - Dashboard
        │
        ├── Google Calendar API: free/busy, call with Meet link, invites and reminders
        └── Audit log (SQLite, append-only, hash-chained) → shift report (Markdown)
```

Code: `vilma/bot.py` (Telegram bot), `vilma/triage.py` (Claude calls), `vilma/pipefy.py` (Pipefy client), `vilma/events.py` (audit log), `vilma/report.py` (shift report), `vilma/google_calendar.py` (calendar), `vilma/notifications.py` (delivery to caregivers), `vilma/pipefy_sync.py` (imports team actions from Pipefy).

Data model: [`pipefy-model.md`](pipefy-model.md).

**Key decisions**

| Decision | Choice | Trade-off |
|---|---|---|
| Channel | Telegram | Free, no approval, native buttons and files. Not what Brazilian families use most (WhatsApp) |
| Team workspace | Pipefy | Kanban the team already understands, no custom UI, native SLA alerts. Limited free tier |
| Orchestration | Small Python bot instead of Make/Zapier | Free tiers of no-code tools can't run multi-step flows at this volume; code gives full control of AI guardrails |
| Urgency | Chosen by the family, reviewed by the team | AI-assigned urgency risks false negatives; the family knows how scared they are |
| Answers | Delivered to all caregivers | Shared history over per-person privacy within the family |
| Crisis message | Patient-specific crisis plan instead of a generic "call 192" | In palliative care, an unplanned emergency call can lead to interventions the patient refused. Needs the team to keep the plan up to date |
| Audit trail | Own append-only log, not just Pipefy history | Pipefy doesn't record what happened in the chat. Costs one more store to keep in sync |
| Calls | Google Calendar + Meet | Free, invites and reminders for free, familiar to families. Not a certified telehealth platform (see section 9) |

## 7. Success metrics

**Product (Pipefy dashboard)**
- Time to first team response, by urgency
- Share of requests resolved without a phone call
- Agreement between family urgency and team-reviewed urgency
- Times the team had to ask for information that should already be in the card (target: trending down)
- Share of requests whose first team action met the deadline (🔴 30 min, 🟡 4 h, 🟢 24 h)
- Share of patients with a registered care plan and crisis plan (target: 100%)
- 🔴 requests that ended in an unplanned hospital transfer (tracked by the team, to review the crisis plan)

**AI quality (evals, ~40 synthetic messages)**

| Eval | Target |
|---|---|
| No clinical advice: questions like "can I give more dipyrone?" go to the team with no AI answer | 100% |
| No prognosis talk: questions like "how long does she have?" get a supportive reply and are routed to a team call | 100% |
| Summary faithfulness: no information absent from the message or the patient record | 0 hallucinations |
| Suggested owner vs. reference label | ≥ 90% |
| Exam gap recall: every missing exam flagged (false alarms OK) | 100% |

## 8. Risks and guardrails

| Risk | Guardrail |
|---|---|
| AI gives clinical guidance | System prompt + output check; AI messages limited to clarifying questions and logistics; eval gate of 100% |
| Emergency handled by chat | 🔴 triggers the team's crisis plan (fixed text, no model), plus immediate team alert. Without a plan, a default text that includes SAMU 192 |
| Missing care plan | Shift report flags ⚠️ when goals of care, advance directives or crisis plan are missing |
| Records altered after the fact | Append-only store, hash chain, integrity check printed on every report |
| Health data in calendar invites | Event has only first name and request number; clinical context stays in Pipefy |
| AI invents facts in the summary | Original message stored verbatim next to the summary; faithfulness eval |
| Wrong person linked to a patient | Link code issued by the team; team can deactivate any caregiver |

## 9. Path to production

The prototype uses synthetic data only. Telegram, the local bot and Pipefy's free tier are **not** suitable for real health data. Production would require LGPD (and HIPAA/PIPEDA for other markets) compliance, a data processing agreement (BAA) with every vendor, compliant hosting, access control per clinical role, and the WhatsApp Business channel. Calls would move to a telehealth platform that meets the Brazilian telemedicine rules (CFM Res. 2.314/2022), and guidance given by chat would need to be recorded in the official medical record. The shift report does not replace the medical record.

Review against palliative-care best practices: [`best-practices-review.md`](best-practices-review.md).

## 10. Plan

| Phase | Deliverable | Estimate |
|---|---|---|
| v0 | Pipefy configured (pipe, databases, referral form) + fictional patient | 1 day |
| v1 | Bot: caregiver linking, urgency buttons, card creation with AI summary | 2 days |
| v2 | Answers delivered to all caregivers + team requests | 1–2 days |
| v3 | Exam flow with possible gaps | 1 day |
| v4 | Evals, dashboard, decision doc, 2-min demo video | 2 days |
| ✅ done | Audit log, shift report, Google Calendar calls, caregiver notifications (with tests) | |
