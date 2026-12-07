"""Registro de eventos do Vilma (trilha de auditoria).

Toda interação entre cuidadores, IA, sistema e equipe vira um evento imutável:
- append-only: triggers no SQLite bloqueiam UPDATE e DELETE;
- encadeado por hash (SHA-256): qualquer alteração posterior quebra a cadeia e
  aparece em `verificar_integridade()`;
- deduplicado por `origem_id`: eventos importados do Pipefy não entram duas vezes.

`ts` é quando o fato aconteceu; `registrado_em` é quando entrou no registro.
Os dois podem diferir em eventos importados do Pipefy.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Tipos de evento e o rótulo usado no relatório.
TIPOS: dict[str, str] = {
    "cuidador_vinculado": "Cuidador vinculado",
    "cuidador_desvinculado": "Cuidador desvinculado",
    "solicitacao_aberta": "Solicitação aberta",
    "mensagem_familia": "Mensagem da família",
    "anexo_recebido": "Anexo recebido",
    "urgencia_informada": "Urgência informada pela família",
    "alerta_urgente": "Alerta de urgência enviado à equipe",
    "pergunta_ia": "Pergunta de complemento (IA)",
    "resumo_ia": "Resumo gerado (IA)",
    "responsavel_sugerido": "Responsável sugerido (IA)",
    "urgencia_revisada": "Urgência revisada pela equipe",
    "responsavel_definido": "Responsável definido pela equipe",
    "fase_alterada": "Mudança de fase",
    "nota_equipe": "Nota interna da equipe",
    "resposta_equipe": "Resposta da equipe",
    "solicitacao_equipe": "Pedido da equipe à família",
    "mensagem_entregue": "Mensagem entregue aos cuidadores",
    "ligacao_agendada": "Ligação agendada",
    "ligacao_remarcada": "Ligação remarcada",
    "ligacao_cancelada": "Ligação cancelada",
    "ligacao_realizada": "Ligação realizada",
    "exames_solicitados": "Exames solicitados",
    "exames_recebidos": "Resultados de exames recebidos",
    "pendencias_exames_ia": "Possíveis pendências de exames (IA)",
    "status_compartilhado": "Status compartilhado com a família",
    "plano_cuidados_atualizado": "Plano de cuidados atualizado",
    "solicitacao_resolvida": "Solicitação resolvida",
}

ATORES = {"familia", "equipe", "ia", "sistema"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS eventos (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT NOT NULL,
    registrado_em  TEXT NOT NULL,
    paciente_id    TEXT NOT NULL,
    solicitacao_id TEXT,
    tipo           TEXT NOT NULL,
    ator_tipo      TEXT NOT NULL,
    ator_nome      TEXT NOT NULL,
    conteudo       TEXT NOT NULL DEFAULT '',
    dados          TEXT NOT NULL DEFAULT '{}',
    origem_id      TEXT UNIQUE,
    hash_anterior  TEXT NOT NULL,
    hash           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_eventos_paciente ON eventos (paciente_id, ts);
CREATE TRIGGER IF NOT EXISTS eventos_sem_update BEFORE UPDATE ON eventos
BEGIN SELECT RAISE(ABORT, 'trilha de auditoria: eventos não podem ser alterados'); END;
CREATE TRIGGER IF NOT EXISTS eventos_sem_delete BEFORE DELETE ON eventos
BEGIN SELECT RAISE(ABORT, 'trilha de auditoria: eventos não podem ser apagados'); END;
"""

HASH_INICIAL = "0" * 64


def agora_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("datas precisam ter fuso horário (timezone-aware)")
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Evento:
    ts: datetime
    paciente_id: str
    tipo: str
    ator_tipo: str
    ator_nome: str
    conteudo: str = ""
    solicitacao_id: str | None = None
    dados: dict = field(default_factory=dict)
    origem_id: str | None = None
    # Preenchidos pelo registro:
    seq: int | None = None
    registrado_em: datetime | None = None
    hash: str | None = None

    @property
    def rotulo(self) -> str:
        return TIPOS.get(self.tipo, self.tipo)


def _calcular_hash(anterior: str, campos: dict) -> str:
    payload = json.dumps(campos, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256((anterior + payload).encode("utf-8")).hexdigest()


class RegistroEventos:
    """Armazena e consulta eventos em SQLite."""

    def __init__(self, caminho: str | Path = "data/eventos.db"):
        self.caminho = str(caminho)
        if self.caminho != ":memory:":
            Path(self.caminho).parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(self.caminho)
        self._con.row_factory = sqlite3.Row
        self._con.executescript(_SCHEMA)

    def fechar(self) -> None:
        self._con.close()

    # ---------- escrita ----------

    def registrar(self, ev: Evento) -> Evento | None:
        """Grava o evento. Retorna None se `origem_id` já existir (duplicado)."""
        if ev.tipo not in TIPOS:
            raise ValueError(f"tipo de evento desconhecido: {ev.tipo}")
        if ev.ator_tipo not in ATORES:
            raise ValueError(f"ator_tipo inválido: {ev.ator_tipo}")
        if ev.origem_id and self._con.execute(
            "SELECT 1 FROM eventos WHERE origem_id = ?", (ev.origem_id,)
        ).fetchone():
            return None

        registrado_em = agora_utc()
        campos = {
            "ts": _iso(ev.ts),
            "registrado_em": _iso(registrado_em),
            "paciente_id": ev.paciente_id,
            "solicitacao_id": ev.solicitacao_id,
            "tipo": ev.tipo,
            "ator_tipo": ev.ator_tipo,
            "ator_nome": ev.ator_nome,
            "conteudo": ev.conteudo,
            "dados": json.dumps(ev.dados, sort_keys=True, ensure_ascii=False),
            "origem_id": ev.origem_id,
        }
        with self._con:
            ultimo = self._con.execute(
                "SELECT hash FROM eventos ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            anterior = ultimo["hash"] if ultimo else HASH_INICIAL
            h = _calcular_hash(anterior, campos)
            cur = self._con.execute(
                """INSERT INTO eventos (ts, registrado_em, paciente_id, solicitacao_id,
                   tipo, ator_tipo, ator_nome, conteudo, dados, origem_id,
                   hash_anterior, hash)
                   VALUES (:ts, :registrado_em, :paciente_id, :solicitacao_id, :tipo,
                   :ator_tipo, :ator_nome, :conteudo, :dados, :origem_id, :ha, :h)""",
                {**campos, "ha": anterior, "h": h},
            )
        return Evento(
            **{k: getattr(ev, k) for k in (
                "ts", "paciente_id", "tipo", "ator_tipo", "ator_nome", "conteudo",
                "solicitacao_id", "dados", "origem_id")},
            seq=cur.lastrowid, registrado_em=registrado_em, hash=h,
        )

    # ---------- leitura ----------

    def eventos_do_paciente(
        self,
        paciente_id: str,
        desde: datetime | None = None,
        ate: datetime | None = None,
    ) -> list[Evento]:
        sql = "SELECT * FROM eventos WHERE paciente_id = ?"
        params: list = [paciente_id]
        if desde:
            sql += " AND ts >= ?"
            params.append(_iso(desde))
        if ate:
            sql += " AND ts <= ?"
            params.append(_iso(ate))
        sql += " ORDER BY ts, seq"
        return [self._para_evento(r) for r in self._con.execute(sql, params)]

    def verificar_integridade(self) -> tuple[bool, str]:
        """Recalcula a cadeia de hashes. Retorna (ok, mensagem)."""
        anterior = HASH_INICIAL
        total = 0
        for r in self._con.execute("SELECT * FROM eventos ORDER BY seq"):
            campos = {k: r[k] for k in (
                "ts", "registrado_em", "paciente_id", "solicitacao_id", "tipo",
                "ator_tipo", "ator_nome", "conteudo", "dados", "origem_id")}
            if r["hash_anterior"] != anterior or _calcular_hash(anterior, campos) != r["hash"]:
                return False, f"cadeia quebrada no evento #{r['seq']}"
            anterior = r["hash"]
            total += 1
        return True, f"{total} eventos verificados, cadeia íntegra"

    @staticmethod
    def _para_evento(r: sqlite3.Row) -> Evento:
        return Evento(
            ts=datetime.fromisoformat(r["ts"]),
            paciente_id=r["paciente_id"],
            tipo=r["tipo"],
            ator_tipo=r["ator_tipo"],
            ator_nome=r["ator_nome"],
            conteudo=r["conteudo"],
            solicitacao_id=r["solicitacao_id"],
            dados=json.loads(r["dados"]),
            origem_id=r["origem_id"],
            seq=r["seq"],
            registrado_em=datetime.fromisoformat(r["registrado_em"]),
            hash=r["hash"],
        )
