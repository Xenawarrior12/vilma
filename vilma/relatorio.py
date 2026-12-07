"""Relatório de auditoria e passagem de plantão por paciente.

Uso:
    python -m vilma.relatorio --ficha data/paciente-ficticio.json --horas 12
    python -m vilma.relatorio --ficha data/paciente-ficticio.json \
        --desde "2026-12-06 19:00" --ate "2026-12-07 07:00" --saida relatorio.md

A estrutura segue a lógica de passagem de plantão (I-PASS adaptado):
1. Gravidade e o que fazer em intercorrências (plano de cuidados, DAV)
2. Resumo do paciente (ficha)
3. Lista de ações: o que está aberto, atrasado ou agendado
4. Panorama do período
5. Histórico de cada solicitação e linha do tempo completa, com data e hora
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import median
from pathlib import Path
from zoneinfo import ZoneInfo

from .eventos import Evento, RegistroEventos, agora_utc

FUSO = ZoneInfo("America/Sao_Paulo")

URGENCIAS = {
    "vermelho": ("🔴", "Urgente agora", timedelta(minutes=30)),
    "amarelo": ("🟡", "Preciso de resposta hoje", timedelta(hours=4)),
    "verde": ("🟢", "Pode esperar", timedelta(hours=24)),
}
_ORDEM_URGENCIA = {"vermelho": 0, "amarelo": 1, "verde": 2, None: 3}

ROTULO_ATOR = {"familia": "👪", "equipe": "🩺", "ia": "🤖", "sistema": "⚙️"}


# ---------------------------------------------------------------- estado


@dataclass
class Solicitacao:
    id: str
    aberta_em: datetime
    origem: str  # familia | equipe
    aberta_por: str
    assunto: str = ""
    urgencia_informada: str | None = None
    urgencia_revisada: str | None = None
    responsavel_sugerido: str | None = None
    responsavel_definido: str | None = None
    fase: str = "Nova solicitação"
    primeira_acao_equipe: datetime | None = None
    resolvida_em: datetime | None = None
    pendencias_exames: str | None = None
    ligacoes: dict[str, dict] = field(default_factory=dict)  # evento_id -> estado
    eventos: list[Evento] = field(default_factory=list)

    @property
    def urgencia(self) -> str | None:
        return self.urgencia_revisada or self.urgencia_informada

    @property
    def aberta(self) -> bool:
        return self.resolvida_em is None


def _montar_solicitacoes(eventos: list[Evento]) -> dict[str, Solicitacao]:
    sols: dict[str, Solicitacao] = {}
    for ev in eventos:
        if not ev.solicitacao_id:
            continue
        s = sols.get(ev.solicitacao_id)
        if s is None:
            s = Solicitacao(
                id=ev.solicitacao_id,
                aberta_em=ev.ts,
                origem=ev.dados.get("origem", ev.ator_tipo if ev.ator_tipo in ("familia", "equipe") else "familia"),
                aberta_por=ev.ator_nome,
            )
            sols[ev.solicitacao_id] = s
        s.eventos.append(ev)

        if ev.ator_tipo == "equipe" and s.primeira_acao_equipe is None:
            s.primeira_acao_equipe = ev.ts

        t = ev.tipo
        if t == "solicitacao_aberta":
            s.aberta_em = ev.ts
            s.origem = ev.dados.get("origem", s.origem)
            s.aberta_por = ev.ator_nome
            s.assunto = s.assunto or ev.conteudo
        elif t == "resumo_ia":
            s.assunto = ev.dados.get("assunto") or s.assunto or ev.conteudo
        elif t == "urgencia_informada":
            s.urgencia_informada = ev.dados.get("urgencia")
        elif t == "urgencia_revisada":
            s.urgencia_revisada = ev.dados.get("urgencia")
        elif t == "responsavel_sugerido":
            s.responsavel_sugerido = ev.dados.get("responsavel")
        elif t == "responsavel_definido":
            s.responsavel_definido = ev.dados.get("responsavel")
        elif t == "fase_alterada":
            s.fase = ev.dados.get("para", s.fase)
        elif t == "pendencias_exames_ia":
            s.pendencias_exames = ev.conteudo
        elif t in ("ligacao_agendada", "ligacao_remarcada", "ligacao_cancelada", "ligacao_realizada"):
            eid = ev.dados.get("evento_agenda_id", "sem-id")
            lig = s.ligacoes.setdefault(eid, {})
            lig.update({k: v for k, v in ev.dados.items() if v is not None})
            lig["situacao"] = t.removeprefix("ligacao_")
        elif t == "solicitacao_resolvida":
            s.resolvida_em = ev.ts
            s.fase = "Resolvido"
    return sols


def _cuidadores_ativos(ficha: dict, eventos: list[Evento]) -> list[str]:
    ativos = {c["nome"]: True for c in ficha.get("cuidadores", [])}
    for ev in eventos:
        if ev.tipo == "cuidador_vinculado":
            ativos[ev.dados.get("cuidador", ev.ator_nome)] = True
        elif ev.tipo == "cuidador_desvinculado":
            ativos[ev.dados.get("cuidador", ev.ator_nome)] = False
    return [n for n, a in ativos.items() if a]


# ---------------------------------------------------------------- formatação


def _hora(dt: datetime) -> str:
    return dt.astimezone(FUSO).strftime("%d/%m %H:%M")


def _dur(td: timedelta) -> str:
    minutos = int(td.total_seconds() // 60)
    if minutos < 60:
        return f"{minutos} min"
    h, m = divmod(minutos, 60)
    if h < 48:
        return f"{h}h{m:02d}"
    return f"{h // 24} dias"


def _prazo(cod: str | None) -> timedelta:
    return URGENCIAS.get(cod, (None, None, timedelta(hours=24)))[2]


def _urg(cod: str | None) -> str:
    if cod not in URGENCIAS:
        return "—"
    emoji, nome, _ = URGENCIAS[cod]
    return f"{emoji} {nome}"


def _celula(texto: str, limite: int = 240) -> str:
    texto = " ".join(str(texto).split()).replace("|", "\\|")
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def _quem(ev: Evento) -> str:
    return f"{ROTULO_ATOR.get(ev.ator_tipo, '')} {ev.ator_nome}".strip()


def _detalhe(ev: Evento) -> str:
    d = ev.dados
    partes = []
    if ev.tipo in ("urgencia_informada", "urgencia_revisada"):
        partes.append(_urg(d.get("urgencia")))
    if ev.tipo in ("responsavel_sugerido", "responsavel_definido"):
        partes.append(d.get("responsavel", ""))
    if ev.tipo == "fase_alterada":
        partes.append(f"{d.get('de', '?')} → {d.get('para', '?')}")
    if ev.tipo.startswith("ligacao_") and d.get("inicio"):
        partes.append(f"para {_hora(datetime.fromisoformat(d['inicio']))}")
        if d.get("profissional"):
            partes.append(f"com {d['profissional']}")
    if ev.tipo == "mensagem_entregue" and d.get("destinatarios"):
        partes.append(f"para {d['destinatarios']} cuidador(es)")
    if ev.tipo == "anexo_recebido" and d.get("arquivo"):
        partes.append(f"📎 {d['arquivo']}")
    if ev.conteudo:
        partes.append(f"“{ev.conteudo}”")
    if ev.ator_tipo == "ia":
        partes.append("_(gerado por IA, não é avaliação clínica)_")
    return _celula(" · ".join(p for p in partes if p), limite=400)


def _tabela_eventos(eventos: list[Evento], com_solicitacao: bool) -> list[str]:
    if com_solicitacao:
        linhas = ["| Data/hora | Solicitação | Quem | Evento | Detalhe |", "|---|---|---|---|---|"]
    else:
        linhas = ["| Data/hora | Quem | Evento | Detalhe |", "|---|---|---|---|"]
    for ev in eventos:
        cols = [_hora(ev.ts)]
        if com_solicitacao:
            cols.append(f"#{ev.solicitacao_id}" if ev.solicitacao_id else "—")
        cols += [_celula(_quem(ev), 60), ev.rotulo, _detalhe(ev)]
        linhas.append("| " + " | ".join(cols) + " |")
    return linhas


# ---------------------------------------------------------------- relatório


def gerar_relatorio(
    registro: RegistroEventos,
    ficha: dict,
    desde: datetime,
    ate: datetime | None = None,
    gerado_por: str = "",
    agora: datetime | None = None,
) -> str:
    """Gera o relatório em Markdown para o paciente da `ficha`, no período [desde, ate]."""
    agora = agora or agora_utc()
    ate = ate or agora
    pid = ficha["prontuario"]

    todos = registro.eventos_do_paciente(pid, ate=ate)
    periodo = [e for e in todos if e.ts >= desde]
    sols = _montar_solicitacoes(todos)
    integridade_ok, integridade_msg = registro.verificar_integridade()

    L: list[str] = []
    L.append(f"# Relatório do paciente: {ficha['nome']}")
    L.append("")
    L.append(f"**Prontuário:** {pid} · **Período:** {_hora(desde)} a {_hora(ate)} (horário de Brasília)  ")
    L.append(f"**Gerado em:** {_hora(agora)}" + (f" por {gerado_por}" if gerado_por else "") + "  ")
    L.append(
        f"**Integridade da trilha:** {'✅' if integridade_ok else '⚠️'} {integridade_msg}"
    )
    L.append("")
    L.append(
        "> Relatório gerado a partir do registro de interações do Vilma. "
        "Não substitui o prontuário. Conteúdo marcado com 🤖 foi gerado por IA, "
        "apenas organiza o que a família enviou e não constitui avaliação clínica."
    )
    L.append("")

    # 1. Plano de cuidados e intercorrências
    L.append("## 1. Plano de cuidados e conduta em intercorrências")
    L.append("")
    plano = ficha.get("plano_cuidados", {})
    L.append(f"- **Metas de cuidado:** {plano.get('metas') or '⚠️ não registradas'}")
    L.append(f"- **Diretivas antecipadas de vontade:** {plano.get('diretivas_antecipadas') or '⚠️ não registradas'}")
    L.append(f"- **Local de cuidado preferido:** {plano.get('local_preferido') or '—'}")
    L.append(f"- **Orientação para intercorrências:** {plano.get('orientacao_intercorrencias') or '⚠️ não registrada'}")
    if ficha.get("pps") is not None:
        L.append(f"- **PPS (Palliative Performance Scale):** {ficha['pps']}%" + (
            f" (avaliado em {ficha['pps_data']})" if ficha.get("pps_data") else ""))
    if plano.get("atualizado_em"):
        L.append(f"- _Plano atualizado em {plano['atualizado_em']}._")
    L.append("")

    # 2. Ficha
    L.append("## 2. Resumo do paciente")
    L.append("")
    nasc = ficha.get("data_nascimento")
    idade = ""
    if nasc:
        n = date.fromisoformat(nasc)
        hoje = ate.astimezone(FUSO).date()
        idade = f", {hoje.year - n.year - ((hoje.month, hoje.day) < (n.month, n.day))} anos"
    L.append(f"- **Paciente:** {ficha['nome']}{idade}")
    diag = ficha.get("diagnostico_principal", "—")
    if ficha.get("diagnosticos_secundarios"):
        diag += " (" + ", ".join(ficha["diagnosticos_secundarios"]) + ")"
    L.append(f"- **Diagnóstico:** {diag}")
    if ficha.get("comorbidades"):
        L.append(f"- **Comorbidades:** {', '.join(ficha['comorbidades'])}")
    if ficha.get("dispositivos"):
        L.append(f"- **Dispositivos:** {', '.join(ficha['dispositivos'])}")
    if ficha.get("sintomas_cuidados"):
        L.append(f"- **Sintomas e cuidados:** {', '.join(ficha['sintomas_cuidados'])}")
    if ficha.get("medicamentos"):
        L.append("- **Medicamentos em uso:**")
        for m in ficha["medicamentos"]:
            L.append(f"  - {m['nome']} {m.get('dose', '')} · {m.get('posologia', '')}".rstrip(" ·"))
    L.append(f"- **Profissional responsável:** {ficha.get('profissional_responsavel', '—')}")
    cuid = _cuidadores_ativos(ficha, todos)
    L.append(f"- **Cuidadores vinculados ({len(cuid)}):** {', '.join(cuid) or '—'}")
    L.append("")

    # 3. Ações
    abertas = sorted(
        (s for s in sols.values() if s.aberta),
        key=lambda s: (_ORDEM_URGENCIA.get(s.urgencia, 3), s.aberta_em),
    )
    L.append("## 3. Requer atenção")
    L.append("")
    if not abertas:
        L.append("Nenhuma solicitação aberta.")
    else:
        L.append("| Urgência | Solicitação | Assunto | Fase | Responsável | Aberta em | Situação |")
        L.append("|---|---|---|---|---|---|---|")
        for s in abertas:
            urg = _urg(s.urgencia) if s.origem == "familia" else "📋 Pedido da equipe"
            if s.urgencia_revisada and s.urgencia_informada and s.urgencia_revisada != s.urgencia_informada:
                urg += f" (família: {URGENCIAS[s.urgencia_informada][0]})"
            elif s.urgencia_informada and not s.urgencia_revisada:
                urg += " _(não revisada)_"
            resp = s.responsavel_definido or (
                f"{s.responsavel_sugerido} _(sugestão IA)_" if s.responsavel_sugerido else "—")
            if s.primeira_acao_equipe is None and s.origem == "familia":
                espera = ate - s.aberta_em
                prazo = _prazo(s.urgencia)
                situacao = (f"⏰ **sem resposta há {_dur(espera)}** (prazo {_dur(prazo)})"
                            if espera > prazo else f"aguardando equipe há {_dur(espera)}")
            elif s.fase == "Aguardando família":
                situacao = "aguardando família"
            elif s.fase == "Respondido":
                ultima = next((e.ts for e in reversed(s.eventos) if e.tipo == "resposta_equipe"), None)
                situacao = f"respondida{' em ' + _hora(ultima) if ultima else ''}; aguardando retorno ou encerramento"
            else:
                situacao = f"em andamento desde {_hora(s.primeira_acao_equipe or s.aberta_em)}"
            L.append(
                f"| {urg} | #{s.id} | {_celula(s.assunto or '—', 120)} | {s.fase} | {resp} "
                f"| {_hora(s.aberta_em)} | {situacao} |"
            )
    L.append("")

    proximas = []
    for s in sols.values():
        for lig in s.ligacoes.values():
            if lig.get("situacao") in ("agendada", "remarcada") and lig.get("inicio"):
                ini = datetime.fromisoformat(lig["inicio"])
                if ini >= ate - timedelta(hours=1):
                    proximas.append((ini, s, lig))
    if proximas:
        L.append("**Ligações agendadas**")
        L.append("")
        for ini, s, lig in sorted(proximas, key=lambda x: x[0]):
            link = f" · [link da chamada]({lig['link_chamada']})" if lig.get("link_chamada") else ""
            L.append(f"- {_hora(ini)} · #{s.id} · {lig.get('profissional', 'equipe')}{link}")
        L.append("")

    pend = [s for s in abertas if s.pendencias_exames]
    if pend:
        L.append("**Exames aguardando conferência da equipe**")
        L.append("")
        for s in pend:
            L.append(f"- #{s.id}: 🤖 {s.pendencias_exames} _(lista sugerida pela IA, conferir)_")
        L.append("")

    # 4. Panorama
    no_periodo = {e.solicitacao_id for e in periodo if e.solicitacao_id}
    novas = [s for s in sols.values() if desde <= s.aberta_em <= ate]
    resolvidas = [s for s in sols.values() if s.resolvida_em and desde <= s.resolvida_em <= ate]
    divergentes = [s for s in sols.values() if s.id in no_periodo and s.urgencia_revisada
                   and s.urgencia_informada and s.urgencia_revisada != s.urgencia_informada]
    respostas = [s for s in novas if s.primeira_acao_equipe and s.origem == "familia"]
    contagem = defaultdict(int)
    for s in novas:
        contagem[s.urgencia_informada] += 1

    L.append("## 4. Panorama do período")
    L.append("")
    L.append(f"- **Interações registradas:** {len(periodo)}")
    L.append(f"- **Solicitações novas:** {len(novas)} "
             f"({', '.join(f'{URGENCIAS[k][0]} {v}' for k, v in contagem.items() if k in URGENCIAS) or 'nenhuma'})")
    L.append(f"- **Resolvidas no período:** {len(resolvidas)} · **Abertas agora:** {len(abertas)}")
    if respostas:
        seg = median((s.primeira_acao_equipe - s.aberta_em).total_seconds() for s in respostas)
        no_prazo = sum(1 for s in respostas
                       if s.primeira_acao_equipe - s.aberta_em <= _prazo(s.urgencia))
        L.append(f"- **Tempo até a primeira ação da equipe (mediana):** {_dur(timedelta(seconds=seg))} "
                 f"· dentro do prazo: {no_prazo}/{len(respostas)}")
    L.append(f"- **Urgência revisada pela equipe com divergência da família:** {len(divergentes)}")
    L.append("")

    # 5. Histórico por solicitação
    L.append("## 5. Histórico das solicitações do período")
    L.append("")
    if not no_periodo:
        L.append("Nenhuma movimentação em solicitações no período.")
        L.append("")
    for s in sorted((sols[i] for i in no_periodo), key=lambda s: s.aberta_em):
        estado = "✅ resolvida" if not s.aberta else f"🟠 aberta ({s.fase})"
        if s.origem == "familia" and s.primeira_acao_equipe:
            t_resp = s.primeira_acao_equipe - s.aberta_em
            ok = "✅" if t_resp <= _prazo(s.urgencia) else "⏰"
            estado += f" · primeira ação da equipe em {_dur(t_resp)} {ok} (prazo {_dur(_prazo(s.urgencia))})"
        L.append(f"### #{s.id} · {_celula(s.assunto or 'sem assunto', 120)}")
        L.append("")
        L.append(f"Aberta em {_hora(s.aberta_em)} por {s.aberta_por} "
                 f"({'família' if s.origem == 'familia' else 'equipe'}) · {_urg(s.urgencia)} · {estado}")
        L.append("")
        anteriores = [e for e in s.eventos if e.ts < desde]
        if anteriores:
            L.append(f"_{len(anteriores)} evento(s) anteriores ao período omitidos. "
                     f"Último antes do período: {_hora(anteriores[-1].ts)} · {anteriores[-1].rotulo}._")
            L.append("")
        L += _tabela_eventos([e for e in s.eventos if e.ts >= desde], com_solicitacao=False)
        L.append("")

    # 6. Linha do tempo
    L.append("## 6. Linha do tempo completa")
    L.append("")
    if periodo:
        L += _tabela_eventos(periodo, com_solicitacao=True)
    else:
        L.append("Nenhuma interação no período.")
    L.append("")
    L.append("---")
    L.append("Legenda: 👪 família · 🩺 equipe · 🤖 IA · ⚙️ sistema. "
             "Horários em America/Sao_Paulo. Eventos importados do Pipefy usam o horário do Pipefy.")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- CLI


def _parse_data(txt: str) -> datetime:
    dt = datetime.fromisoformat(txt)
    return dt if dt.tzinfo else dt.replace(tzinfo=FUSO)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Relatório de auditoria / passagem de plantão")
    p.add_argument("--ficha", required=True, help="JSON da ficha do paciente")
    p.add_argument("--db", default="data/eventos.db")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--horas", type=float, default=12, help="últimas N horas (padrão 12)")
    g.add_argument("--desde", help='início, ex.: "2026-12-06 19:00"')
    p.add_argument("--ate", help="fim do período (padrão: agora)")
    p.add_argument("--por", default="", help="nome de quem gerou (vai no cabeçalho)")
    p.add_argument("--saida", help="arquivo .md de saída (padrão: imprime)")
    a = p.parse_args(argv)

    ficha = json.loads(Path(a.ficha).read_text(encoding="utf-8"))
    ate = _parse_data(a.ate) if a.ate else agora_utc()
    desde = _parse_data(a.desde) if a.desde else ate - timedelta(hours=a.horas)
    reg = RegistroEventos(a.db)
    md = gerar_relatorio(reg, ficha, desde, ate, gerado_por=a.por)
    reg.fechar()
    if a.saida:
        Path(a.saida).write_text(md, encoding="utf-8")
        print(f"Relatório salvo em {a.saida}")
    else:
        print(md)


if __name__ == "__main__":
    main()
