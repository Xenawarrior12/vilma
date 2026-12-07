"""Importa para a trilha de auditoria o que a equipe faz direto no Pipefy.

O bot registra na hora o que passa por ele (mensagens, anexos, entregas).
Mudanças de fase e comentários feitos pela equipe na interface do Pipefy são
trazidos por aqui, com `origem_id` estável para não duplicar.
"""

from __future__ import annotations

import os
from datetime import datetime

from .eventos import Evento, RegistroEventos

URL = "https://api.pipefy.com/graphql"

CONSULTA_CARD = """
query($id: ID!) {
  card(id: $id) {
    id
    created_at
    phases_history { phase { name } firstTimeIn }
    comments { id created_at text author { name } }
  }
}
"""


def _dt(txt: str) -> datetime:
    return datetime.fromisoformat(txt.replace("Z", "+00:00"))


def eventos_do_card(card: dict, paciente_id: str) -> list[Evento]:
    """Converte o JSON de um card do Pipefy em eventos de auditoria."""
    sid = str(card["id"])
    evs: list[Evento] = []
    historico = sorted(card.get("phases_history", []), key=lambda h: h["firstTimeIn"])
    anterior = None
    for h in historico:
        fase = h["phase"]["name"]
        if anterior is not None:
            evs.append(Evento(
                ts=_dt(h["firstTimeIn"]), paciente_id=paciente_id, solicitacao_id=sid,
                tipo="fase_alterada", ator_tipo="equipe", ator_nome="Equipe (Pipefy)",
                dados={"de": anterior, "para": fase},
                origem_id=f"pipefy:{sid}:fase:{fase}:{h['firstTimeIn']}",
            ))
        anterior = fase
    for c in card.get("comments", []):
        evs.append(Evento(
            ts=_dt(c["created_at"]), paciente_id=paciente_id, solicitacao_id=sid,
            tipo="nota_equipe", ator_tipo="equipe",
            ator_nome=(c.get("author") or {}).get("name", "Equipe"),
            conteudo=c.get("text", ""),
            origem_id=f"pipefy:{sid}:comentario:{c['id']}",
        ))
    return evs


def importar_card(registro: RegistroEventos, card: dict, paciente_id: str) -> int:
    """Grava os eventos novos do card. Retorna quantos entraram."""
    return sum(1 for ev in eventos_do_card(card, paciente_id) if registro.registrar(ev))


def buscar_card(card_id: str, token: str | None = None) -> dict:
    import requests

    r = requests.post(
        URL,
        json={"query": CONSULTA_CARD, "variables": {"id": card_id}},
        headers={"Authorization": f"Bearer {token or os.environ['PIPEFY_API_TOKEN']}"},
        timeout=30,
    )
    r.raise_for_status()
    corpo = r.json()
    if corpo.get("errors"):
        raise RuntimeError(corpo["errors"])
    return corpo["data"]["card"]
