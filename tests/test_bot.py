import time
from pathlib import Path

import pytest

from vilma.bot import Bot
from vilma.eventos import RegistroEventos
from vilma.pipefy import Cuidador, Paciente
from vilma.triagem import Triagem

PAC = Paciente("P1", {"Nome": "Helena Ficticia", "Prontuário": "TESTE-0001", "Status": "Ativo",
                      "Consentimento para compartilhar com cuidadores": "Paciente",
                      "Código de vínculo": "HX4K9P", "Medicamentos": "Morfina · 10 mg · 4/4h",
                      "Orientação para intercorrências": "Ligue para o plantão 0000-0000."})


class FakeTg:
    def __init__(self):
        self.enviadas = []

    def enviar(self, chat_id, texto, botoes=None):
        self.enviadas.append((str(chat_id), texto, botoes))
        return {}

    def responder_botao(self, *a): pass
    def remover_botoes(self, *a): pass
    def baixar(self, file_id): return b"img", "photos/x.jpg"

    def textos(self, chat):
        return [t for c, t, _ in self.enviadas if c == str(chat)]


class FakePf:
    def __init__(self):
        self.cuid = [Cuidador("C1", "Filho", None, None, True, ["P1"])]
        self.cards, self.movidos, self.campos, self.fases = {}, [], [], {}
        self.abertos, self.comentarios = [], []

    def paciente_por_codigo(self, cod): return PAC if cod.upper() == "HX4K9P" else None
    def paciente(self, rid): return PAC
    def cuidadores(self, pid=None): return [c for c in self.cuid if pid is None or pid in c.paciente_ids]

    def cuidador_por_chat(self, chat):
        return next((c for c in self.cuid if c.telegram_id == str(chat)), None)

    def vincular_cuidador(self, pac, nome, chat):
        for c in self.cuid:
            if c.nome.lower() == nome.lower() and not c.telegram_id:
                c.telegram_id = str(chat)
                return c
        c = Cuidador(f"C{len(self.cuid)+1}", nome, str(chat), None, True, ["P1"])
        self.cuid.append(c)
        return c

    def criar_card(self, titulo, valores, etiquetas=()):
        cid = f"K{len(self.cards)+1}"
        self.cards[cid] = {"titulo": titulo, "valores": valores, "etiquetas": list(etiquetas)}
        return cid

    def mover_card(self, cid, fase): self.movidos.append((cid, fase))
    def atualizar_campo(self, cid, rot, val): self.campos.append((cid, rot))
    def enviar_anexo(self, nome, dados, tipo): return f"orgs/1/uploads/{nome}"
    def cards_na_fase(self, fase): return self.fases.get(fase, [])
    def cards_abertos(self, pid): return list(self.abertos)
    def comentar(self, cid, texto): self.comentarios.append((cid, texto))


class FakeIa:
    def __init__(self, perguntas=("Desde que horas?",)):
        self.perguntas = list(perguntas)
        self.chamadas = []
        self.sugestao = None

    def sugerir_pedido(self, msgs, abertos):
        return self.sugestao

    def organizar(self, msgs, ctx, urg, anexos=0, ja_perguntou=False):
        self.chamadas.append((list(msgs), ja_perguntou))
        return Triagem([] if ja_perguntou else self.perguntas, "Família relata vômitos.", "Vômitos após o jantar",
                       "Sintoma", "Enfermagem", "")


def msg(chat, texto, mid=1, **extra):
    return {"update_id": mid, "message": {"message_id": mid, "chat": {"id": chat}, "text": texto, **extra}}


def botao(chat, dado, mid=99):
    return {"update_id": mid, "callback_query": {"id": "cb", "data": dado,
                                                 "message": {"message_id": mid, "chat": {"id": chat}}}}


@pytest.fixture
def bot(tmp_path: Path):
    b = Bot(FakeTg(), FakePf(), FakeIa(), RegistroEventos(":memory:"), tmp_path / "estado.json")
    return b


def depois(b, segundos=61):
    b.processar_vencidos(agora=time.time() + segundos)


def vincular(b, chat, nome):
    b.tratar(msg(chat, "/vincular hx4k9p"))
    b.tratar(msg(chat, nome))
    b.tratar(botao(chat, "termo:sim"))


def test_vinculo_reaproveita_cadastro_e_registra(bot):
    vincular(bot, 111, "Filho")
    assert bot.pf.cuid[0].telegram_id == "111"
    assert "vinculado(a)" in bot.tg.textos(111)[-1]
    assert bot.reg.eventos_do_paciente("TESTE-0001")[-1].tipo == "cuidador_vinculado"


def test_codigo_invalido(bot):
    bot.tratar(msg(5, "/vincular XXXX"))
    assert "Não encontrei" in bot.tg.textos(5)[-1]


def test_pedido_amarelo_com_pergunta_vira_card(bot):
    vincular(bot, 111, "Filho")
    vincular(bot, 222, "Filha")
    bot.tratar(msg(111, "A mãe vomitou duas vezes", 10))
    bot.tratar(botao(111, "urg:y"))
    bot.tratar(msg(111, "e não quer beber água", 12))
    assert not bot.ia.chamadas  # ainda dentro da janela de 60 s
    depois(bot)
    assert bot.ia.chamadas[0][0] == ["A mãe vomitou duas vezes", "e não quer beber água"]
    assert "Desde que horas?" in bot.tg.textos(111)[-1]
    assert not bot.pf.cards
    bot.tratar(msg(111, "Desde as 19h", 11))
    bot.tratar(msg(111, "e ela está sonolenta", 13))
    assert not bot.pf.cards
    depois(bot)
    card = bot.pf.cards["K1"]
    assert card["etiquetas"] == ["🟡 Hoje"]
    assert card["valores"]["Urgência informada pela família"] == "🟡 Hoje"
    assert "Desde as 19h" in card["valores"]["Mensagem original"]
    assert "e ela está sonolenta" in card["valores"]["Mensagem original"]
    assert len(bot.pf.cards) == 1
    assert bot.pf.movidos == [("K1", "Aguardando equipe")]
    assert bot.ia.chamadas[-1][1] is True  # segunda chamada não pergunta de novo
    assert "#S-0001" in bot.tg.textos(111)[-1]
    assert any("abriu o pedido #S-0001" in t for t in bot.tg.textos(222))


def test_vermelho_mostra_plano_da_equipe_sem_perguntas(bot):
    vincular(bot, 111, "Filho")
    bot.tratar(msg(111, "Ela está com muita falta de ar", 10))
    bot.tratar(botao(111, "urg:r"))
    textos = bot.tg.textos(111)
    assert any("Ligue para o plantão 0000-0000." in t for t in textos)
    assert bot.pf.cards["K1"]["etiquetas"] == ["🔴 Urgente"]
    assert all(ja for _, ja in bot.ia.chamadas)  # nenhuma pergunta no vermelho
    tipos = [e.tipo for e in bot.reg.eventos_do_paciente("TESTE-0001")]
    assert "alerta_urgente" in tipos


def test_foto_vai_como_anexo(bot):
    vincular(bot, 111, "Filho")
    bot.tratar({"update_id": 3, "message": {"message_id": 3, "chat": {"id": 111}, "caption": "mancha no braço",
                                            "photo": [{"file_id": "a"}, {"file_id": "b"}]}})
    bot.tratar(botao(111, "urg:g"))
    depois(bot)
    bot.tratar(msg(111, "apareceu hoje", 4))
    depois(bot)
    assert bot.pf.cards["K1"]["valores"]["Anexos"] == ["orgs/1/uploads/foto-3.jpg"]


def test_resposta_da_equipe_chega_a_todos_uma_vez(bot):
    vincular(bot, 111, "Filho")
    vincular(bot, 222, "Filha")
    bot.pf.fases["Respondido"] = [{"id": "K9", "title": "x", "campos": {
        "Resposta para a família": "Podem dar a ondansetrona.", "Paciente": ["P1"],
        "Código da solicitação": "S-0007 · Náusea", "Responsável definido": "Enfermagem"}}]
    assert bot.entregar_respostas() == 1
    assert bot.entregar_respostas() == 0
    for chat in (111, 222):
        assert any("Podem dar a ondansetrona." in t for t in bot.tg.textos(chat))
    assert ("K9", "Entregue aos cuidadores em") in bot.pf.campos


def test_cancelar_descarta_rascunho(bot):
    vincular(bot, 111, "Filho")
    bot.tratar(msg(111, "dúvida", 10))
    bot.tratar(msg(111, "/cancelar", 11))
    bot.tratar(botao(111, "urg:y"))
    assert not bot.pf.cards


def test_resposta_cita_codigo_sem_assunto(bot):
    vincular(bot, 111, "Filho")
    bot.pf.fases["Respondido"] = [{"id": "K9", "title": "x", "campos": {
        "Resposta para a família": "Ok.", "Paciente": ["P1"], "Código da solicitação": "S-0007 · Náusea"}}]
    bot.entregar_respostas()
    assert any("#S-0007" in t and "Náusea" not in t for t in bot.tg.textos(111))


def test_sem_resposta_as_perguntas_segue_em_10_min(bot):
    vincular(bot, 111, "Filho")
    bot.tratar(msg(111, "dúvida sobre a sonda", 10))
    bot.tratar(botao(111, "urg:g"))
    depois(bot)
    assert not bot.pf.cards
    depois(bot, 120)
    assert not bot.pf.cards
    depois(bot, 601)
    assert "K1" in bot.pf.cards


ABERTO = {"id": "K7", "sid": "S-0003", "assunto": "Vômitos após o jantar", "fase": "Respondido",
          "anexos": ["orgs/1/uploads/a.jpg"]}


def test_pedido_aberto_pergunta_e_mesmo_assunto_vira_comentario(bot):
    vincular(bot, 111, "Filho")
    vincular(bot, 222, "Filha")
    bot.pf.abertos = [ABERTO]
    bot.ia.sugestao = "K7"
    bot.tratar(msg(111, "ela vomitou de novo", 10))
    _, texto, botoes = bot.tg.enviadas[-1]
    assert "#S-0003" in texto and botoes[0][0][1] == "mesmo:K7" and botoes[-1][0][1] == "novo"
    bot.tratar(msg(111, "agora com sangue?", 11))  # chega antes de escolher: entra junto
    bot.tratar(botao(111, "mesmo:K7"))
    bot.tratar({"update_id": 12, "message": {"message_id": 12, "chat": {"id": 111}, "photo": [{"file_id": "f"}]}})
    assert not bot.pf.comentarios
    depois(bot)
    (cid, texto), = bot.pf.comentarios
    assert cid == "K7" and "ela vomitou de novo" in texto and "agora com sangue?" in texto
    assert ("K7", "Aguardando equipe") in bot.pf.movidos  # estava Respondido: volta para a equipe
    assert ("K7", "Anexos") in bot.pf.campos
    assert not bot.pf.cards  # nenhum card novo
    assert any("acrescentou informações ao pedido #S-0003" in t for t in bot.tg.textos(222))
    tipos = [(e.tipo, e.solicitacao_id) for e in bot.reg.eventos_do_paciente("TESTE-0001")]
    assert ("mensagem_familia", "S-0003") in tipos


def test_pedido_aberto_mas_assunto_novo(bot):
    vincular(bot, 111, "Filho")
    bot.pf.abertos = [dict(ABERTO, fase="Em atendimento")]
    bot.tratar(msg(111, "precisamos de receita nova", 10))
    bot.tratar(botao(111, "novo"))
    assert bot.tg.enviadas[-1][2] == [[("🔴 Agora", "urg:r"), ("🟡 Hoje", "urg:y"), ("🟢 Pode esperar", "urg:g")]]
    bot.tratar(botao(111, "urg:g"))
    depois(bot)
    depois(bot, 601)  # a IA perguntou e ninguém respondeu
    assert "K1" in bot.pf.cards and not bot.pf.comentarios


def test_complemento_nao_move_card_em_atendimento(bot):
    vincular(bot, 111, "Filho")
    bot.pf.abertos = [dict(ABERTO, fase="Em atendimento")]
    bot.tratar(msg(111, "obrigado", 10))
    bot.tratar(botao(111, "mesmo:K7"))
    depois(bot)
    assert bot.pf.comentarios and not bot.pf.movidos
