"""Notificações aos cuidadores e fluxos que combinam agenda, chat e auditoria.

Regras:
- Toda mensagem da equipe vai para TODOS os cuidadores ativos do paciente.
- Toda entrega e todo agendamento viram evento na trilha de auditoria.
- O bot nunca escreve conteúdo clínico próprio: só repassa o texto da equipe
  ou mensagens operacionais fixas (status, horário de ligação).
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Protocol

from .agenda_google import AgendaGoogle
from .eventos import Evento, RegistroEventos, agora_utc
from .relatorio import FUSO, _montar_solicitacoes

# Linguagem simples para a família (fases do pipe → status).
STATUS_FAMILIA = {
    "Nova solicitação": "recebida, aguardando a equipe",
    "Aguardando equipe": "recebida, aguardando a equipe",
    "Em atendimento": "a equipe está cuidando do seu pedido",
    "Aguardando família": "a equipe precisa de uma informação de vocês",
    "Aguardando avaliação de exames": "exames com a equipe para conferência",
    "Ligação agendada": "ligação marcada com a equipe",
    "Respondido": "respondida pela equipe",
    "Resolvido": "concluída",
}


class Canal(Protocol):
    def enviar(self, destino: str, texto: str) -> None: ...


class CanalTelegram:
    """Envio pela Bot API do Telegram (sem bibliotecas extras)."""

    def __init__(self, token: str | None = None):
        self.token = token or os.environ["TELEGRAM_BOT_TOKEN"]

    def enviar(self, destino: str, texto: str) -> None:
        import requests

        r = requests.post(
            f"https://api.telegram.org/bot{self.token}/sendMessage",
            json={"chat_id": destino, "text": texto, "disable_web_page_preview": True},
            timeout=15,
        )
        r.raise_for_status()


def _ativos(cuidadores: list[dict]) -> list[dict]:
    return [c for c in cuidadores if c.get("ativo", True) and c.get("telegram_id")]


def _hora(dt: datetime) -> str:
    return dt.astimezone(FUSO).strftime("%d/%m às %H:%M")


class Notificador:
    def __init__(self, registro: RegistroEventos, canal: Canal, agenda: AgendaGoogle | None = None):
        self.reg = registro
        self.canal = canal
        self.agenda = agenda

    # ---------------------------------------------------------- envio base

    def _enviar_a_todos(self, paciente_id: str, cuidadores: list[dict], texto: str,
                        solicitacao_id: str | None, motivo: str) -> int:
        enviados, falhas = 0, []
        for c in _ativos(cuidadores):
            try:
                self.canal.enviar(str(c["telegram_id"]), texto)
                enviados += 1
            except Exception as e:  # registra a falha, não interrompe os demais
                falhas.append(f"{c['nome']}: {type(e).__name__}")
        self.reg.registrar(Evento(
            ts=agora_utc(), paciente_id=paciente_id, solicitacao_id=solicitacao_id,
            tipo="mensagem_entregue", ator_tipo="sistema", ator_nome="Bot Vilma",
            conteudo=texto,
            dados={"destinatarios": enviados, "motivo": motivo, "falhas": falhas},
        ))
        return enviados

    # ---------------------------------------------------------- fluxos

    def entregar_resposta(self, paciente_id: str, cuidadores: list[dict], solicitacao_id: str,
                          texto_equipe: str, profissional: str) -> int:
        """Repassa a resposta escrita pela equipe a todos os cuidadores."""
        msg = f"Resposta da equipe ({profissional}) sobre o pedido #{solicitacao_id}:\n\n{texto_equipe}"
        return self._enviar_a_todos(paciente_id, cuidadores, msg, solicitacao_id, "resposta")

    def compartilhar_status(self, paciente_id: str, cuidadores: list[dict],
                            pedido_por: str = "equipe") -> str:
        """Envia aos cuidadores a situação das solicitações abertas, em linguagem simples."""
        sols = _montar_solicitacoes(self.reg.eventos_do_paciente(paciente_id))
        abertas = sorted((s for s in sols.values() if s.aberta), key=lambda s: s.aberta_em)
        if not abertas:
            msg = "Situação dos pedidos: nenhum pedido em aberto com a equipe no momento."
        else:
            linhas = ["Situação dos pedidos com a equipe:"]
            for s in abertas:
                linhas.append(f"• #{s.id} ({_hora(s.aberta_em)}): {STATUS_FAMILIA.get(s.fase, s.fase)}")
                for lig in s.ligacoes.values():
                    if lig.get("situacao") in ("agendada", "remarcada") and lig.get("inicio"):
                        linhas.append(f"   ligação marcada para {_hora(datetime.fromisoformat(lig['inicio']))}")
            msg = "\n".join(linhas)
        self._enviar_a_todos(paciente_id, cuidadores, msg, None, "status")
        self.reg.registrar(Evento(
            ts=agora_utc(), paciente_id=paciente_id, tipo="status_compartilhado",
            ator_tipo="sistema", ator_nome="Bot Vilma",
            dados={"pedido_por": pedido_por, "abertas": len(abertas)},
        ))
        return msg

    def agendar_ligacao(self, paciente: dict, cuidadores: list[dict], solicitacao_id: str,
                        inicio: datetime, profissional: str, email_profissional: str,
                        duracao: timedelta = timedelta(minutes=20)):
        """Cria o evento no Google Calendar, registra na auditoria e avisa no chat."""
        if self.agenda is None:
            raise RuntimeError("Notificador sem agenda configurada")
        lig = self.agenda.agendar_ligacao(
            solicitacao_id=solicitacao_id,
            primeiro_nome_paciente=paciente["nome"].split()[0],
            inicio=inicio, duracao=duracao,
            email_profissional=email_profissional,
            emails_cuidadores=[c.get("email") for c in cuidadores if c.get("ativo", True)],
        )
        self.reg.registrar(Evento(
            ts=agora_utc(), paciente_id=paciente["prontuario"], solicitacao_id=solicitacao_id,
            tipo="ligacao_agendada", ator_tipo="equipe", ator_nome=profissional,
            dados={**lig.como_dados(), "profissional": profissional},
        ))
        texto = (f"Ligação marcada com {profissional} para {_hora(lig.inicio)} "
                 f"(pedido #{solicitacao_id}).")
        if lig.link_chamada:
            texto += f"\nLink da chamada: {lig.link_chamada}"
        texto += "\nSe não puderem nesse horário, respondam aqui para remarcarmos."
        self._enviar_a_todos(paciente["prontuario"], cuidadores, texto, solicitacao_id, "ligacao")
        return lig

    def remarcar_ligacao(self, paciente: dict, cuidadores: list[dict], solicitacao_id: str,
                         evento_agenda_id: str, novo_inicio: datetime, profissional: str,
                         duracao: timedelta = timedelta(minutes=20)):
        lig = self.agenda.remarcar(evento_agenda_id, novo_inicio, duracao)
        self.reg.registrar(Evento(
            ts=agora_utc(), paciente_id=paciente["prontuario"], solicitacao_id=solicitacao_id,
            tipo="ligacao_remarcada", ator_tipo="equipe", ator_nome=profissional,
            dados={**lig.como_dados(), "profissional": profissional},
        ))
        self._enviar_a_todos(
            paciente["prontuario"], cuidadores,
            f"A ligação do pedido #{solicitacao_id} foi remarcada para {_hora(lig.inicio)}.",
            solicitacao_id, "ligacao")
        return lig

    def cancelar_ligacao(self, paciente: dict, cuidadores: list[dict], solicitacao_id: str,
                         evento_agenda_id: str, profissional: str, motivo: str = "") -> None:
        self.agenda.cancelar(evento_agenda_id)
        self.reg.registrar(Evento(
            ts=agora_utc(), paciente_id=paciente["prontuario"], solicitacao_id=solicitacao_id,
            tipo="ligacao_cancelada", ator_tipo="equipe", ator_nome=profissional,
            conteudo=motivo, dados={"evento_agenda_id": evento_agenda_id},
        ))
        self._enviar_a_todos(
            paciente["prontuario"], cuidadores,
            f"A ligação do pedido #{solicitacao_id} foi cancelada pela equipe."
            + (f" Motivo: {motivo}" if motivo else ""),
            solicitacao_id, "ligacao")
