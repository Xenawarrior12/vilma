import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from vilma.agenda_google import AgendaGoogle
from vilma.eventos import Evento, RegistroEventos
from vilma.notificacoes import Notificador
from vilma.pipefy_sync import importar_card
from vilma.relatorio import FUSO, gerar_relatorio

PID = "TESTE-0001"
FICHA = {
    "nome": "Helena Ficticia Souza", "prontuario": PID, "data_nascimento": "1951-03-14",
    "diagnostico_principal": "Neoplasia de pancreas",
    "cuidadores": [
        {"nome": "Filho", "telegram_id": "1", "email": "filho@example.com", "ativo": True},
        {"nome": "Filha", "telegram_id": "2", "email": "filha@example.com", "ativo": True},
        {"nome": "Ex-cuidador", "telegram_id": "3", "ativo": False},
    ],
}


def t(dia, h, m=0):
    return datetime(2026, 12, dia, h, m, tzinfo=FUSO)


@pytest.fixture
def reg():
    r = RegistroEventos(":memory:")
    yield r
    r.fechar()


def ev(ts, tipo, ator="familia", nome="Filha", sid="S-1", conteudo="", **dados):
    return Evento(ts, PID, tipo, ator, nome, conteudo, sid, dados)


# ------------------------------------------------------------ auditoria

def test_eventos_nao_podem_ser_alterados_nem_apagados(reg):
    reg.registrar(ev(t(6, 20), "solicitacao_aberta", conteudo="dor"))
    with pytest.raises(sqlite3.IntegrityError):
        reg._con.execute("UPDATE eventos SET conteudo = 'outra coisa'")
    with pytest.raises(sqlite3.IntegrityError):
        reg._con.execute("DELETE FROM eventos")


def test_adulteracao_quebra_a_cadeia(reg):
    reg.registrar(ev(t(6, 20), "solicitacao_aberta", conteudo="dor"))
    reg.registrar(ev(t(6, 21), "mensagem_familia", conteudo="piorou"))
    assert reg.verificar_integridade()[0]
    reg._con.execute("DROP TRIGGER eventos_sem_update")  # simula acesso direto ao banco
    reg._con.execute("UPDATE eventos SET conteudo = 'melhorou' WHERE seq = 2")
    ok, msg = reg.verificar_integridade()
    assert not ok and "#2" in msg


def test_origem_id_evita_duplicidade(reg):
    card = {"id": "S-9", "phases_history": [
        {"phase": {"name": "Nova solicitação"}, "firstTimeIn": "2026-12-07T09:00:00Z"},
        {"phase": {"name": "Em atendimento"}, "firstTimeIn": "2026-12-07T09:10:00Z"}],
        "comments": [{"id": "c1", "created_at": "2026-12-07T09:11:00Z", "text": "ok",
                      "author": {"name": "Enf. Ana"}}]}
    assert importar_card(reg, card, PID) == 2
    assert importar_card(reg, card, PID) == 0


def test_tipo_desconhecido_e_rejeitado(reg):
    with pytest.raises(ValueError):
        reg.registrar(ev(t(6, 20), "diagnostico_ia"))


# ------------------------------------------------------------ relatório

def _cenario(reg):
    reg.registrar(ev(t(6, 10), "solicitacao_aberta", sid="S-0", conteudo="antiga"))
    reg.registrar(ev(t(6, 11), "solicitacao_resolvida", ator="equipe", nome="Enf. Ana", sid="S-0"))
    reg.registrar(ev(t(6, 20), "solicitacao_aberta", sid="S-1", conteudo="vômitos"))
    reg.registrar(ev(t(6, 20), "urgencia_informada", sid="S-1", urgencia="amarelo"))
    reg.registrar(ev(t(6, 20, 1), "resumo_ia", ator="ia", nome="Claude", sid="S-1",
                     conteudo="Relata vômitos", assunto="Vômitos"))
    reg.registrar(ev(t(6, 22), "solicitacao_aberta", sid="S-2", conteudo="sonda"))
    reg.registrar(ev(t(6, 22), "urgencia_informada", sid="S-2", urgencia="verde"))
    reg.registrar(ev(t(6, 22, 10), "urgencia_revisada", ator="equipe", nome="Dr. Marcos",
                     sid="S-2", urgencia="vermelho"))


def test_relatorio_sinaliza_atraso_e_divergencia(reg):
    _cenario(reg)
    md = gerar_relatorio(reg, FICHA, desde=t(6, 19), ate=t(7, 7), agora=t(7, 7))
    assert "#S-1" in md and "sem resposta há 11h00" in md  # 🟡 prazo 4h
    assert "(família: 🟢)" in md
    assert "divergência da família:** 1" in md
    assert "gerado por IA" in md
    assert "cadeia íntegra" in md


def test_relatorio_respeita_periodo(reg):
    _cenario(reg)
    md = gerar_relatorio(reg, FICHA, desde=t(6, 19), ate=t(7, 7), agora=t(7, 7))
    linha_do_tempo = md.split("## 6.")[1]
    assert "#S-0" not in linha_do_tempo
    assert "Resolvidas no período:** 0" in md


def test_relatorio_alerta_plano_de_cuidados_ausente(reg):
    md = gerar_relatorio(reg, FICHA, desde=t(6, 19), ate=t(7, 7), agora=t(7, 7))
    assert "Diretivas antecipadas de vontade:** ⚠️ não registradas" in md


# ------------------------------------------------------------ agenda e notificações

class FakeCalendar:
    def __init__(self, busy=()):
        self.inserido = None
        self.busy = busy

    def events(self):
        fake = self

        def insert(calendarId, body, sendUpdates, conferenceDataVersion):
            fake.inserido = SimpleNamespace(body=body, sendUpdates=sendUpdates,
                                            conf=conferenceDataVersion)
            return SimpleNamespace(execute=lambda: {
                "id": "evt1", "htmlLink": "https://calendar/evt1",
                "start": body["start"], "end": body["end"], "attendees": body["attendees"],
                "conferenceData": {"entryPoints": [
                    {"entryPointType": "video", "uri": "https://meet.google.com/abc"}]},
            })
        return SimpleNamespace(insert=insert)

    def freebusy(self):
        busy = self.busy
        return SimpleNamespace(query=lambda body: SimpleNamespace(execute=lambda: {
            "calendars": {"equipe": {"busy": [
                {"start": a.isoformat(), "end": b.isoformat()} for a, b in busy]}}}))


class FakeCanal:
    def __init__(self):
        self.enviadas = []

    def enviar(self, destino, texto):
        self.enviadas.append((destino, texto))


def test_evento_da_agenda_nao_expoe_dados_clinicos():
    cal = FakeCalendar()
    AgendaGoogle(cal, "agenda").agendar_ligacao(
        "S-1", "Helena", t(7, 10), timedelta(minutes=20), "dra@example.com", ["filho@example.com"])
    corpo = cal.inserido.body
    texto = corpo["summary"] + corpo["description"]
    assert "Neoplasia" not in texto and "Souza" not in texto
    assert cal.inserido.sendUpdates == "all" and cal.inserido.conf == 1
    assert corpo["visibility"] == "private"


def test_horarios_livres_respeita_ocupacao_e_expediente():
    cal = FakeCalendar(busy=[(t(7, 10), t(7, 11))])
    livres = AgendaGoogle(cal).horarios_livres(["equipe"], t(7, 7), t(7, 21))
    horas = {(x.hour, x.minute) for x in livres}
    assert (8, 0) in horas and (10, 0) not in horas and (10, 30) not in horas
    assert (19, 30) in horas and (20, 0) not in horas and (7, 30) not in horas


def test_agendar_ligacao_avisa_todos_os_cuidadores_ativos_e_audita(reg):
    canal = FakeCanal()
    n = Notificador(reg, canal, AgendaGoogle(FakeCalendar()))
    inicio = datetime.now(FUSO) + timedelta(days=1)
    lig = n.agendar_ligacao(FICHA, FICHA["cuidadores"], "S-1", inicio, "Dra. Exemplo", "dra@example.com")
    assert lig.link_chamada == "https://meet.google.com/abc"
    assert {d for d, _ in canal.enviadas} == {"1", "2"}
    tipos = [e.tipo for e in reg.eventos_do_paciente(PID)]
    assert tipos == ["ligacao_agendada", "mensagem_entregue"]
    md = gerar_relatorio(reg, FICHA, desde=datetime.now(FUSO) - timedelta(hours=1))
    assert "Ligações agendadas" in md and "meet.google.com/abc" in md


def test_falha_em_um_cuidador_nao_impede_os_demais(reg):
    class CanalInstavel(FakeCanal):
        def enviar(self, destino, texto):
            if destino == "1":
                raise ConnectionError
            super().enviar(destino, texto)

    canal = CanalInstavel()
    Notificador(reg, canal).entregar_resposta(PID, FICHA["cuidadores"], "S-1", "Pode dar.", "Enf. Ana")
    assert [d for d, _ in canal.enviadas] == ["2"]
    entrega = reg.eventos_do_paciente(PID)[-1]
    assert entrega.dados["destinatarios"] == 1 and entrega.dados["falhas"]


def test_status_em_linguagem_simples(reg):
    _cenario(reg)
    canal = FakeCanal()
    msg = Notificador(reg, canal).compartilhar_status(PID, FICHA["cuidadores"])
    assert "#S-1" in msg and "aguardando a equipe" in msg and "#S-0" not in msg
    assert reg.eventos_do_paciente(PID)[-1].tipo == "status_compartilhado"
