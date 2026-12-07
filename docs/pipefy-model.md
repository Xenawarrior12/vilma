# Vilma: data model in Pipefy

> Built by `scripts/pipefy_setup.py --create` (structure) and `--seed` (fictional patient Helena and 2 caregivers). IDs are saved to `config/pipefy_ids.json`. Automations (deadlines and the 🔴 email) are set up by hand in the interface.

Pipefy setup for the prototype. All test data is fictional (see `data/sample-patient.json`).

## 1. Database "Patients"

Mirrors the structure of a palliative care referral form (field structure only).

| Field | Type | Required | Notes |
|---|---|---|---|
| Name | Short text | Yes | Record title |
| Date of birth | Date | Yes | |
| Sex | Select (F / M / Other) | No | |
| Record number | Short text | Yes | Unique |
| Referred by | Short text | No | e.g. "Clinical oncology" |
| Primary diagnosis | Short text | Yes | |
| Secondary diagnoses | Long text | No | One per line |
| Comorbidities | Checklist | No | Hypertension, type 2 diabetes, COPD, heart failure, chronic kidney disease, other |
| Past treatments | Checklist | No | Chemotherapy, radiotherapy, surgery, immunotherapy |
| Symptoms and care | Checklist | No | Pain, nausea, constipation, loss of appetite, breathlessness, skin lesions, other |
| Devices | Checklist | No | Gastrostomy, tracheostomy, urinary catheter, feeding tube, colostomy, oxygen |
| Medications | Long text | No | `Name · dose · schedule`, one per line (the bot reads this format) |
| Attending clinician | Short text | Yes | |
| Referral date | Date | Yes | |
| PPS (%) | Number | No | Palliative Performance Scale, assessed by the team |
| PPS date | Date | No | |
| Goals of care | Long text | Yes | Care plan agreed with the patient and family |
| Advance directives | Long text | No | Filled in only by the team, from the medical record |
| Preferred place of care | Select (Home / Hospital / Hospice / Not decided) | No | |
| Crisis plan | Long text | Yes | Written by the team. This is the text the bot shows on 🔴 |
| Plan updated on | Date | Yes | Shown in the report |
| Consent to share with caregivers | Select (Patient / Legal representative / Pending) | Yes | Without consent, the bot does not link caregivers |
| Closing message | Long text | No | Written by the team, sent once if the status changes to "Deceased" |
| Link code | Short text | Yes | 6 characters, e.g. `HX4K9P` |
| Status | Select (Active / Discharged / Deceased / Suspended) | Yes | The bot only serves "Active" patients |

## 2. Database "Caregivers"

One record per linked person. A patient can have several caregivers.

| Field | Type | Notes |
|---|---|---|
| Name | Short text | Given during `/link` |
| Patient | Connection → Patients | |
| Telegram chat_id | Short text | Filled in by the bot |
| Relationship | Select (Child, Spouse, Sibling, Hired caregiver, Other) | |
| Email | Email | Optional. Used for Google Calendar call invitations |
| Terms accepted at | Date and time | Filled in by the bot during `/link` |
| Active | Select (Yes / No) | The team unlinks someone by choosing "No" |
| Linked on | Date | |

## 3. Pipe "Care Hub"

Each card is one request (from the family or from the team).

### Phases

| # | Phase | Who moves it | What happens |
|---|---|---|---|
| 1 | New request | Bot | Card created with the AI summary |
| 2 | Waiting for team | Bot | Sorted by urgency; deadline alert |
| 3 | In progress | Team | A clinician took the case |
| 4 | Waiting for family | Team | The team asked for something; the bot relays it to every caregiver |
| 5 | Lab results under review | Bot | The family sent results |
| 6 | Call scheduled | Team / bot | Google Calendar event with a Meet link; the bot tells every caregiver |
| 7 | Answered | Team | The bot sends the answer to every caregiver |
| 8 | Resolved | Team / automation | Final phase |

### Card fields

| Field | Type | Filled in by |
|---|---|---|
| Request code | Short text | Bot (`R-0001 · subject`, used as the card title) |
| Patient | Connection → Patients | Bot |
| Requesting caregiver | Connection → Caregivers | Bot |
| Source | Select (Family / Team) | Bot |
| Suggested type | Select (Symptom, Medication, Nutrition, Device, Lab tests, Caregiver support, Talk with the team, Administrative, Other) | AI |
| Original message | Long text | Bot (verbatim, unedited) |
| AI summary | Long text | AI (no clinical interpretation) |
| Chart context | Long text | Bot (the patient's medications and devices) |
| Attachments | Attachment | Bot (photos, PDFs) |
| Urgency set by family | Select (🔴 Urgent now / 🟡 Today / 🟢 Can wait) | Family, with buttons |
| Urgency reviewed by team | Select (same options) | Team |
| Suggested owner (AI) | Select (Nursing / Physician / Nutrition / Psychology / Social work / Chaplaincy / Administrative) | AI |
| Assigned owner | Select (same options) | Team |
| Prefer a live conversation | Select (Yes / No) | Team. "Yes" for prognosis, changes of plan and difficult news |
| Lab tests requested | Long text | Team (lab flow) |
| Possible missing results (AI) | Long text | AI (compares test names only, never reads values) |
| Answer to family | Long text | Team |
| Team request to family | Long text | Team |
| Call time | Date and time | Team (the bot creates the Google Calendar event) |
| Calendar event | Short text | Bot (event ID, to reschedule or cancel) |
| Call link | Short text | Bot (Google Meet) |
| Delivered to caregivers at | Date and time | Bot |

### Labels

`🔴 Urgent`, `🟡 Today`, `🟢 Can wait`, `Team request`, `Lab tests`.

### Native Pipefy automations

1. Card created with 🔴 urgency → email to the on-call team + `🔴 Urgent` label.
2. Deadline in "Waiting for team": 🔴 30 min, 🟡 4 h, 🟢 24 h (late alert).
3. Card in "Answered" for 48 h with no new message → move to "Resolved".

## 4. Bot integration (GraphQL API)

| Action | Operation |
|---|---|
| Find the patient by link code | `table_records` on Patients |
| Register a caregiver | `createTableRecord` on Caregivers |
| Create a request | `createCard` on the Care Hub pipe |
| Attach a file | `createPresignedUrl` + upload + `updateCardField` |
| Follow-up on an open request | `createComment` on the card + `moveCardToPhase` back to "Waiting for team" |
| Read the team's answers | polling every ~30 s of the cards in "Answered" and "Waiting for family" |
| Mark delivery | `updateCardField` on "Delivered to caregivers at" |

## 5. Audit log

Pipefy keeps the state of the cards, but not what happened in the chat. Every interaction becomes an event in `data/events.db`, an append-only SQLite file with chained hashes (`vilma/events.py`). Phase changes and comments made in the Pipefy interface come in through `vilma/pipefy_sync.py`, without duplicates.

Shift-handoff report:

```
python -m vilma.report --chart data/sample-patient.json --hours 12 --by "Dr. X" --out report.md
```

## 6. Configuration

Pipe, phase, database and field IDs are kept in `config/pipefy_ids.json` (generated by the setup script, no secrets). Tokens live only in `.env`.
