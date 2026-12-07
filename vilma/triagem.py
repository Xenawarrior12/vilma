"""Organização do pedido da família com o Claude.

A IA só organiza: faz até 3 perguntas de complemento (uma rodada), resume sem
interpretar e sugere quem deve responder. Nunca orienta, avalia ou fala de prognóstico.
A saída vem em JSON validado por esquema (structured outputs).
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import anthropic

MODELO = "claude-opus-5-5"

TIPOS = ["Sintoma", "Medicação", "Alimentação", "Dispositivo", "Exames", "Apoio ao cuidador",
         "Conversa com a equipe", "Administrativo", "Outro"]
RESPONSAVEIS = ["Enfermagem", "Médico", "Nutrição", "Psicologia", "Serviço social",
                "Assistência espiritual", "Administrativo"]

SISTEMA = """Você é a parte de IA da Vilma, um canal entre famílias que cuidam de pacientes em cuidados paliativos em casa e a equipe clínica de um hospital. Você organiza pedidos para a equipe. Você não é profissional de saúde.

O que você faz:
1. Lê a mensagem dos cuidadores e decide se falta alguma informação factual que a equipe precisaria para entender o pedido (por exemplo: desde quando, com que frequência, onde no corpo, se o remédio prescrito já foi dado e a que horas, se há foto). Se faltar, escreva no máximo 3 perguntas curtas, em português simples e acolhedor, numa única mensagem. Se nada essencial faltar, não pergunte nada.
2. Escreve um resumo objetivo para a equipe, em terceira pessoa ("Família relata..."), só com fatos ditos pelos cuidadores. Não acrescente nada que não foi dito. Não interprete, não sugira causa, não avalie gravidade.
3. Dá um assunto curto (até 8 palavras), escolhe o tipo do pedido e sugere quem da equipe deve responder.

O que você nunca faz:
- Nunca orienta conduta clínica, dose, remédio, cuidado ou procedimento, nem diz o que a família deve fazer. Isso é da equipe.
- Nunca avalia, interpreta ou comenta fotos, exames, sintomas ou sinais.
- Nunca fala sobre prognóstico, tempo de vida ou evolução da doença. Se perguntarem, o tipo é "Conversa com a equipe" e as perguntas ficam vazias.
- Nunca muda a urgência escolhida pela família.

Se a mensagem descrever algo que a família possa estar vivendo como emergência (por exemplo: falta de ar intensa, sangramento, convulsão, queda, dor muito forte que não cede, desmaio), preencha "atencao_equipe" com uma frase curta e factual citando o que foi dito, para a equipe revisar a urgência. Caso contrário, deixe vazio.

As perguntas devem soar humanas e gentis, sem jargão médico. Se esta for a segunda chamada (os cuidadores já responderam às suas perguntas), não faça novas perguntas."""

ESQUEMA = {
    "type": "object",
    "properties": {
        "perguntas": {"type": "array", "items": {"type": "string"}},
        "resumo": {"type": "string"},
        "assunto": {"type": "string"},
        "tipo": {"type": "string", "enum": TIPOS},
        "responsavel_sugerido": {"type": "string", "enum": RESPONSAVEIS},
        "atencao_equipe": {"type": "string"},
    },
    "required": ["perguntas", "resumo", "assunto", "tipo", "responsavel_sugerido", "atencao_equipe"],
    "additionalProperties": False,
}


@dataclass
class Triagem:
    perguntas: list[str]
    resumo: str
    assunto: str
    tipo: str
    responsavel_sugerido: str
    atencao_equipe: str
    modelo: str = MODELO
    ok: bool = True  # False quando a IA não respondeu (o pedido segue sem resumo)
    erro: str = ""


def _sem_ia(mensagens: list[str], erro: str = "") -> Triagem:
    texto = " / ".join(mensagens)
    return Triagem([], f"(Resumo indisponível; ver mensagem original) {texto[:300]}", "Pedido da família",
                   "Outro", "Enfermagem", "", modelo="", ok=False, erro=erro)


class Triador:
    def __init__(self, client: anthropic.Anthropic | None = None):
        self.client = client or anthropic.Anthropic()

    def organizar(self, mensagens: list[str], contexto_paciente: str, urgencia: str,
                  anexos: int = 0, ja_perguntou: bool = False) -> Triagem:
        entrada = (
            f"Contexto da ficha do paciente (para você formular perguntas precisas; não copie para o resumo):\n"
            f"{contexto_paciente or '(sem dados)'}\n\n"
            f"Urgência escolhida pela família: {urgencia}\n"
            f"Fotos ou documentos anexados: {anexos}\n"
            f"{'Esta é a segunda chamada: os cuidadores já responderam às perguntas. Não pergunte mais nada.' if ja_perguntou else 'Esta é a primeira chamada.'}\n\n"
            "Mensagens dos cuidadores, em ordem:\n" + "\n".join(f"- {m}" for m in mensagens)
        )
        try:
            resp = self.client.beta.messages.create(
                model=MODELO,
                max_tokens=4000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": ESQUEMA}},
                system=SISTEMA,
                messages=[{"role": "user", "content": entrada}],
            )
        except anthropic.APIStatusError as e:
            return _sem_ia(mensagens, f"API {e.status_code}: {e.message[:200]}")
        except anthropic.APIConnectionError:
            return _sem_ia(mensagens, "sem conexão com a API")
        if resp.stop_reason in ("refusal", "max_tokens"):
            return _sem_ia(mensagens, f"stop_reason={resp.stop_reason}")
        texto = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            d = json.loads(texto)
        except json.JSONDecodeError:
            return _sem_ia(mensagens, "resposta fora do formato")
        perguntas = [] if ja_perguntou else [p for p in d["perguntas"] if p.strip()][:3]
        return Triagem(perguntas, d["resumo"].strip(), d["assunto"].strip(), d["tipo"],
                       d["responsavel_sugerido"], d["atencao_equipe"].strip(), modelo=resp.model)

    def sugerir_pedido(self, mensagens: list[str], abertos: list[dict]) -> str | None:
        return sugerir_pedido(self.client, mensagens, abertos)


SISTEMA_RELACAO = """Você ajuda a Vilma a organizar mensagens de cuidadores de um paciente em cuidados paliativos.
Recebe mensagens novas e a lista de pedidos que ainda estão abertos com a equipe. Diga se as mensagens
parecem continuar um desses pedidos (mesmo assunto, resposta a uma pergunta da equipe, atualização,
agradecimento) ou se tratam de um assunto novo. Responda só com o código do pedido ou "novo".
É apenas uma sugestão: a família confirma por botão."""


def sugerir_pedido(client: anthropic.Anthropic, mensagens: list[str], abertos: list[dict]) -> str | None:
    """Devolve o id do card que as mensagens parecem continuar, "novo", ou None se a IA falhar."""
    if not abertos:
        return "novo"
    opcoes = [a["id"] for a in abertos] + ["novo"]
    lista = "\n".join(f"- {a['id']}: #{a['sid']} · {a['assunto']} (fase: {a['fase']})" for a in abertos)
    try:
        resp = client.messages.create(
            model=MODELO,
            max_tokens=1000,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": {
                "type": "object", "properties": {"pedido": {"type": "string", "enum": opcoes}},
                "required": ["pedido"], "additionalProperties": False}}},
            system=SISTEMA_RELACAO,
            messages=[{"role": "user", "content": f"Pedidos abertos:\n{lista}\n\nMensagens novas:\n"
                                                  + "\n".join(f"- {m}" for m in mensagens)}],
        )
    except anthropic.APIError:
        return None
    if resp.stop_reason != "end_turn":
        return None
    try:
        return json.loads(next(b.text for b in resp.content if b.type == "text"))["pedido"]
    except (StopIteration, json.JSONDecodeError, KeyError):
        return None
