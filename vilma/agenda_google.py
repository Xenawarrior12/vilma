"""Integração com o Google Calendar para ligações entre equipe e família.

- Consulta horários livres da equipe (freebusy).
- Cria a ligação com link do Google Meet e convida os cuidadores que têm e-mail.
  O Google envia o convite e os lembretes por e-mail; o bot avisa no Telegram.
- Remarca e cancela, avisando todos os convidados.

Privacidade: o evento não leva diagnóstico, sintomas nem nome completo do paciente.
Só o primeiro nome e o número da solicitação. O contexto clínico fica no Pipefy.

Configuração (uma vez):
1. Google Cloud Console → criar projeto → ativar "Google Calendar API".
2. Tela de consentimento OAuth (tipo "Externo", modo de teste, com o seu e-mail).
3. Credenciais → "ID do cliente OAuth" → tipo "App para computador" → baixar como
   `config/google_credentials.json`.
4. Rodar `python -m vilma.agenda_google --autorizar`. O token fica em
   `config/google_token.json` (no .gitignore).
5. Opcional: criar uma agenda "Vilma" e pôr o ID em GOOGLE_CALENDAR_ID no .env.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

ESCOPOS = ["https://www.googleapis.com/auth/calendar"]
FUSO_NOME = "America/Sao_Paulo"
CRED_PADRAO = Path("config/google_credentials.json")
TOKEN_PADRAO = Path("config/google_token.json")


@dataclass
class Ligacao:
    evento_agenda_id: str
    inicio: datetime
    fim: datetime
    link_evento: str
    link_chamada: str | None
    convidados: list[str]

    def como_dados(self) -> dict:
        """Formato usado nos eventos de auditoria."""
        return {
            "evento_agenda_id": self.evento_agenda_id,
            "inicio": self.inicio.isoformat(),
            "fim": self.fim.isoformat(),
            "link_evento": self.link_evento,
            "link_chamada": self.link_chamada,
            "convidados": len(self.convidados),
        }


def criar_servico(credenciais: Path = CRED_PADRAO, token: Path = TOKEN_PADRAO):
    """Autentica via OAuth (abre o navegador na primeira vez) e devolve o serviço."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = None
    if token.exists():
        creds = Credentials.from_authorized_user_file(str(token), ESCOPOS)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not credenciais.exists():
                raise FileNotFoundError(
                    f"{credenciais} não encontrado. Veja as instruções no topo de vilma/agenda_google.py."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(credenciais), ESCOPOS)
            creds = flow.run_local_server(port=0)
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text(creds.to_json(), encoding="utf-8")
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


class AgendaGoogle:
    def __init__(self, servico, calendario_id: str | None = None):
        self.svc = servico
        self.cal = calendario_id or os.getenv("GOOGLE_CALENDAR_ID") or "primary"

    # ------------------------------------------------------------ consulta

    def horarios_livres(
        self,
        agendas_equipe: list[str],
        inicio: datetime,
        fim: datetime,
        duracao: timedelta = timedelta(minutes=20),
        passo: timedelta = timedelta(minutes=30),
        expediente: tuple[int, int] = (8, 20),
    ) -> list[datetime]:
        """Horários em que TODAS as agendas informadas estão livres, dentro do expediente."""
        resp = self.svc.freebusy().query(body={
            "timeMin": inicio.isoformat(),
            "timeMax": fim.isoformat(),
            "timeZone": FUSO_NOME,
            "items": [{"id": a} for a in agendas_equipe],
        }).execute()
        ocupados = [
            (datetime.fromisoformat(b["start"].replace("Z", "+00:00")),
             datetime.fromisoformat(b["end"].replace("Z", "+00:00")))
            for cal in resp.get("calendars", {}).values()
            for b in cal.get("busy", [])
        ]
        livres = []
        t = inicio
        while t + duracao <= fim:
            local = t.astimezone(inicio.tzinfo)
            abre = local.replace(hour=expediente[0], minute=0, second=0, microsecond=0)
            fecha = local.replace(hour=expediente[1], minute=0, second=0, microsecond=0)
            no_expediente = abre <= local and local + duracao <= fecha
            conflito = any(t < f and t + duracao > i for i, f in ocupados)
            if no_expediente and not conflito:
                livres.append(t)
            t += passo
        return livres

    # ------------------------------------------------------------ escrita

    def agendar_ligacao(
        self,
        solicitacao_id: str,
        primeiro_nome_paciente: str,
        inicio: datetime,
        duracao: timedelta,
        email_profissional: str,
        emails_cuidadores: list[str],
        com_video: bool = True,
    ) -> Ligacao:
        convidados = [email_profissional, *[e for e in emails_cuidadores if e]]
        corpo = {
            "summary": f"Vilma · ligação com a equipe ({primeiro_nome_paciente}) #{solicitacao_id}",
            "description": (
                "Ligação agendada pela equipe de cuidados paliativos pelo Vilma.\n"
                "Se não puder participar, avise pelo chat para remarcarmos.\n"
                "Em caso de piora antes do horário, siga a orientação de intercorrências "
                "que a equipe deixou no chat."
            ),
            "start": {"dateTime": inicio.isoformat(), "timeZone": FUSO_NOME},
            "end": {"dateTime": (inicio + duracao).isoformat(), "timeZone": FUSO_NOME},
            "attendees": [{"email": e} for e in convidados],
            "guestsCanModify": False,
            "guestsCanInviteOthers": False,
            "visibility": "private",
            "reminders": {"useDefault": False, "overrides": [
                {"method": "email", "minutes": 120},
                {"method": "popup", "minutes": 15},
            ]},
            "extendedProperties": {"private": {"elo_solicitacao": solicitacao_id}},
        }
        if com_video:
            corpo["conferenceData"] = {"createRequest": {
                "requestId": uuid.uuid4().hex,
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }}
        ev = self.svc.events().insert(
            calendarId=self.cal, body=corpo, sendUpdates="all",
            conferenceDataVersion=1 if com_video else 0,
        ).execute()
        return self._para_ligacao(ev)

    def remarcar(self, evento_agenda_id: str, novo_inicio: datetime, duracao: timedelta) -> Ligacao:
        ev = self.svc.events().patch(
            calendarId=self.cal, eventId=evento_agenda_id, sendUpdates="all",
            body={
                "start": {"dateTime": novo_inicio.isoformat(), "timeZone": FUSO_NOME},
                "end": {"dateTime": (novo_inicio + duracao).isoformat(), "timeZone": FUSO_NOME},
            },
        ).execute()
        return self._para_ligacao(ev)

    def cancelar(self, evento_agenda_id: str) -> None:
        self.svc.events().delete(
            calendarId=self.cal, eventId=evento_agenda_id, sendUpdates="all"
        ).execute()

    @staticmethod
    def _para_ligacao(ev: dict) -> Ligacao:
        meet = next(
            (p["uri"] for p in ev.get("conferenceData", {}).get("entryPoints", [])
             if p.get("entryPointType") == "video"),
            ev.get("hangoutLink"),
        )
        return Ligacao(
            evento_agenda_id=ev["id"],
            inicio=datetime.fromisoformat(ev["start"]["dateTime"]),
            fim=datetime.fromisoformat(ev["end"]["dateTime"]),
            link_evento=ev.get("htmlLink", ""),
            link_chamada=meet,
            convidados=[a["email"] for a in ev.get("attendees", [])],
        )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--autorizar", action="store_true", help="faz o login OAuth e salva o token")
    if p.parse_args().autorizar:
        criar_servico()
        print(f"Autorizado. Token salvo em {TOKEN_PADRAO}.")
