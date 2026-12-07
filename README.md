<img src="docs/marca/vilma-logo-horizontal.svg" alt="Vilma" height="56">

# Vilma

**One chat between families caring for a palliative patient at home and the clinical team.**
The family asks in Telegram, an AI organizes the request, the team decides and answers in Pipefy, and every caregiver gets the same reply. Everything is recorded for the next shift.

Working prototype built as an AI product management case study. All patient and family data are fictional.

- **Overview page:** [docs/index.html](docs/index.html) (served by GitHub Pages)
- **Demo video (80 s):** [docs/exemplos/vilma-demo.mp4](docs/exemplos/vilma-demo.mp4) · interactive version: [docs/demo.html](docs/demo.html)
- **PRD:** [docs/PRD.md](docs/PRD.md)

## Why

In home palliative care, questions come up every day: a new bruise, a dose, food, a catheter that stopped draining. Families email photos, wait for a scheduled call, retell the whole story, and don't know whether to ask the doctor or the nurse. The project comes from the author's own experience in 2023, as one of the family caregivers of their mother.

## How it works

```mermaid
flowchart LR
  F["Family<br/>Telegram"] -->|text, photos, urgency| B["Bot<br/>60 s grouping"]
  B -->|organize| AI["Claude<br/>questions · summary · owner"]
  AI --> P["Pipefy card<br/>Aguardando equipe"]
  P --> T["Team reviews<br/>and answers"]
  T -->|Respondido| B
  B -->|same answer| ALL["All linked caregivers"]
  B -. "🔴 urgent now: crisis plan written by the team, no AI" .-> F
  B --> LOG[("Append-only,<br/>hash-chained log")]
  LOG --> R["Shift report"]
```

## Where the AI is used, and where it is not

| The AI does | The AI never does |
|---|---|
| Asks up to 3 follow-up questions the team will need | Give clinical advice, doses or instructions |
| Writes a neutral, third-person summary | Interpret photos, exams or symptoms |
| Suggests request type and owner | Talk about prognosis (that happens live, on a call) |
| Suggests which open request a follow-up belongs to; the family confirms | Set or change urgency (family sets, team reviews) |
| Flags red-flag wording for the team to review urgency | Touch the emergency path (fixed text written by the team) |

Implementation notes:

- `claude-opus-5-5` with **structured outputs** (JSON schema with enums for type and owner), so the bot never parses free text.
- **Graceful degradation**: if the API fails, refuses or returns a bad format, the request still reaches the team with the original message and the reason noted on the card.
- **Server-side refusal fallback** enabled.
- The prompts live in [vilma/triagem.py](vilma/triagem.py).

## Product decisions

- **The family reaches out, not the bot.** No daily check-ins or proactive AI messages.
- **The family sets urgency.** AI triage could miss an emergency; the team reviews every urgency.
- **One conversation per family.** Answers go to every linked caregiver, so nobody retells the story.
- **No duplicate requests.** Messages within 60 s become one request. A new message while a request is open asks "same subject or new?"; the AI only orders the options.
- **Care plan first.** Goals of care, advance directives and the crisis plan come from the team ([best-practice review](docs/revisao-boas-praticas.md)).
- **Auditable by design.** Every interaction is an append-only, hash-chained event, and AI content is always flagged.

## Metrics management

![Service dashboard: requests, time to first answer by urgency, resolution time, calls, volume per discipline, request types, hours of demand and AI quality](docs/exemplos/service-dashboard.png)

Every interaction is already an event in the audit log, and every request is a card in Pipefy, so the service can be managed by numbers instead of impressions. The dashboard above is a design with fictional data ([docs/dashboard.html](docs/dashboard.html); Portuguese version: [docs/painel.html](docs/painel.html)) showing what a palliative team lead would track:

- **Demand:** requests per week, by urgency, by type, and by time of day (which shapes the on-call roster).
- **Responsiveness:** time to first answer against the agreed deadline for each urgency, time to resolution, overdue and unreviewed requests.
- **Workload per discipline:** requests handled and resolved by nursing, physicians, nutrition, psychology, social work and chaplaincy, and how fast each answers.
- **Calls:** scheduled versus held, so hard conversations are not left to text.
- **Safety and quality:** urgencies the team had to raise or lower, follow-ups merged instead of duplicated, AI summaries rated useful by the team, suggested owner kept, and requests that went through without AI because of a failure.

## Stack

| Piece | What it does |
|---|---|
| [vilma/bot.py](vilma/bot.py) | Telegram bot (long polling): linking, urgency buttons, grouping, follow-ups, delivery |
| [vilma/triagem.py](vilma/triagem.py) | Claude calls: organize a request, suggest the related open request |
| [vilma/pipefy.py](vilma/pipefy.py) | Pipefy GraphQL client: patients, caregivers, cards, comments, attachments |
| [vilma/eventos.py](vilma/eventos.py) | Audit log: SQLite, UPDATE/DELETE blocked by triggers, SHA-256 chain |
| [vilma/relatorio.py](vilma/relatorio.py) | Shift report (I-PASS style): care plan, overdue and unreviewed requests, timeline |
| [vilma/agenda_google.py](vilma/agenda_google.py) | Google Calendar: free slots, calls with Meet link, no clinical data in events |
| [scripts/pipefy_setup.py](scripts/pipefy_setup.py) | Builds the whole Pipefy structure idempotently ([data model](docs/pipefy-modelo.md)) |

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                       # Telegram, Anthropic and Pipefy tokens
.venv/bin/python -m pytest -q              # 24 tests, no network
.venv/bin/python scripts/pipefy_setup.py --criar     # pipe, phases, fields and tables
.venv/bin/python scripts/pipefy_setup.py --semente   # a fictional patient and caregivers
.venv/bin/python -m vilma.bot              # then send /vincular HX4K9P to your bot
.venv/bin/python scripts/demo_plantao.py   # sample shift report
```

Example output: [docs/exemplos/relatorio-plantao.md](docs/exemplos/relatorio-plantao.md).

## Where it stands and what comes next

**Stage: working prototype, not yet validated with users.** The bot, the AI steps, the Pipefy pipe, the audit log and the shift report run end to end against the real APIs, with fictional data only. Nothing here proves yet that families and clinical teams want it or that the AI is good enough on real messages. Not for clinical use.

```
Prototype ●──── Validate ○──── Pilot ○──── Learn ○──── Decide ○
(you are here)
```

The next stage has two goals: **validate the product with the people who would use it**, and **collect consented, labeled data to improve the AI.** Ordered by risk, not by build effort:

| # | Step | Question it answers | How | Exit criteria |
|---|---|---|---|---|
| 1 | Problem and workflow validation | Is this the right problem, and will a team change how it works? | Interviews with ~8 caregiver families and 2 palliative teams; demo walkthrough with the team; map today's channels (phone, email, WhatsApp) | A team commits to a pilot; the top request types are confirmed |
| 2 | Baseline eval set | How good is the AI before any real data? | ~60 synthetic cases written with clinicians: dose requests, prognosis questions, emergency wording, split messages, follow-ups. Automated graders plus a rubric-based LLM judge, run on every prompt change | Targets agreed with the team, e.g. zero clinical advice and no missed red-flag wording in the set |
| 3 | Pilot | Does it help in real care, without adding risk? | 1 team, 5–10 families, about 8 weeks. Ethics approval, informed consent, LGPD and data-processing agreements. The team reviews every AI output | Time to first team answer, duplicate requests, urgency divergences, team time per request, caregiver and team satisfaction |
| 4 | Learn from pilot data | What should the AI do better? | The team rates each summary and suggested owner directly in the card. De-identified cases join the eval set. Prompt or model changes ship only if the evals improve | Measured gains on the eval set; error categories documented |
| 5 | Decide | Scale, change, or stop? | WhatsApp Business, hosting, security review, cost per request | Go / no-go based on pilot metrics |

**Why Pipefy first.** Pipefy is low-code: phases, fields, forms, automations and permissions change in minutes, without a deploy. That makes it the right tool for validation, when each team will want its own steps (who triages, which disciplines, which deadlines). Once a workflow is validated, it can move to a front end built around that team's needs, keeping the same bot, AI layer and audit log.

**Integrations.** The bot already talks to Telegram, Pipefy and Google Calendar. The same pattern extends to the tools teams already use: email (requests and answers by email for families who prefer it, alerts to the on-call clinician), WhatsApp Business, hospital records and scheduling systems, and messaging tools used inside the team.

**Biggest risk:** team adoption, not AI quality. If the clinical team does not work from the Pipefy board, a better model does not matter, which is why step 1 comes before any further AI work.

**Candidate AI work, gated by the pilot:** retrieval over the team's own protocols and FAQs (administrative answers for families with cited sources; reply drafts for the team to approve), and cost and latency tuning measured against the eval set.

The code and product text are in Portuguese because the product is for Brazilian families and teams.

## Para equipes de cuidados paliativos

Você é médico paliativista, lidera uma equipe de cuidados paliativos ou coordena atendimento domiciliar? A Vilma pode ser adaptada ao jeito que a sua equipe trabalha:

- **Processo sob medida:** as etapas, os campos, os prazos por urgência e quem responde cada tipo de pedido são configurados no Pipefy com a sua equipe, e ajustados durante o uso.
- **Integração com o que vocês já usam:** e-mail, WhatsApp, agenda, prontuário eletrônico e sistemas internos.
- **Painel de métricas** do atendimento para a coordenação ([exemplo](docs/exemplos/painel-metricas.png)).
- **Interface própria**, quando o processo estiver validado.

Customizações de processo e integrações com outros sistemas são possíveis. Para conversar sobre um piloto e receber um orçamento, entre em contato pelo [perfil no GitHub](https://github.com/Xenawarrior12) ou abra uma [issue neste repositório](https://github.com/Xenawarrior12/vilma/issues/new?title=Contato%20-%20piloto%20Vilma).

*(For palliative care teams: the workflow, integrations and dashboard can be tailored to your team. Get in touch for a pilot and a quote.)*

## License

Copyright © 2026 [Xenawarrior12](https://github.com/Xenawarrior12). **All rights reserved.**

This repository is public so its work can be viewed and evaluated. No license is granted to copy, modify, distribute or use the code, documents, designs or the Vilma name, commercially or otherwise, without written permission. See [LICENSE](LICENSE).

