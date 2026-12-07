"""Cliente do Pipefy usado pelo bot (lê os IDs de config/pipefy_ids.json)."""

from __future__ import annotations

import json
import re
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests

URL = "https://api.pipefy.com/graphql"
IDS_PADRAO = Path(__file__).resolve().parents[1] / "config" / "pipefy_ids.json"


class ErroPipefy(RuntimeError):
    pass


@dataclass
class Paciente:
    record_id: str
    campos: dict  # rótulo -> valor (texto ou lista)

    @property
    def nome(self) -> str:
        return self.campos.get("Nome", "")

    @property
    def primeiro_nome(self) -> str:
        return self.nome.split()[0] if self.nome else ""

    @property
    def prontuario(self) -> str:
        return self.campos.get("Prontuário", self.record_id)

    @property
    def ativo(self) -> bool:
        return self.campos.get("Status") == "Ativo"

    @property
    def consentimento_ok(self) -> bool:
        return self.campos.get("Consentimento para compartilhar com cuidadores") in ("Paciente", "Responsável legal")

    @property
    def orientacao_intercorrencias(self) -> str:
        return self.campos.get("Orientação para intercorrências", "")

    def contexto(self) -> str:
        """Resumo da ficha para o card e para a IA (sem diagnóstico detalhado)."""
        partes = []
        if self.campos.get("Medicamentos"):
            partes.append("Medicamentos: " + "; ".join(
                l.strip() for l in self.campos["Medicamentos"].splitlines() if l.strip()))
        disp = self.campos.get("Dispositivos")
        if disp:
            partes.append("Dispositivos: " + (", ".join(disp) if isinstance(disp, list) else str(disp)))
        if self.campos.get("Sintomas e cuidados"):
            s = self.campos["Sintomas e cuidados"]
            partes.append("Sintomas acompanhados: " + (", ".join(s) if isinstance(s, list) else str(s)))
        return "\n".join(partes)


@dataclass
class Cuidador:
    record_id: str
    nome: str
    telegram_id: str | None
    email: str | None
    ativo: bool
    paciente_ids: list[str] = field(default_factory=list)

    def como_dict(self) -> dict:
        return {"nome": self.nome, "telegram_id": self.telegram_id, "email": self.email, "ativo": self.ativo}


def _valor(f: dict):
    arr = f.get("array_value")
    if arr:
        return arr
    v = f.get("value")
    if isinstance(v, str) and v.startswith("[") and v.endswith("]"):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v
    return v


class Pipefy:
    def __init__(self, token: str | None = None, ids_path: Path = IDS_PADRAO):
        self.token = token or os.environ["PIPEFY_API_TOKEN"]
        self.ids = json.loads(Path(ids_path).read_text(encoding="utf-8"))
        self.org_id = os.environ.get("PIPEFY_ORG_ID", "")

    # ------------------------------------------------------------ base

    def gql(self, query: str, variables: dict | None = None) -> dict:
        r = requests.post(URL, json={"query": query, "variables": variables or {}},
                          headers={"Authorization": f"Bearer {self.token}"}, timeout=60)
        r.raise_for_status()
        corpo = r.json()
        if corpo.get("errors"):
            raise ErroPipefy(json.dumps(corpo["errors"], ensure_ascii=False))
        return corpo["data"]

    def _tab(self, nome: str) -> tuple[str, dict]:
        t = self.ids["tabelas"][nome]
        return t["id"], t["campos"]

    def _registros(self, tabela: str) -> list[tuple[str, str, dict]]:
        """(id, título, {rótulo: valor}) de todos os registros da tabela."""
        tid, campos = self._tab(tabela)
        por_id = {v: k for k, v in campos.items()}
        saida, depois = [], None
        while True:
            d = self.gql("""query($t: ID!, $a: String){ table_records(table_id:$t, first:50, after:$a){
                pageInfo{ hasNextPage endCursor }
                edges{ node{ id title record_fields{ field{ id } value array_value } } } } }""",
                         {"t": tid, "a": depois})["table_records"]
            for e in d["edges"]:
                n = e["node"]
                vals = {por_id.get(f["field"]["id"], f["field"]["id"]): _valor(f) for f in n["record_fields"]}
                saida.append((n["id"], n["title"], vals))
            if not d["pageInfo"]["hasNextPage"]:
                return saida
            depois = d["pageInfo"]["endCursor"]

    # ------------------------------------------------------------ pacientes e cuidadores

    def paciente_por_codigo(self, codigo: str) -> Paciente | None:
        codigo = codigo.strip().upper()
        for rid, _, vals in self._registros("Pacientes"):
            if str(vals.get("Código de vínculo", "")).strip().upper() == codigo:
                return Paciente(rid, vals)
        return None

    def paciente(self, record_id: str) -> Paciente:
        for rid, _, vals in self._registros("Pacientes"):
            if rid == str(record_id):
                return Paciente(rid, vals)
        raise ErroPipefy(f"paciente {record_id} não encontrado")

    def cuidadores(self, paciente_id: str | None = None) -> list[Cuidador]:
        saida = []
        for rid, titulo, vals in self._registros("Cuidadores"):
            pacs = vals.get("Paciente") or []
            pacs = [str(p) for p in (pacs if isinstance(pacs, list) else [pacs])]
            c = Cuidador(rid, vals.get("Nome") or titulo, vals.get("Telegram chat_id") or None,
                         vals.get("E-mail") or None, vals.get("Ativo") == "Sim", pacs)
            if paciente_id is None or str(paciente_id) in pacs:
                saida.append(c)
        return saida

    def cuidador_por_chat(self, chat_id: str) -> Cuidador | None:
        for c in self.cuidadores():
            if c.telegram_id == str(chat_id) and c.ativo:
                return c
        return None

    def vincular_cuidador(self, paciente: Paciente, nome: str, chat_id: str) -> Cuidador:
        """Reaproveita o cadastro com o mesmo nome (sem Telegram) ou cria um novo."""
        tid, campos = self._tab("Cuidadores")
        agora = datetime.now(timezone.utc)
        for c in self.cuidadores(paciente.record_id):
            if c.nome.strip().lower() == nome.strip().lower() and not c.telegram_id:
                for rot, val in (("Telegram chat_id", str(chat_id)), ("Ativo", "Sim"),
                                 ("Data do vínculo", agora.date().isoformat()),
                                 ("Termo aceito em", agora.isoformat())):
                    self.gql("""mutation($i: SetTableRecordFieldValueInput!){
                        setTableRecordFieldValue(input:$i){ table_record{ id } } }""",
                             {"i": {"table_record_id": c.record_id, "field_id": campos[rot], "value": val}})
                c.telegram_id, c.ativo = str(chat_id), True
                return c
        valores = {"Nome": nome, "Paciente": [paciente.record_id], "Telegram chat_id": str(chat_id),
                   "Ativo": "Sim", "Data do vínculo": agora.date().isoformat(), "Termo aceito em": agora.isoformat()}
        rid = self.gql("""mutation($i: CreateTableRecordInput!){ createTableRecord(input:$i){ table_record{ id } } }""",
                       {"i": {"table_id": tid, "title": nome,
                              "fields_attributes": [{"field_id": campos[k], "field_value": v} for k, v in valores.items()]}}
                       )["createTableRecord"]["table_record"]["id"]
        return Cuidador(rid, nome, str(chat_id), None, True, [paciente.record_id])

    # ------------------------------------------------------------ cards

    def criar_card(self, titulo: str, valores: dict, etiquetas: list[str] = ()) -> str:
        campos = self.ids["pipe"]["campos"]
        attrs = [{"field_id": campos[k], "field_value": v} for k, v in valores.items() if v not in (None, "", [])]
        label_ids = [self.ids["pipe"]["etiquetas"][e] for e in etiquetas if e in self.ids["pipe"]["etiquetas"]]
        return self.gql("""mutation($i: CreateCardInput!){ createCard(input:$i){ card{ id } } }""",
                        {"i": {"pipe_id": self.ids["pipe"]["id"], "title": titulo,
                               "fields_attributes": attrs, "label_ids": label_ids}})["createCard"]["card"]["id"]

    def mover_card(self, card_id: str, fase: str) -> None:
        self.gql("""mutation($i: MoveCardToPhaseInput!){ moveCardToPhase(input:$i){ card{ id } } }""",
                 {"i": {"card_id": card_id, "destination_phase_id": self.ids["pipe"]["fases"][fase]}})

    def atualizar_campo(self, card_id: str, rotulo: str, valor) -> None:
        self.gql("""mutation($i: UpdateCardFieldInput!){ updateCardField(input:$i){ success } }""",
                 {"i": {"card_id": card_id, "field_id": self.ids["pipe"]["campos"][rotulo], "new_value": valor}})

    def cards_na_fase(self, fase: str) -> list[dict]:
        """[{id, title, campos:{rótulo: valor}}] dos cards de uma fase."""
        por_id = {v: k for k, v in self.ids["pipe"]["campos"].items()}
        d = self.gql("""query($id: ID!){ phase(id:$id){ cards(first:50){ edges{ node{
                id title fields{ field{ id } value array_value } } } } } }""",
                     {"id": self.ids["pipe"]["fases"][fase]})["phase"]["cards"]["edges"]
        return [{"id": e["node"]["id"], "title": e["node"]["title"],
                 "campos": {por_id.get(f["field"]["id"], f["field"]["id"]): _valor(f) for f in e["node"]["fields"]}}
                for e in d]

    def enviar_anexo(self, nome_arquivo: str, conteudo: bytes, content_type: str) -> str:
        """Sobe um arquivo para o Pipefy e devolve o caminho a usar no campo de anexo."""
        url = self.gql("""mutation($i: CreatePresignedUrlInput!){ createPresignedUrl(input:$i){ url } }""",
                       {"i": {"organizationId": self.org_id, "fileName": nome_arquivo}})["createPresignedUrl"]["url"]
        r = requests.put(url, data=conteudo, headers={"Content-Type": content_type}, timeout=120)
        r.raise_for_status()
        # o campo espera o caminho do objeto, sem domínio e sem query string
        caminho = url.split("?")[0].split(".amazonaws.com/", 1)[-1]
        return caminho

    # ------------------------------------------------------------ pedidos em aberto

    def cards_abertos(self, paciente_id: str, fase_final: str = "Resolvido") -> list[dict]:
        """Pedidos do paciente que ainda não foram resolvidos, do mais recente ao mais antigo.
        [{id, sid, assunto, fase, anexos:[caminho]}]"""
        por_id = {v: k for k, v in self.ids["pipe"]["campos"].items()}
        fases = self.gql("""query($id: ID!){ pipe(id:$id){ phases{ name cards(first:50){ edges{ node{
                id fields{ field{ id } value array_value } } } } } } }""",
                         {"id": self.ids["pipe"]["id"]})["pipe"]["phases"]
        saida = []
        for f in fases:
            if f["name"] == fase_final:
                continue
            for e in f["cards"]["edges"]:
                campos = {por_id.get(x["field"]["id"], x["field"]["id"]): _valor(x) for x in e["node"]["fields"]}
                pacs = campos.get("Paciente") or []
                pacs = [str(p) for p in (pacs if isinstance(pacs, list) else [pacs])]
                if str(paciente_id) not in pacs:
                    continue
                cod = str(campos.get("Código da solicitação") or e["node"]["id"])
                sid, _, assunto = cod.partition(" · ")
                anexos = campos.get("Anexos") or []
                anexos = [m.group(1) for a in (anexos if isinstance(anexos, list) else [anexos])
                          if (m := re.search(r"(orgs/[^?\s\"]+)", str(a)))]
                saida.append({"id": e["node"]["id"], "sid": sid, "assunto": assunto or "(sem assunto)",
                              "fase": f["name"], "anexos": anexos})
        return sorted(saida, key=lambda c: int(c["id"]), reverse=True)

    def comentar(self, card_id: str, texto: str) -> None:
        for i in range(0, len(texto), 1000):  # o Pipefy limita o comentário a 1000 caracteres
            self.gql("""mutation($i: CreateCommentInput!){ createComment(input:$i){ comment{ id } } }""",
                     {"i": {"card_id": card_id, "text": texto[i:i + 1000]}})
