"""Bot da Vilma no Telegram (v1).

    .venv/bin/python -m vilma.bot

Fluxos:
- /vincular CÓDIGO → nome → termo → cuidador vinculado ao paciente
- mensagem (texto, foto, PDF) → urgência por botões → IA completa e resume → card no Pipefy
- mensagens em sequência viram um pedido só: o bot espera 60 s sem mensagem nova antes de agir
- se o paciente já tem pedido aberto, a família escolhe por botão se é o mesmo assunto (a IA só sugere);
  sendo o mesmo, vira comentário no card, que volta para "Aguardando equipe" se estava respondido
- 🔴 → orientação de intercorrências escrita pela equipe (texto fixo, sem IA) + card com etiqueta
- a cada 30 s: respostas e pedidos da equipe no Pipefy são entregues a todos os cuidadores
- /urgente, /status, /cancelar, /ajuda
"""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parents[1]
load_dotenv(RAIZ / ".env")

from .eventos import Evento, RegistroEventos, agora_utc  # noqa: E402
from .notificacoes import Notificador  # noqa: E402
from .pipefy import Cuidador, Paciente, Pipefy  # noqa: E402
from .telegram import Telegram  # noqa: E402
from .triagem import Triador  # noqa: E402

log = logging.getLogger("vilma")
ESTADO = RAIZ / "data" / "bot_estado.json"
BOT = "Bot Vilma"
JANELA = 60            # segundos sem mensagem nova para considerar que a família terminou de escrever
ESPERA_RESPOSTAS = 600  # sem resposta às perguntas da IA, o pedido segue para a equipe mesmo assim
VOLTAM_PARA_EQUIPE = ("Respondido", "Aguardando família")

URG = {"r": ("🔴 Urgente agora", "vermelho"), "y": ("🟡 Hoje", "amarelo"), "g": ("🟢 Pode esperar", "verde")}
ETIQUETA = {"r": "🔴 Urgente", "y": "🟡 Hoje", "g": "🟢 Pode esperar"}
BOTOES_URG = [[("🔴 Agora", "urg:r"), ("🟡 Hoje", "urg:y"), ("🟢 Pode esperar", "urg:g")]]

AJUDA = ("Como usar a Vilma:\n"
         "• Escreva sua dúvida ou pedido. Pode mandar fotos e PDF.\n"
         "• Escolha a urgência nos botões.\n"
         "• A resposta da equipe chega aqui, para todos os cuidadores.\n\n"
         "/urgente mostra a orientação da equipe para emergências\n"
         "/status mostra os pedidos em aberto\n"
         "/cancelar descarta um pedido que ainda não foi enviado\n\n"
         "A Vilma não é um serviço de emergência.")


def termo(nome_paciente: str) -> str:
    return (f"Antes de começar, um combinado:\n\n"
            f"• A Vilma é um canal para falar com a equipe de cuidados paliativos de {nome_paciente}. "
            f"Não é um serviço de emergência.\n"
            f"• Suas mensagens ficam registradas e são compartilhadas com a equipe e com os outros "
            f"cuidadores vinculados.\n"
            f"• Uma IA organiza os pedidos para a equipe. Ela não dá orientações: quem responde é sempre a equipe.\n\n"
            f"Você aceita?")


class Bot:
    def __init__(self, tg: Telegram, pipefy: Pipefy, triador: Triador, registro: RegistroEventos,
                 estado_path: Path = ESTADO):
        self.tg, self.pf, self.ia, self.reg = tg, pipefy, triador, registro
        self.estado_path = estado_path
        self.st = json.loads(estado_path.read_text(encoding="utf-8")) if estado_path.exists() else {}
        self.st.setdefault("offset", None)
        self.st.setdefault("chats", {})
        self.st.setdefault("seq", 0)
        self.st.setdefault("entregues", [])
        self.notif = Notificador(registro, _CanalTg(tg))

    # ------------------------------------------------------------ estado

    def salvar(self) -> None:
        self.estado_path.parent.mkdir(parents=True, exist_ok=True)
        self.estado_path.write_text(json.dumps(self.st, ensure_ascii=False, indent=1), encoding="utf-8")

    def chat(self, chat_id) -> dict:
        return self.st["chats"].setdefault(str(chat_id), {"etapa": "inicio"})

    def vinculo(self, chat_id) -> dict | None:
        c = self.chat(chat_id)
        if c.get("paciente_id"):
            return c
        cuid = self.pf.cuidador_por_chat(str(chat_id))
        if cuid and cuid.paciente_ids:
            pac = self.pf.paciente(cuid.paciente_ids[0])
            c.update(etapa="livre", paciente_id=pac.record_id, prontuario=pac.prontuario,
                     cuidador_id=cuid.record_id, nome=cuid.nome)
            return c
        return None

    def ev(self, pront: str, tipo: str, ator: str, nome: str, conteudo: str = "", sid: str | None = None,
           **dados) -> None:
        self.reg.registrar(Evento(agora_utc(), pront, tipo, ator, nome, conteudo, sid, dados))

    def cuidadores(self, paciente_id: str) -> list[dict]:
        return [c.como_dict() for c in self.pf.cuidadores(paciente_id)]

    # ------------------------------------------------------------ entrada

    def tratar(self, upd: dict) -> None:
        if "callback_query" in upd:
            return self._botao(upd["callback_query"])
        msg = upd.get("message")
        if not msg:
            return
        chat_id = msg["chat"]["id"]
        texto = (msg.get("text") or msg.get("caption") or "").strip()
        c = self.chat(chat_id)

        if texto.startswith("/start") or texto.startswith("/ajuda"):
            if self.vinculo(chat_id):
                return self.tg.enviar(chat_id, AJUDA)
            return self.tg.enviar(chat_id, "Olá! Eu sou a Vilma, o canal entre a família e a equipe de cuidados "
                                           "paliativos.\n\nPara começar, envie /vincular seguido do código que a equipe "
                                           "passou. Exemplo: /vincular HX4K9P")
        if texto.startswith("/vincular"):
            partes = texto.split()
            if len(partes) < 2:
                return self.tg.enviar(chat_id, "Envie o código junto. Exemplo: /vincular HX4K9P")
            pac = self.pf.paciente_por_codigo(partes[1])
            if not pac or not pac.ativo:
                return self.tg.enviar(chat_id, "Não encontrei um paciente ativo com esse código. Confira com a equipe.")
            if not pac.consentimento_ok:
                return self.tg.enviar(chat_id, "O cadastro ainda não está liberado para cuidadores. Fale com a equipe.")
            c.clear()
            c.update(etapa="vincular_nome", paciente_id=pac.record_id, prontuario=pac.prontuario,
                     paciente_nome=pac.primeiro_nome)
            return self.tg.enviar(chat_id, f"Encontrei o cadastro de {pac.primeiro_nome}. Qual é o seu nome?")

        if c.get("etapa") == "vincular_nome" and texto:
            c.update(etapa="vincular_termo", nome=texto[:80])
            return self.tg.enviar(chat_id, termo(c["paciente_nome"]), [[("Aceito", "termo:sim"), ("Não aceito", "termo:nao")]])

        v = self.vinculo(chat_id)
        if not v or v.get("etapa", "").startswith("vincular"):
            return self.tg.enviar(chat_id, "Para começar, envie /vincular e o código que a equipe passou.")

        if texto.startswith("/urgente"):
            return self._mostrar_crise(chat_id, v)
        if texto.startswith("/status"):
            self.notif.compartilhar_status(v["prontuario"], [d for d in self.cuidadores(v["paciente_id"])
                                                             if d["telegram_id"] == str(chat_id)], pedido_por=v["nome"])
            return
        if texto.startswith("/cancelar"):
            had = v.pop("rascunho", None) or v.pop("pendente", None)
            if v.get("etapa") == "complemento":
                return self.tg.enviar(chat_id, "As mensagens já estão sendo juntadas ao pedido. "
                                               "Se algo saiu errado, escreva aqui que a equipe verá.")
            v["etapa"] = "livre"
            return self.tg.enviar(chat_id, "Pedido descartado." if had else "Não há pedido em andamento.")

        anexo = _anexo(msg)
        if not texto and not anexo:
            return
        etapa = v.get("etapa", "livre")
        agora = time.time()

        # Pedido ainda sendo montado: tudo entra no mesmo rascunho.
        if etapa in ("aguardando_urgencia", "aguardando_ia", "aguardando_respostas"):
            r = v["rascunho"]
            _juntar(r, texto, anexo)
            if etapa == "aguardando_respostas" and texto:
                self.ev(v["prontuario"], "mensagem_familia", "familia", v["nome"], texto, r["sid"])
            if etapa != "aguardando_urgencia":
                r["ultimo"] = agora  # reinicia a janela de 60 s
            return
        if etapa in ("escolhendo_assunto", "complemento"):
            p = v["pendente"]
            _juntar(p, texto, anexo)
            if etapa == "complemento":
                p["ultimo"] = agora
            return

        # Mensagem nova: se já existe pedido aberto para o paciente, a família diz se é o mesmo assunto.
        lote = {"mensagens": [texto] if texto else [], "anexos": [anexo] if anexo else [], "ultimo": agora}
        abertos = self.pf.cards_abertos(v["paciente_id"])
        if not abertos:
            return self._novo_rascunho(chat_id, v, lote)
        abertos = abertos[:3]
        sugestao = self.ia.sugerir_pedido(lote["mensagens"] or ["(foto ou documento sem texto)"], abertos)
        if sugestao and sugestao != "novo":
            abertos.sort(key=lambda a: a["id"] != sugestao)
        v["pendente"] = lote
        v["etapa"] = "escolhendo_assunto"
        v["abertos"] = {a["id"]: a for a in abertos}
        if sugestao == "novo":
            intro = "Parece ser um assunto novo, mas confirme:"
        elif sugestao:
            a = abertos[0]
            intro = f"Parece ser sobre o pedido #{a['sid']} ({a['assunto']}). Confirme:"
        else:
            intro = "Isso é sobre um pedido que já está aberto?"
        botoes = [[(f"#{a['sid']} · {a['assunto']}"[:60], f"mesmo:{a['id']}")] for a in abertos]
        botoes.append([("É um assunto novo", "novo")])
        self.tg.enviar(chat_id, intro, botoes)

    def _novo_rascunho(self, chat_id, v: dict, lote: dict) -> None:
        self.st["seq"] += 1
        v["rascunho"] = {"sid": f"S-{self.st['seq']:04d}", "mensagens": lote["mensagens"],
                         "anexos": lote["anexos"], "aberto_em": agora_utc().isoformat(), "ultimo": lote["ultimo"]}
        v["etapa"] = "aguardando_urgencia"
        self.tg.enviar(chat_id, "Recebido. Qual a urgência?", BOTOES_URG)

    def _botao(self, cb: dict) -> None:
        chat_id = cb["message"]["chat"]["id"]
        self.tg.responder_botao(cb["id"])
        self.tg.remover_botoes(chat_id, cb["message"]["message_id"])
        dado = cb.get("data", "")
        c = self.chat(chat_id)

        if dado.startswith("termo:") and c.get("etapa") == "vincular_termo":
            if dado == "termo:nao":
                c.clear()
                c["etapa"] = "inicio"
                return self.tg.enviar(chat_id, "Tudo bem. Se mudar de ideia, envie /vincular e o código de novo.")
            pac = self.pf.paciente(c["paciente_id"])
            cuid = self.pf.vincular_cuidador(pac, c["nome"], str(chat_id))
            c.update(etapa="livre", cuidador_id=cuid.record_id)
            self.ev(pac.prontuario, "cuidador_vinculado", "familia", cuid.nome, cuidador=cuid.nome)
            return self.tg.enviar(chat_id, f"Pronto, {cuid.nome.split()[0]}! Você está vinculado(a) ao cuidado de "
                                           f"{pac.primeiro_nome}.\n\n{AJUDA}")

        v = self.vinculo(chat_id)
        if v and v.get("etapa") == "escolhendo_assunto" and (dado == "novo" or dado.startswith("mesmo:")):
            lote = v.pop("pendente")
            abertos = v.pop("abertos", {})
            if dado == "novo" or dado.split(":", 1)[1] not in abertos:
                return self._novo_rascunho(chat_id, v, lote)
            alvo = abertos[dado.split(":", 1)[1]]
            lote["ultimo"] = time.time()
            v.update(etapa="complemento", pendente=lote, alvo=alvo)
            return self.tg.enviar(chat_id, f"Certo, vou juntar ao pedido #{alvo['sid']}. Se quiser, mande mais "
                                           f"detalhes agora. Em 1 minuto envio tudo para a equipe.")

        if not (dado.startswith("urg:") and v and v.get("etapa") == "aguardando_urgencia"):
            return
        k = dado.split(":")[1]
        r = v["rascunho"]
        r["urgencia"] = k
        pront, sid = v["prontuario"], r["sid"]
        self.ev(pront, "solicitacao_aberta", "familia", v["nome"], " / ".join(r["mensagens"]), sid, origem="familia")
        self.ev(pront, "urgencia_informada", "familia", v["nome"], "", sid, urgencia=URG[k][1])
        for a in r["anexos"]:
            self.ev(pront, "anexo_recebido", "familia", v["nome"], "", sid, arquivo=a["nome"])
        self.tg.enviar(chat_id, f"Urgência: {URG[k][0]}")

        if k == "r":
            self._mostrar_crise(chat_id, v)
            self.ev(pront, "alerta_urgente", "sistema", BOT, "Orientação de intercorrências exibida; card com etiqueta 🔴.", sid)
            return self._finalizar(chat_id, v, segunda=True)

        # 🟡/🟢: espera a família parar de escrever (60 s) antes de a IA organizar.
        v["etapa"] = "aguardando_ia"
        r["ultimo"] = max(r.get("ultimo") or 0, time.time() - 50)  # dá ao menos ~10 s para completar
        self.tg.enviar(chat_id, "Se quiser acrescentar algo, pode mandar agora. Em instantes organizo o pedido.")

    # ------------------------------------------------------------ janela de 60 s

    def processar_vencidos(self, agora: float | None = None) -> None:
        """Age nos chats em que a família parou de escrever há JANELA segundos."""
        agora = agora or time.time()
        for chat_id, v in list(self.st["chats"].items()):
            etapa = v.get("etapa")
            obj = v.get("pendente") if etapa == "complemento" else v.get("rascunho")
            if etapa not in ("aguardando_ia", "aguardando_respostas", "complemento") or not obj:
                continue
            if agora - (obj.get("ultimo") or agora) < JANELA:
                continue
            try:
                if etapa == "aguardando_ia":
                    self._organizar(chat_id, v)
                elif etapa == "aguardando_respostas":
                    self._finalizar(chat_id, v, segunda=True)
                else:
                    self._complementar(chat_id, v)
            except Exception:
                log.exception("erro processando chat %s (%s)", chat_id, etapa)
                obj["ultimo"] = agora  # tenta de novo na próxima janela
            self.salvar()

    def _organizar(self, chat_id, v: dict) -> None:
        r = v["rascunho"]
        k, sid, pront = r["urgencia"], r["sid"], v["prontuario"]
        pac = self.pf.paciente(v["paciente_id"])
        tri = self.ia.organizar(r["mensagens"] or ["(apenas anexos)"], pac.contexto(), URG[k][0], len(r["anexos"]))
        if not tri.perguntas:
            return self._finalizar(chat_id, v, segunda=False, tri=tri)
        v["etapa"] = "aguardando_respostas"
        # sem resposta, o pedido segue sozinho depois de ESPERA_RESPOSTAS
        r["ultimo"] = time.time() + ESPERA_RESPOSTAS - JANELA
        self.ev(pront, "pergunta_ia", "ia", "Claude", " ".join(tri.perguntas), sid)
        self.tg.enviar(chat_id, "Para a equipe entender melhor:\n" + "\n".join(f"• {p}" for p in tri.perguntas)
                       + f"\n\nSe não puder responder agora, tudo bem: em {ESPERA_RESPOSTAS // 60} minutos "
                         f"envio o pedido assim mesmo.")

    def _complementar(self, chat_id, v: dict) -> None:
        """Junta as mensagens a um pedido já aberto: comentário no card, anexos e, se preciso, volta da fase."""
        lote, alvo, pront = v["pendente"], v["alvo"], v["prontuario"]
        sid = alvo["sid"]
        if lote["mensagens"]:
            self.pf.comentar(alvo["id"], f"Mensagem da família ({v['nome']}):\n" + "\n".join(lote["mensagens"]))
            for m in lote["mensagens"]:
                self.ev(pront, "mensagem_familia", "familia", v["nome"], m, sid)
        novos = []
        for a in lote["anexos"]:
            try:
                dados, _ = self.tg.baixar(a["file_id"])
                novos.append(self.pf.enviar_anexo(a["nome"], dados, a["tipo"]))
                self.ev(pront, "anexo_recebido", "familia", v["nome"], "", sid, arquivo=a["nome"])
            except Exception as e:
                log.warning("anexo %s não enviado: %s", a["nome"], e)
        if novos:
            self.pf.atualizar_campo(alvo["id"], "Anexos", alvo.get("anexos", []) + novos)
        if alvo["fase"] in VOLTAM_PARA_EQUIPE:
            self.pf.mover_card(alvo["id"], "Aguardando equipe")
            self.ev(pront, "fase_alterada", "sistema", BOT, "Família complementou o pedido.", sid,
                    de=alvo["fase"], para="Aguardando equipe", card_id=alvo["id"])
        for chave in ("pendente", "alvo"):
            v.pop(chave, None)
        v["etapa"] = "livre"
        self.tg.enviar(chat_id, f"Pronto. Juntei ao pedido #{sid} e avisei a equipe.")
        outros = [d for d in self.cuidadores(v["paciente_id"]) if d["telegram_id"] and d["telegram_id"] != str(chat_id)]
        if outros:
            self.notif._enviar_a_todos(pront, outros, f"{v['nome']} acrescentou informações ao pedido #{sid}.",
                                       sid, "aviso_complemento")

    # ------------------------------------------------------------ ações

    def _mostrar_crise(self, chat_id, v: dict) -> None:
        pac = self.pf.paciente(v["paciente_id"])
        orient = pac.orientacao_intercorrencias or ("Em caso de emergência, ligue 192 (SAMU). "
                                                   "Depois avise a equipe por aqui.")
        self.tg.enviar(chat_id, f"Orientação da equipe para {pac.primeiro_nome}:\n\n{orient}")

    def _finalizar(self, chat_id, v: dict, segunda: bool, tri=None) -> None:
        r = v["rascunho"]
        k, sid, pront = r["urgencia"], r["sid"], v["prontuario"]
        pac = self.pf.paciente(v["paciente_id"])
        if tri is None:
            tri = self.ia.organizar(r["mensagens"] or ["(apenas anexos)"], pac.contexto(), URG[k][0],
                                    len(r["anexos"]), ja_perguntou=True)
        if tri.ok:
            self.ev(pront, "resumo_ia", "ia", "Claude", tri.resumo, sid, assunto=tri.assunto)
            self.ev(pront, "responsavel_sugerido", "ia", "Claude", "", sid, responsavel=tri.responsavel_sugerido)

        caminhos = []
        for a in r["anexos"]:
            try:
                dados, cam = self.tg.baixar(a["file_id"])
                caminhos.append(self.pf.enviar_anexo(a["nome"], dados, a["tipo"]))
            except Exception as e:  # o pedido segue mesmo sem o anexo
                log.warning("anexo %s não enviado: %s", a["nome"], e)
                r["mensagens"].append(f"(anexo {a['nome']} não pôde ser enviado ao Pipefy)")

        resumo = tri.resumo + (f"\n\n⚠️ Atenção para a equipe: {tri.atencao_equipe}" if tri.atencao_equipe else "")
        if not tri.ok:
            resumo += f"\n\n(IA indisponível: {tri.erro})"
        valores = {
            "Código da solicitação": f"{sid} · {tri.assunto}",  # o Pipefy usa este campo como título do card
            "Paciente": [v["paciente_id"]],
            "Cuidador solicitante": [v["cuidador_id"]] if v.get("cuidador_id") else None,
            "Origem": "Família",
            "Tipo sugerido": tri.tipo,
            "Mensagem original": "\n".join(f"{v['nome']}: {m}" for m in r["mensagens"]),
            "Resumo da IA": resumo,
            "Contexto da ficha": pac.contexto(),
            "Anexos": caminhos or None,
            "Urgência informada pela família": URG[k][0],
            "Responsável sugerido (IA)": tri.responsavel_sugerido,
        }
        card_id = self.pf.criar_card(f"#{sid} · {tri.assunto}", valores, [ETIQUETA[k]])
        self.pf.mover_card(card_id, "Aguardando equipe")
        self.ev(pront, "fase_alterada", "sistema", BOT, "", sid, de="Nova solicitação", para="Aguardando equipe",
                card_id=card_id)
        self.st.setdefault("cards", {})[card_id] = {"sid": sid, "paciente_id": v["paciente_id"], "prontuario": pront}

        v.pop("rascunho", None)
        v["etapa"] = "livre"
        self.tg.enviar(chat_id, f"Pronto. O pedido #{sid} foi enviado à equipe. "
                                f"A resposta chega aqui para todos os cuidadores.")
        outros = [d for d in self.cuidadores(v["paciente_id"]) if d["telegram_id"] and d["telegram_id"] != str(chat_id)]
        if outros:
            self.notif._enviar_a_todos(pront, outros, f"{v['nome']} abriu o pedido #{sid}: {tri.assunto} ({URG[k][0]}).",
                                       sid, "aviso_novo_pedido")

    # ------------------------------------------------------------ respostas da equipe

    def entregar_respostas(self) -> int:
        enviados = 0
        for fase, campo, prefixo in (("Respondido", "Resposta para a família", "resposta"),
                                     ("Aguardando família", "Pedido da equipe à família", "pedido")):
            for card in self.pf.cards_na_fase(fase):
                texto = (card["campos"].get(campo) or "").strip()
                if not texto:
                    continue
                chave = f"{card['id']}:{fase}:{hashlib.sha1(texto.encode()).hexdigest()[:12]}"
                if chave in self.st["entregues"]:
                    continue
                pacs = card["campos"].get("Paciente") or []
                pac_id = str((pacs if isinstance(pacs, list) else [pacs])[0]) if pacs else None
                if not pac_id:
                    continue
                pac = self.pf.paciente(pac_id)
                sid = (card["campos"].get("Código da solicitação") or card["id"]).split(" · ")[0]
                quem = card["campos"].get("Responsável definido") or "equipe"
                cuid = self.cuidadores(pac_id)
                tipo_ev = "resposta_equipe" if prefixo == "resposta" else "solicitacao_equipe"
                self.ev(pac.prontuario, tipo_ev, "equipe", f"Equipe ({quem})", texto, sid)
                if prefixo == "resposta":
                    self.notif.entregar_resposta(pac.prontuario, cuid, sid, texto, quem)
                    try:
                        self.pf.atualizar_campo(card["id"], "Entregue aos cuidadores em",
                                                datetime.now(timezone.utc).isoformat())
                    except Exception as e:
                        log.warning("não marquei a entrega no card %s: %s", card["id"], e)
                else:
                    self.notif._enviar_a_todos(pac.prontuario, cuid,
                                               f"A equipe pede, sobre o pedido #{sid}:\n\n{texto}\n\nResponda aqui mesmo.",
                                               sid, "pedido_equipe")
                self.st["entregues"].append(chave)
                enviados += 1
        if enviados:
            self.salvar()
        return enviados

    # ------------------------------------------------------------ laço

    def rodar(self) -> None:
        me = self.tg.me()
        log.info("Bot @%s no ar. Ctrl+C para parar.", me["username"])
        ultimo = 0.0
        while True:
            try:
                for upd in self.tg.atualizacoes(self.st["offset"], espera=5):
                    self.st["offset"] = upd["update_id"] + 1
                    try:
                        self.tratar(upd)
                    except Exception:
                        log.exception("erro tratando atualização %s", upd.get("update_id"))
                        _avisar_erro(self.tg, upd)
                    self.salvar()
                self.processar_vencidos()
                if time.time() - ultimo > 30:
                    ultimo = time.time()
                    try:
                        n = self.entregar_respostas()
                        if n:
                            log.info("%s mensagem(ns) da equipe entregue(s)", n)
                    except Exception:
                        log.exception("erro ao entregar respostas")
            except KeyboardInterrupt:
                raise
            except Exception:
                log.exception("erro no laço; tentando de novo em 5 s")
                time.sleep(5)


class _CanalTg:
    def __init__(self, tg: Telegram):
        self.tg = tg

    def enviar(self, destino: str, texto: str) -> None:
        self.tg.enviar(destino, texto)


def _juntar(alvo: dict, texto: str, anexo: dict | None) -> None:
    if texto:
        alvo["mensagens"].append(texto)
    if anexo:
        alvo["anexos"].append(anexo)


def _anexo(msg: dict) -> dict | None:
    if msg.get("photo"):
        foto = msg["photo"][-1]
        return {"file_id": foto["file_id"], "nome": f"foto-{msg['message_id']}.jpg", "tipo": "image/jpeg"}
    doc = msg.get("document")
    if doc:
        nome = doc.get("file_name") or f"arquivo-{msg['message_id']}"
        return {"file_id": doc["file_id"], "nome": nome,
                "tipo": doc.get("mime_type") or mimetypes.guess_type(nome)[0] or "application/octet-stream"}
    return None


def _avisar_erro(tg: Telegram, upd: dict) -> None:
    chat = (upd.get("message") or upd.get("callback_query", {}).get("message") or {}).get("chat", {}).get("id")
    if chat:
        try:
            tg.enviar(chat, "Tive um problema para processar isso. Tente de novo em instantes. "
                            "Se for urgente, use /urgente para ver a orientação da equipe.")
        except Exception:
            pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    bot = Bot(Telegram(), Pipefy(), Triador(), RegistroEventos(RAIZ / "data" / "eventos.db"))
    try:
        bot.rodar()
    except KeyboardInterrupt:
        bot.salvar()
        log.info("Bot parado.")


if __name__ == "__main__":
    main()
