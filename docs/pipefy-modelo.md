# Vilma: modelo de dados no Pipefy

> **Instalado em 2026-12-07** na organização "Vilma" do Pipefy por `scripts/pipefy_setup.py --criar` (estrutura) e `--semente` (paciente fictícia Helena e 2 cuidadores). IDs em `config/pipefy_ids.json`. Automações (prazos e e-mail do 🔴) são configuradas à mão na interface.

Configuração da conta Pipefy do protótipo. Todos os dados de teste são fictícios (ver `data/paciente-ficticio.json`).

## 1. Database "Pacientes"

Replica a Ficha de Encaminhamento para Cuidados Paliativos (só a estrutura de campos).

| Campo | Tipo | Obrigatório | Observação |
|---|---|---|---|
| Nome | Texto curto | Sim | Título do registro |
| Data de nascimento | Data | Sim | |
| Sexo | Seleção (F / M / Outro) | Não | |
| Prontuário | Texto curto | Sim | Único |
| Origem do encaminhamento | Texto curto | Não | Ex.: "Especialidade: Oncologia Clínica" |
| Diagnóstico principal | Texto curto | Sim | |
| Diagnósticos secundários | Texto longo | Não | Um por linha |
| Comorbidades | Checklist + texto | Não | HAS, DM2, DPOC, IC, IRC, outros |
| Tratamentos realizados | Checklist | Não | Quimioterapia, Radioterapia, Cirurgia, Imunoterapia |
| Sintomas e cuidados | Checklist | Não | Dor, Náusea, Constipação, Inapetência, Dispneia, Lesões de pele, outros |
| Dispositivos | Checklist | Não | GTT, TQT, SVD, SNE, Colostomia, O2 |
| Medicamentos | Texto longo | Não | Formato `Nome · dose · posologia`, um por linha (o bot lê assim) |
| Profissional responsável | Responsável (usuário) | Sim | |
| Data do encaminhamento | Data | Sim | |
| PPS (%) | Número | Não | Palliative Performance Scale, avaliado pela equipe |
| Data do PPS | Data | Não | |
| Metas de cuidado | Texto longo | Sim | Plano de cuidados definido com paciente e família |
| Diretivas antecipadas de vontade | Texto longo | Não | Só a equipe preenche, a partir do prontuário (Res. CFM 1.995/2012) |
| Local de cuidado preferido | Seleção (Domicílio / Hospital / Hospice / Não definido) | Não | |
| Orientação para intercorrências | Texto longo | Sim | Plano de crise escrito pela equipe. É o texto que o bot mostra no 🔴 |
| Plano atualizado em | Data | Sim | O relatório mostra a data |
| Consentimento para compartilhar com cuidadores | Seleção (Paciente / Responsável legal / Pendente) | Sim | Sem consentimento, o bot não vincula cuidadores |
| Mensagem de encerramento | Texto longo | Não | Escrita pela equipe, enviada uma única vez se o status virar "Óbito" |
| Código de vínculo | Texto curto | Sim | Gerado pelo bot (6 caracteres, ex.: `HX4K9P`) |
| Status | Seleção (Ativo / Alta / Óbito / Suspenso) | Sim | Bot só atende pacientes "Ativo" |

## 2. Database "Cuidadores"

Um registro por pessoa vinculada. Um paciente pode ter vários cuidadores.

| Campo | Tipo | Observação |
|---|---|---|
| Nome | Texto curto | Informado no `/vincular` |
| Paciente | Conexão → Pacientes | |
| Telegram chat_id | Texto curto | Preenchido pelo bot |
| Parentesco | Seleção (Filho(a), Cônjuge, Irmão(ã), Cuidador contratado, Outro) | |
| E-mail | E-mail | Opcional. Usado para convites de ligação do Google Calendar |
| Termo aceito em | Data e hora | Preenchido pelo bot no `/vincular` |
| Ativo | Seleção (Sim / Não) | A equipe desvincula marcando "Não" |
| Data do vínculo | Data | |

## 3. Pipe "Central de Cuidado"

Cada card = uma solicitação (da família ou da equipe).

### Fases

| # | Fase | Quem move | O que acontece |
|---|---|---|---|
| 1 | Nova solicitação | Bot | Card criado com resumo da IA |
| 2 | Aguardando equipe | Bot | Ordenado por urgência; alerta de SLA |
| 3 | Em atendimento | Equipe | Profissional assumiu o caso |
| 4 | Aguardando família | Equipe | Equipe pediu algo; bot repassa a todos os cuidadores |
| 5 | Aguardando avaliação de exames | Bot | Família enviou resultados |
| 6 | Ligação agendada | Equipe / bot | Evento criado no Google Calendar com link do Meet; bot avisa todos os cuidadores |
| 7 | Respondido | Equipe | Bot envia a resposta a todos os cuidadores |
| 8 | Resolvido | Equipe / automação | Fase final |

### Campos do card

| Campo | Tipo | Preenchido por |
|---|---|---|
| Paciente | Conexão → Pacientes | Bot |
| Cuidador solicitante | Conexão → Cuidadores | Bot |
| Origem | Seleção (Família / Equipe) | Bot |
| Tipo sugerido | Seleção (Sintoma, Medicação, Alimentação, Dispositivo, Exames, Apoio ao cuidador, Conversa com a equipe, Administrativo, Outro) | IA |
| Mensagem original | Texto longo | Bot (texto literal, sem edição) |
| Resumo da IA | Texto longo | IA (sem interpretação clínica) |
| Contexto da ficha | Texto longo | Bot (medicações e dispositivos do paciente) |
| Anexos | Anexo | Bot (fotos, PDFs) |
| Urgência informada pela família | Seleção (🔴 Urgente agora / 🟡 Hoje / 🟢 Pode esperar) | Família, via botões |
| Urgência revisada pela equipe | Seleção (mesmas opções) | Equipe |
| Responsável sugerido | Seleção (Enfermagem / Médico / Nutrição / Psicologia / Serviço social / Assistência espiritual / Administrativo) | IA |
| Responsável definido | Seleção (mesmas opções) | Equipe |
| Preferir conversa ao vivo | Seleção (Sim / Não) | Equipe. Use "Sim" para prognóstico, mudança de plano e notícias difíceis |
| Exames solicitados | Texto longo | Equipe (fluxo de exames) |
| Possíveis pendências de exames | Texto longo | IA (só compara nomes, não lê valores) |
| Resposta para a família | Texto longo | Equipe |
| Horário da ligação | Data e hora | Equipe (o bot cria o evento no Google Calendar) |
| Evento da agenda | Texto curto | Bot (ID do evento, para remarcar ou cancelar) |
| Link da chamada | Texto curto | Bot (Google Meet) |
| Entregue aos cuidadores em | Data e hora | Bot |

### Etiquetas

`🔴 Urgente`, `🟡 Hoje`, `🟢 Pode esperar`, `Solicitação da equipe`, `Exames`.

### Automações nativas do Pipefy

1. Card criado com urgência 🔴 → e-mail para a equipe de plantão + etiqueta `🔴 Urgente`.
2. SLA na fase "Aguardando equipe": 🔴 30 min, 🟡 4 h, 🟢 24 h (alerta de atraso).
3. Card em "Respondido" há 48 h sem nova mensagem → mover para "Resolvido".

> Confirmar no plano gratuito do Pipefy os limites de automações, usuários e databases antes de configurar.

## 4. Integração do bot (API GraphQL)

| Ação | Operação |
|---|---|
| Buscar paciente pelo código de vínculo | `table_records` / `findRecords` na database Pacientes |
| Registrar cuidador | `createTableRecord` em Cuidadores |
| Criar solicitação | `createCard` no pipe Central de Cuidado |
| Anexar arquivo | `createPresignedUrl` + upload + `updateCardField` |
| Ler respostas da equipe | polling a cada ~30 s em `cards` das fases 4, 6 e 7, filtrando por "Entregue aos cuidadores em" vazio |
| Marcar entrega | `updateCardField` em "Entregue aos cuidadores em" |

## 5. Trilha de auditoria

O Pipefy guarda o estado dos cards, mas não o que aconteceu no chat. Cada interação vira evento em `data/eventos.db`, um SQLite append-only com hashes encadeados (`vilma/eventos.py`). As mudanças de fase e os comentários feitos na interface do Pipefy entram por `vilma/pipefy_sync.py`, sem duplicar.

Relatório de passagem de plantão:

```
python -m vilma.relatorio --ficha data/paciente-ficticio.json --horas 12 --por "Dra. X" --saida relatorio.md
```

## 6. Configuração

IDs de pipe, fases, databases e campos ficam em `config/pipefy_ids.json` (gerado depois da configuração, sem segredos). Tokens ficam só no `.env`.
