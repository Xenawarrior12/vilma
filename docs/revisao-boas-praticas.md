# Revisão: Vilma × boas práticas de cuidados paliativos

Data: 2026-12-07 · Escopo: PRD, modelo do Pipefy e fluxos do bot.

Esta revisão compara o desenho do produto com referências de cuidados paliativos (OMS, ANCP, Ministério da Saúde, CFM) e com a literatura de telessaúde em cuidado domiciliar. **Não é parecer clínico.** Antes de qualquer uso real, a equipe de paliativos do serviço precisa validar os itens marcados como "validar com a equipe".

## Resumo

| # | Boa prática | Como estava | O que mudou |
|---|---|---|---|
| 1 | Plano de cuidados e metas de cuidado registrados e visíveis a toda a equipe | Ficha só com dados clínicos | Ficha ganhou **metas de cuidado, DAV, local preferido, orientação para intercorrências e PPS**. O relatório de plantão abre por eles |
| 2 | Plano de crise para o domicílio: o que fazer antes de chamar emergência | 🔴 mandava ligar 192 (SAMU) | 🔴 mostra a **orientação de intercorrências escrita pela equipe** para aquele paciente. O 192 aparece conforme o plano. Continua sem IA |
| 3 | Diretivas antecipadas de vontade (Resolução CFM 1.995/2012) | Não previstas | Campo próprio na ficha, preenchido só pela equipe a partir do prontuário, e destacado no relatório |
| 4 | Família como unidade de cuidado | Responsáveis: enfermagem, médico, nutrição, administrativo | Inclui **psicologia, serviço social e assistência espiritual**. O cuidador pode pedir apoio para si |
| 5 | Equipe interdisciplinar com informação compartilhada | Histórico disperso nos cards | **Relatório de auditoria e passagem de plantão** com todas as interações, com data e hora |
| 6 | Continuidade entre turnos (passagem de plantão estruturada) | Não previsto | Relatório segue lógica I-PASS: gravidade e plano → paciente → ações → panorama → histórico |
| 7 | Comunicação de notícias difíceis em conversa, não por texto (ex.: protocolo SPIKES) | Implícito | Regra explícita: prognóstico e mudanças de plano não vão por chat. A equipe agenda ligação, e o agendamento entrou no fluxo (Google Calendar) |
| 8 | Avaliação funcional e de sintomas por profissional | ESAS havia saído junto com o check-in diário | **PPS registrado pela equipe** na ficha. A IA não pontua escalas. ESAS fica como opção da equipe em consultas, fora do chat |
| 9 | Consentimento e autonomia do paciente | Vínculo só pelo código | Termo de uso aceito por cada cuidador e registro de **consentimento do paciente** (ou responsável legal) para compartilhar informações com os cuidadores. Telemedicina segue as regras do CFM |
| 10 | Registro em prontuário | Pipefy como "CRM clínico" | O relatório deixa claro que **não substitui o prontuário**. Condutas dadas no chat precisam ser registradas no prontuário oficial |
| 11 | Cuidado após o óbito e luto | Não previsto | Status "Óbito" encerra o canal com mensagem escrita pela equipe e oferta de acompanhamento de luto. Nenhuma mensagem automática depois disso |
| 12 | Cuidado com sobrecarga do cuidador | Não previsto | Tipo de solicitação "Apoio ao cuidador", roteado para psicologia ou serviço social |
| 13 | Acesso fora do horário | Prazo de resposta fixo | O PRD exige que o serviço defina a cobertura noturna. Fora dela, o bot informa o canal de plantão do serviço e o prazo esperado, sem prometer resposta imediata |

## Detalhamento

### 1 e 2. Plano de cuidados e plano de crise

Em cuidado paliativo domiciliar, a pior intercorrência para a família é a que não estava prevista. Sem orientação, a família chama a emergência, e o paciente pode receber intervenções que ele mesmo havia recusado (intubação, reanimação, internação em UTI). Por isso as boas práticas pedem um plano antecipado para as intercorrências mais prováveis, escrito pela equipe e acessível à família.

**Decisão:** a mensagem fixa do 🔴 passa a ser a `orientacao_intercorrencias` do paciente, escrita pela equipe. Se o campo estiver vazio, o bot usa o texto padrão do serviço (que inclui o SAMU 192), e o relatório mostra ⚠️ "não registrada".

### 3. Diretivas antecipadas de vontade

A Resolução CFM 1.995/2012 permite que o médico registre no prontuário as diretivas que o paciente comunicou, e estabelece que elas prevalecem sobre a vontade dos familiares. Para o médico de plantão, saber disso é decisivo.

**Decisão:** o campo é **somente da equipe**, nunca preenchido por familiares ou pela IA, e aparece no topo do relatório.

### 5 e 6. Relatório de auditoria e passagem de plantão

O relatório (`python -m vilma.relatorio`) mostra, nesta ordem:
1. Plano de cuidados, DAV, conduta em intercorrências e PPS
2. Resumo do paciente (diagnóstico, dispositivos, medicamentos, cuidadores)
3. **Requer atenção**: solicitações abertas por urgência, com destaque para as que passaram do prazo, as urgências ainda não revisadas, as ligações agendadas e os exames a conferir
4. Panorama do período (volumes, tempo até a primeira ação, prazos, divergências de urgência)
5. Histórico de cada solicitação
6. Linha do tempo completa, com data e hora

**Auditoria:** os eventos são imutáveis (o banco bloqueia alteração e exclusão) e encadeados por hash. O relatório informa se a trilha está íntegra. Conteúdo gerado por IA aparece sempre marcado como tal.

Exemplo com dados fictícios: [`exemplos/relatorio-plantao.md`](exemplos/relatorio-plantao.md).

### 7. Comunicação e agendamento

A conversa por texto serve bem para logística e dúvidas práticas. Notícias difíceis, mudança de plano e conversas sobre fim de vida pedem conversa síncrona, de preferência com vídeo e com a família reunida.

**Decisão:** a equipe agenda a ligação pelo Vilma:
- o evento é criado no Google Calendar com link do Meet;
- os cuidadores com e-mail recebem convite e lembretes, e todos recebem o aviso no Telegram;
- remarcações e cancelamentos avisam todo mundo e ficam na trilha;
- o evento não leva diagnóstico nem nome completo, só o primeiro nome e o número da solicitação.

**Regra nova para a IA:** nunca falar de prognóstico, evolução da doença ou fim de vida. Se a família perguntar, a IA acolhe, explica que a equipe vai conversar sobre isso e sugere o tipo "conversa com a equipe".

### 9. Consentimento

- Cada cuidador aceita o termo de uso no primeiro `/vincular`.
- A ficha registra que o paciente (ou o responsável legal) autorizou compartilhar informações com os cuidadores vinculados.
- Ligações com vídeo são teleconsulta ou teleorientação: **validar com a equipe** os requisitos da regulamentação de telemedicina do CFM (Resolução 2.314/2022) e da LGPD para dados sensíveis.

### 11. Óbito e luto

Quando o status do paciente muda para "Óbito":
- o bot para de responder com IA;
- envia uma única mensagem, escrita pela equipe, com condolências e o contato para acompanhamento de luto;
- desativa os vínculos depois de um prazo definido pela equipe;
- o relatório continua disponível para auditoria.

## Pontos a validar com a equipe

1. Prazos de resposta por urgência (30 min / 4 h / 24 h) e cobertura noturna real do serviço.
2. Texto padrão de intercorrências quando o campo estiver vazio.
3. Quem pode registrar DAV e plano de cuidados no Pipefy (só médicos?).
4. Requisitos de telemedicina e de registro em prontuário das orientações dadas por chat.
5. Tempo de guarda dos registros do Vilma e quem pode gerar o relatório de auditoria.

## Fontes

- [Manual de Cuidados Paliativos ANCP, 2ª ed. (2012)](https://edisciplinas.usp.br/pluginfile.php/5906161/mod_folder/content/0/Manual-de-cuidados-paliativos-ANCP.pdf): comunicação, equipe multiprofissional, plano de cuidados, família
- [Ministério da Saúde: Linha de cuidado e diretrizes assistenciais em cuidados paliativos](https://www.gov.br/saude/pt-br/composicao/saes/cuidados-paliativos/publicacoes/linha-de-cuidado-e-diretrizes-assistenciais-cuidados-paliativos.pdf)
- [Nota Técnica nº 48/2025 CGADOM/MS: cuidados paliativos na atenção domiciliar](https://www.gov.br/saude/pt-br/composicao/saes/melhor-em-casa/notas-tecnicas-e-informativas/nota-tecnica-no-48-2025-cgadom-dahud-saes-ms)
- [Prefeitura de SP: Diretrizes de cuidados paliativos](https://capital.sp.gov.br/documents/d/saude/diretrizes_cuidados_paliativos_25_v2-pdf) e [kit de cuidados paliativos](https://prefeitura.sp.gov.br/documents/d/saude/kit_cuidados_paliativos_v1_24-pdf): plano de cuidados compartilhado pela equipe
- [CFM: registro de diretivas antecipadas em prontuário (Res. 1.995/2012)](https://portal.cfm.org.br/noticias/pacientes-poderao-registrar-em-prontuario-a-quais-procedimentos-querem-ser-submetidos-no-fim-da-vida/) e [texto da resolução](https://www.normasbrasil.com.br/norma/resolucao-1995-2012_244750.html)
- [Best Practices for Providing Patient-Centered Tele-Palliative Care to Cancer Patients (2023)](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC10046317/)
- [Telehealth for Home-Based Palliative Care: Systematic Mixed Studies Review](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC10131904/): envolver usuários no desenho
- [CAPC: Telehealth Best Practices for Palliative Care](https://capc.org/events/recorded-webinars/telehealth-best-practices-for-palliative-care)
