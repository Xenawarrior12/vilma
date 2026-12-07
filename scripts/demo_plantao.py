"""Gera uma noite fictícia de plantão e o relatório de passagem.

    .venv/bin/python scripts/demo_plantao.py

Saída: docs/exemplos/relatorio-plantao.md (dados 100% sintéticos).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from vilma.eventos import Evento, RegistroEventos  # noqa: E402
from vilma.pipefy_sync import importar_card  # noqa: E402
from vilma.relatorio import FUSO, gerar_relatorio  # noqa: E402

PID = "TESTE-0001"
FILHO, FILHA = "Filho (ficticio)", "Filha (ficticia)"
ENF_ANA, ENF_CARLA = "Enf. Ana (ficticia)", "Enf. Carla (ficticia)"
DR_MARCOS, DRA = "Dr. Marcos (ficticio)", "Dra. Exemplo (ficticia)"
BOT, IA = "Bot Vilma", "Claude"


def t(dia: int, hora: str) -> datetime:
    h, m = map(int, hora.split(":"))
    return datetime(2026, 12, dia, h, m, tzinfo=FUSO)


def cenario() -> list[Evento]:
    E = Evento
    return [
        # Antes do plantão
        E(t(6, "08:00"), PID, "cuidador_vinculado", "familia", FILHO, dados={"cuidador": FILHO}),
        E(t(6, "08:05"), PID, "cuidador_vinculado", "familia", FILHA, dados={"cuidador": FILHA}),
        E(t(6, "10:00"), PID, "solicitacao_aberta", "equipe", ENF_ANA, "Exames de controle",
          "S-0007", {"origem": "equipe"}),
        E(t(6, "10:00"), PID, "exames_solicitados", "equipe", ENF_ANA,
          "Hemograma, creatinina, potássio", "S-0007"),
        E(t(6, "10:01"), PID, "mensagem_entregue", "sistema", BOT,
          "Guia de exames enviada", "S-0007", {"destinatarios": 2}),
        E(t(6, "15:20"), PID, "exames_recebidos", "familia", FILHA, "", "S-0007",
          {"arquivo": "resultado-lab.pdf"}),
        E(t(6, "15:21"), PID, "pendencias_exames_ia", "ia", IA,
          "Pedidos: hemograma, creatinina, potássio. Recebidos: hemograma, creatinina. "
          "Possível pendência: potássio.", "S-0007"),
        E(t(6, "15:21"), PID, "fase_alterada", "sistema", BOT, "", "S-0007",
          {"de": "Aguardando família", "para": "Aguardando avaliação de exames"}),

        # Plantão noturno: 06/12 19:00 a 07/12 07:00
        E(t(6, "19:42"), PID, "solicitacao_aberta", "familia", FILHA,
          "A mãe vomitou duas vezes depois do jantar e não quer beber água.", "S-0008"),
        E(t(6, "19:42"), PID, "urgencia_informada", "familia", FILHA, "", "S-0008", {"urgencia": "amarelo"}),
        E(t(6, "19:43"), PID, "pergunta_ia", "ia", IA,
          "Desde que horas ela está vomitando? Ela tomou a ondansetrona hoje?", "S-0008"),
        E(t(6, "19:45"), PID, "mensagem_familia", "familia", FILHA,
          "Desde umas 19h. Tomou ondansetrona às 8h da manhã.", "S-0008"),
        E(t(6, "19:46"), PID, "resumo_ia", "ia", IA,
          "Família relata 2 episódios de vômito após o jantar (desde ~19h) e recusa de líquidos. "
          "Última ondansetrona às 08h (prescrição: 8/8h se náusea).", "S-0008",
          {"assunto": "Vômitos após o jantar e recusa de líquidos"}),
        E(t(6, "19:46"), PID, "responsavel_sugerido", "ia", IA, "", "S-0008", {"responsavel": "Enfermagem"}),
        E(t(6, "19:46"), PID, "fase_alterada", "sistema", BOT, "", "S-0008",
          {"de": "Nova solicitação", "para": "Aguardando equipe"}),
        E(t(6, "20:30"), PID, "urgencia_revisada", "equipe", ENF_CARLA, "", "S-0008", {"urgencia": "amarelo"}),
        E(t(6, "20:30"), PID, "responsavel_definido", "equipe", ENF_CARLA, "", "S-0008", {"responsavel": "Enfermagem"}),
        E(t(6, "20:41"), PID, "resposta_equipe", "equipe", ENF_CARLA,
          "Podem dar a ondansetrona agora, conforme a receita. Ofereçam líquidos em pequenos goles "
          "a cada 15 minutos. Se vomitar de novo nas próximas 2 horas, escrevam aqui.", "S-0008"),
        E(t(6, "20:41"), PID, "mensagem_entregue", "sistema", BOT, "Resposta da equipe entregue",
          "S-0008", {"destinatarios": 2}),
        E(t(6, "20:41"), PID, "fase_alterada", "equipe", ENF_CARLA, "", "S-0008",
          {"de": "Aguardando equipe", "para": "Respondido"}),
        E(t(6, "21:00"), PID, "cuidador_vinculado", "familia", "Cuidadora contratada (ficticia)",
          dados={"cuidador": "Cuidadora contratada (ficticia)"}),
        E(t(6, "21:05"), PID, "status_compartilhado", "sistema", BOT, dados={"abertas": 2}),

        E(t(6, "23:05"), PID, "solicitacao_aberta", "familia", FILHO,
          "A bolsa da sonda está sem urina desde a tarde e ela reclama de dor na barriga.", "S-0009"),
        E(t(6, "23:05"), PID, "urgencia_informada", "familia", FILHO, "", "S-0009", {"urgencia": "vermelho"}),
        E(t(6, "23:05"), PID, "alerta_urgente", "sistema", BOT,
          "Mensagem fixa enviada à família com a orientação de intercorrências; e-mail ao plantão.",
          "S-0009"),
        E(t(6, "23:06"), PID, "anexo_recebido", "familia", FILHO, "", "S-0009", {"arquivo": "foto-bolsa.jpg"}),
        E(t(6, "23:07"), PID, "resumo_ia", "ia", IA,
          "Família relata bolsa da SVD sem débito desde a tarde e dor abdominal. Foto da bolsa anexada.",
          "S-0009", {"assunto": "SVD sem débito urinário e dor abdominal"}),
        E(t(6, "23:07"), PID, "responsavel_sugerido", "ia", IA, "", "S-0009", {"responsavel": "Enfermagem"}),
        E(t(6, "23:12"), PID, "responsavel_definido", "equipe", DR_MARCOS, "", "S-0009", {"responsavel": "Médico"}),
        E(t(6, "23:14"), PID, "resposta_equipe", "equipe", DR_MARCOS, "Vou ligar agora para vocês.", "S-0009"),
        E(t(6, "23:14"), PID, "mensagem_entregue", "sistema", BOT, "Resposta da equipe entregue",
          "S-0009", {"destinatarios": 3}),
        E(t(6, "23:28"), PID, "ligacao_realizada", "equipe", DR_MARCOS,
          "Ligação de 12 min. Sonda estava dobrada sob a perna; após reposicionar, voltou a drenar. "
          "Orientado observar dor e débito na próxima hora.", "S-0009", {"profissional": DR_MARCOS}),
        E(t(7, "00:35"), PID, "mensagem_familia", "familia", FILHO,
          "Drenou bastante e ela está mais tranquila, dormiu.", "S-0009"),
        E(t(7, "00:40"), PID, "solicitacao_resolvida", "equipe", DR_MARCOS, "", "S-0009"),

        E(t(7, "01:30"), PID, "solicitacao_aberta", "familia", FILHA,
          "Apareceu uma mancha arroxeada no braço esquerdo.", "S-0010"),
        E(t(7, "01:30"), PID, "urgencia_informada", "familia", FILHA, "", "S-0010", {"urgencia": "amarelo"}),
        E(t(7, "01:31"), PID, "anexo_recebido", "familia", FILHA, "", "S-0010", {"arquivo": "foto-braco.jpg"}),
        E(t(7, "01:32"), PID, "pergunta_ia", "ia", IA, "Ela bateu o braço ou caiu nas últimas horas?", "S-0010"),
        E(t(7, "01:34"), PID, "mensagem_familia", "familia", FILHA, "Não que a gente tenha visto.", "S-0010"),
        E(t(7, "01:35"), PID, "resumo_ia", "ia", IA,
          "Mancha arroxeada no braço esquerdo notada à 01h30, sem trauma conhecido. Foto anexada.",
          "S-0010", {"assunto": "Mancha arroxeada no braço esquerdo"}),
        E(t(7, "01:35"), PID, "responsavel_sugerido", "ia", IA, "", "S-0010", {"responsavel": "Médico"}),

        E(t(7, "02:10"), PID, "solicitacao_aberta", "familia", FILHO,
          "Podemos trocar o horário da lactulose para a manhã?", "S-0011"),
        E(t(7, "02:10"), PID, "urgencia_informada", "familia", FILHO, "", "S-0011", {"urgencia": "verde"}),
        E(t(7, "02:11"), PID, "resumo_ia", "ia", IA, "Família pergunta se pode mudar o horário da lactulose.",
          "S-0011", {"assunto": "Mudança de horário da lactulose"}),
        E(t(7, "02:11"), PID, "responsavel_sugerido", "ia", IA, "", "S-0011", {"responsavel": "Médico"}),

        E(t(7, "06:00"), PID, "solicitacao_aberta", "equipe", ENF_CARLA,
          "Pele da região sacral", "S-0012", {"origem": "equipe"}),
        E(t(7, "06:00"), PID, "solicitacao_equipe", "equipe", ENF_CARLA,
          "Por favor, enviem uma foto da pele da região do cóccix para avaliarmos.", "S-0012"),
        E(t(7, "06:01"), PID, "mensagem_entregue", "sistema", BOT, "Pedido da equipe entregue",
          "S-0012", {"destinatarios": 3}),
        E(t(7, "06:50"), PID, "ligacao_agendada", "equipe", ENF_CARLA, "", "S-0008", {
            "evento_agenda_id": "demo-evt-1", "inicio": t(7, "10:00").isoformat(),
            "profissional": DRA, "link_chamada": "https://meet.google.com/xxx-demo-xxx"}),
    ]


def card_pipefy_demo() -> dict:
    """Simula o JSON do Pipefy para a S-0012 (fase movida pela equipe na interface)."""
    return {
        "id": "S-0012",
        "phases_history": [
            {"phase": {"name": "Nova solicitação"}, "firstTimeIn": "2026-12-07T09:00:00Z"},
            {"phase": {"name": "Aguardando família"}, "firstTimeIn": "2026-12-07T09:01:30Z"},
        ],
        "comments": [{"id": "c1", "created_at": "2026-12-07T09:02:00Z",
                      "text": "Paciente acamada há 5 dias, avaliar risco de lesão por pressão.",
                      "author": {"name": ENF_CARLA}}],
    }


def main() -> None:
    db = RAIZ / "data" / "demo-eventos.db"
    db.unlink(missing_ok=True)
    reg = RegistroEventos(db)
    for ev in cenario():
        reg.registrar(ev)
    importar_card(reg, card_pipefy_demo(), PID)
    ficha = json.loads((RAIZ / "data" / "paciente-ficticio.json").read_text(encoding="utf-8"))
    md = gerar_relatorio(reg, ficha, desde=t(6, "19:00"), ate=t(7, "07:00"),
                         gerado_por=f"{DRA}, plantão diurno", agora=t(7, "07:00"))
    saida = RAIZ / "docs" / "exemplos" / "relatorio-plantao.md"
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(md, encoding="utf-8")
    reg.fechar()
    print(f"Relatório salvo em {saida}")


if __name__ == "__main__":
    main()
