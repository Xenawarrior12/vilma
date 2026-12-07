# Review: Vilma and palliative care best practices

Date: 2026-12-07 · Scope: PRD, Pipefy model and bot flows.

This review compares the product design with palliative care references (WHO, the Brazilian Palliative Care Academy (ANCP), Brazil's Ministry of Health, the Federal Council of Medicine (CFM)) and with the literature on telehealth in home care. **It is not a clinical opinion.** Before any real use, the service's palliative team must validate the items marked "validate with the team".

## Summary

| # | Best practice | Before | What changed |
|---|---|---|---|
| 1 | Care plan and goals of care recorded and visible to the whole team | Chart with clinical data only | The chart now has **goals of care, advance directives, preferred place of care, crisis plan and PPS**. The shift report opens with them |
| 2 | A home crisis plan: what to do before calling emergency services | 🔴 told the family to call the ambulance | 🔴 shows the **crisis plan written by the team** for that patient. Emergency services appear as the plan says. Still no AI |
| 3 | Advance directives (CFM Resolution 1,995/2012) | Not covered | Dedicated chart field, filled in only by the team from the medical record, highlighted in the report |
| 4 | The family as the unit of care | Owners: nursing, physician, nutrition, administrative | Adds **psychology, social work and chaplaincy**. Caregivers can ask for support for themselves |
| 5 | Interdisciplinary team with shared information | History scattered across cards | **Audit and shift-handoff report** with every interaction, with date and time |
| 6 | Continuity between shifts (structured handoff) | Not covered | The report follows I-PASS logic: severity and plan → patient → actions → overview → history |
| 7 | Difficult news in conversation, not by text (e.g. the SPIKES protocol) | Implicit | Explicit rule: prognosis and changes of plan do not go by chat. The team schedules a call, and scheduling is part of the flow (Google Calendar) |
| 8 | Functional and symptom assessment by a professional | ESAS had been dropped with the daily check-in | **PPS recorded by the team** in the chart. The AI never scores scales. ESAS stays an option for the team in visits, outside the chat |
| 9 | Consent and patient autonomy | Linking by code only | Terms accepted by each caregiver, and **patient consent** (or the legal representative's) to share information with caregivers. Telemedicine follows CFM rules |
| 10 | Medical record keeping | Pipefy as a "clinical CRM" | The report states that it **does not replace the medical record**. Advice given in the chat must be recorded in the official record |
| 11 | Care after death and bereavement | Not covered | "Deceased" status closes the channel with a message written by the team and an offer of bereavement support. No automatic messages after that |
| 12 | Caregiver burden | Not covered | "Caregiver support" request type, routed to psychology or social work |
| 13 | After-hours access | Fixed response deadline | The PRD requires the service to define night coverage. Outside it, the bot gives the service's on-call channel and the expected wait, without promising an immediate answer |

## Details

### 1 and 2. Care plan and crisis plan

In home palliative care, the worst crisis for a family is the one nobody planned for. Without guidance, the family calls emergency services, and the patient may receive interventions they had refused (intubation, resuscitation, ICU admission). That is why best practice asks for an advance plan for the most likely crises, written by the team and available to the family.

**Decision:** the fixed 🔴 message is the patient's crisis plan, written by the team. If the field is empty, the bot uses the service's default text (which includes the emergency number), and the report shows ⚠️ "not recorded".

### 3. Advance directives

CFM Resolution 1,995/2012 allows physicians to record in the chart the directives the patient communicated, and states that they prevail over family members' wishes. For the clinician on call, knowing this is decisive.

**Decision:** the field is **team-only**, never filled in by family members or by the AI, and it appears at the top of the report.

### 5 and 6. Audit and shift-handoff report

The report (`python -m vilma.report`) shows, in this order:
1. Care plan, advance directives, crisis plan and PPS
2. Patient summary (diagnosis, devices, medications, caregivers)
3. **Needs attention**: open requests by urgency, highlighting overdue ones, urgencies not yet reviewed, scheduled calls and lab results to check
4. Period overview (volumes, time to first action, deadlines, changed urgencies)
5. History of each request
6. Full timeline, with date and time

**Audit:** events are immutable (the database blocks changes and deletions) and hash-chained. The report says whether the trail is intact. AI-generated content is always marked as such.

Example with fictional data: [`examples/shift-report.md`](examples/shift-report.md).

### 7. Communication and scheduling

Text works well for logistics and practical questions. Difficult news, changes of plan and end-of-life conversations call for a live conversation, ideally on video with the family together.

**Decision:** the team schedules the call through Vilma:
- the event is created in Google Calendar with a Meet link;
- caregivers with an email get an invitation and reminders, and everyone gets the notice in Telegram;
- reschedules and cancellations notify everyone and are logged;
- the event carries no diagnosis or full name, only the first name and the request number.

**New rule for the AI:** never talk about prognosis, disease progression or end of life. If the family asks, the type is "Talk with the team" and the team takes it from there.

### 9. Consent

- Each caregiver accepts the terms on their first `/link`.
- The chart records that the patient (or legal representative) authorized sharing information with linked caregivers.
- Video calls are teleconsultation or tele-guidance: **validate with the team** the requirements of the CFM telemedicine rules (Resolution 2,314/2022) and of Brazil's data protection law (LGPD) for sensitive data.

### 11. Death and bereavement

When the patient's status changes to "Deceased":
- the bot stops answering with AI;
- it sends one message, written by the team, with condolences and the contact for bereavement support;
- it deactivates the links after a period set by the team;
- the report stays available for audit.

## To validate with the team

1. Response deadlines per urgency (30 min / 4 h / 24 h) and the service's real night coverage.
2. Default crisis text when the field is empty.
3. Who can record advance directives and the care plan in Pipefy (physicians only?).
4. Telemedicine requirements and medical-record rules for advice given by chat.
5. How long Vilma's records are kept and who can generate the audit report.

## Sources (in Portuguese unless noted)

- [ANCP Palliative Care Manual, 2nd ed. (2012)](https://edisciplinas.usp.br/pluginfile.php/5906161/mod_folder/content/0/Manual-de-cuidados-paliativos-ANCP.pdf): communication, multidisciplinary team, care plan, family
- [Ministry of Health: care pathway and guidelines for palliative care](https://www.gov.br/saude/pt-br/composicao/saes/cuidados-paliativos/publicacoes/linha-de-cuidado-e-diretrizes-assistenciais-cuidados-paliativos.pdf)
- [Technical Note 48/2025 CGADOM/MS: palliative care in home care](https://www.gov.br/saude/pt-br/composicao/saes/melhor-em-casa/notas-tecnicas-e-informativas/nota-tecnica-no-48-2025-cgadom-dahud-saes-ms)
- [São Paulo City: palliative care guidelines](https://capital.sp.gov.br/documents/d/saude/diretrizes_cuidados_paliativos_25_v2-pdf) and [palliative care kit](https://prefeitura.sp.gov.br/documents/d/saude/kit_cuidados_paliativos_v1_24-pdf): care plan shared by the team
- [CFM: recording advance directives in the chart (Res. 1,995/2012)](https://portal.cfm.org.br/noticias/pacientes-poderao-registrar-em-prontuario-a-quais-procedimentos-querem-ser-submetidos-no-fim-da-vida/) and [the resolution's text](https://www.normasbrasil.com.br/norma/resolucao-1995-2012_244750.html)
- [Best Practices for Providing Patient-Centered Tele-Palliative Care to Cancer Patients (2023)](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC10046317/) (English)
- [Telehealth for Home-Based Palliative Care: Systematic Mixed Studies Review](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC10131904/) (English): involve users in the design
- [CAPC: Telehealth Best Practices for Palliative Care](https://capc.org/events/recorded-webinars/telehealth-best-practices-for-palliative-care) (English)
