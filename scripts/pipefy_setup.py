"""Cria no Pipefy a estrutura do docs/pipefy-modelo.md.

    .venv/bin/python scripts/pipefy_setup.py --verificar   # testa o token e lista organizações
    .venv/bin/python scripts/pipefy_setup.py --plano       # mostra o que será criado, sem criar
    .venv/bin/python scripts/pipefy_setup.py --criar       # cria (pula o que já existir pelo nome)
    .venv/bin/python scripts/pipefy_setup.py --semente     # cria a paciente fictícia e 2 cuidadores

Lê PIPEFY_API_TOKEN e PIPEFY_ORG_ID do .env. Salva os IDs em config/pipefy_ids.json.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parents[1]
load_dotenv(RAIZ / ".env")
URL = "https://api.pipefy.com/graphql"
IDS = RAIZ / "config" / "pipefy_ids.json"

PIPE = "Central de Cuidado"
FASES = ["Nova solicitação", "Aguardando equipe", "Em atendimento", "Aguardando família",
         "Aguardando avaliação de exames", "Ligação agendada", "Respondido", "Resolvido"]
FASE_FINAL = "Resolvido"

URG = ["🔴 Urgente agora", "🟡 Hoje", "🟢 Pode esperar"]
RESP = ["Enfermagem", "Médico", "Nutrição", "Psicologia", "Serviço social",
        "Assistência espiritual", "Administrativo"]
TIPOS = ["Sintoma", "Medicação", "Alimentação", "Dispositivo", "Exames", "Apoio ao cuidador",
         "Conversa com a equipe", "Administrativo", "Outro"]
SIM_NAO = ["Sim", "Não"]

# (rótulo, tipo, opções, obrigatório)
PACIENTES = [
    ("Nome", "short_text", None, True),
    ("Data de nascimento", "date", None, True),
    ("Sexo", "select", ["F", "M", "Outro"], False),
    ("Prontuário", "short_text", None, True),
    ("Origem do encaminhamento", "short_text", None, False),
    ("Diagnóstico principal", "short_text", None, True),
    ("Diagnósticos secundários", "long_text", None, False),
    ("Comorbidades", "checklist_vertical", ["HAS", "DM2", "DPOC", "IC", "IRC", "Outros"], False),
    ("Tratamentos realizados", "checklist_vertical", ["Quimioterapia", "Radioterapia", "Cirurgia", "Imunoterapia"], False),
    ("Sintomas e cuidados", "checklist_vertical", ["Dor", "Náusea", "Constipação", "Inapetência", "Dispneia", "Lesões de pele", "Outros"], False),
    ("Dispositivos", "checklist_vertical", ["GTT", "TQT", "SVD", "SNE", "Colostomia", "O2"], False),
    ("Medicamentos", "long_text", None, False),
    ("PPS (%)", "number", None, False),
    ("Data do PPS", "date", None, False),
    ("Metas de cuidado", "long_text", None, True),
    ("Diretivas antecipadas de vontade", "long_text", None, False),
    ("Local de cuidado preferido", "select", ["Domicílio", "Hospital", "Hospice", "Não definido"], False),
    ("Orientação para intercorrências", "long_text", None, True),
    ("Plano atualizado em", "date", None, True),
    ("Consentimento para compartilhar com cuidadores", "select", ["Paciente", "Responsável legal", "Pendente"], True),
    ("Mensagem de encerramento", "long_text", None, False),
    ("Profissional responsável", "short_text", None, True),
    ("Data do encaminhamento", "date", None, True),
    ("Código de vínculo", "short_text", None, True),
    ("Status", "select", ["Ativo", "Alta", "Óbito", "Suspenso"], True),
]
CUIDADORES = [
    ("Nome", "short_text", None, True),
    ("Paciente", "connector", "Pacientes", True),
    ("Telegram chat_id", "short_text", None, False),
    ("Parentesco", "select", ["Filho(a)", "Cônjuge", "Irmão(ã)", "Cuidador contratado", "Outro"], False),
    ("E-mail", "email", None, False),
    ("Ativo", "select", SIM_NAO, True),
    ("Data do vínculo", "date", None, False),
    ("Termo aceito em", "datetime", None, False),
]
# campos do card, por fase ("Nova solicitação" = formulário inicial)
CARD = {
    "Nova solicitação": [
        ("Código da solicitação", "short_text", None, False),
        ("Paciente", "connector", "Pacientes", True),
        ("Cuidador solicitante", "connector", "Cuidadores", False),
        ("Origem", "select", ["Família", "Equipe"], True),
        ("Tipo sugerido", "select", TIPOS, False),
        ("Mensagem original", "long_text", None, False),
        ("Resumo da IA", "long_text", None, False),
        ("Contexto da ficha", "long_text", None, False),
        ("Anexos", "attachment", None, False),
        ("Urgência informada pela família", "select", URG, False),
        ("Responsável sugerido (IA)", "select", RESP, False),
    ],
    "Aguardando equipe": [
        ("Urgência revisada pela equipe", "select", URG, False),
        ("Responsável definido", "select", RESP, False),
    ],
    "Em atendimento": [
        ("Resposta para a família", "long_text", None, False),
        ("Preferir conversa ao vivo", "radio_horizontal", SIM_NAO, False),
        ("Pedido da equipe à família", "long_text", None, False),
        ("Exames solicitados", "long_text", None, False),
    ],
    "Aguardando avaliação de exames": [
        ("Possíveis pendências de exames (IA)", "long_text", None, False),
    ],
    "Ligação agendada": [
        ("Horário da ligação", "datetime", None, False),
        ("Evento da agenda", "short_text", None, False),
        ("Link da chamada", "short_text", None, False),
    ],
    "Respondido": [
        ("Entregue aos cuidadores em", "datetime", None, False),
    ],
}
ETIQUETAS = [("🔴 Urgente", "#C23A2B"), ("🟡 Hoje", "#C98A0C"), ("🟢 Pode esperar", "#3D8A55"),
             ("Solicitação da equipe", "#69306D"), ("Exames", "#A5668B")]


# ---------------------------------------------------------------- API

def gql(query: str, variables: dict | None = None) -> dict:
    token = os.getenv("PIPEFY_API_TOKEN")
    if not token:
        sys.exit("PIPEFY_API_TOKEN vazio no .env")
    r = requests.post(URL, json={"query": query, "variables": variables or {}},
                      headers={"Authorization": f"Bearer {token}"}, timeout=60)
    if r.status_code == 401:
        sys.exit("Token recusado pelo Pipefy (401). Gere um novo token e atualize o .env.")
    r.raise_for_status()
    corpo = r.json()
    if corpo.get("errors"):
        raise RuntimeError(json.dumps(corpo["errors"], ensure_ascii=False))
    return corpo["data"]


def org_id() -> str:
    oid = os.getenv("PIPEFY_ORG_ID")
    if not oid:
        sys.exit("PIPEFY_ORG_ID vazio no .env. Rode --verificar para ver o ID.")
    return oid


def existentes(oid: str) -> tuple[dict, dict]:
    d = gql("""query($id: ID!){ organization(id:$id){ pipes{ id name } tables{ edges{ node{ id name } } } } }""",
            {"id": oid})["organization"]
    pipes = {p["name"]: p["id"] for p in d["pipes"]}
    tabelas = {e["node"]["name"]: e["node"]["id"] for e in d["tables"]["edges"]}
    return pipes, tabelas


def carregar_ids() -> dict:
    return json.loads(IDS.read_text(encoding="utf-8")) if IDS.exists() else {}


def salvar_ids(ids: dict) -> None:
    IDS.parent.mkdir(parents=True, exist_ok=True)
    IDS.write_text(json.dumps(ids, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- criação

def criar_tabela(oid: str, nome: str, campos, ids: dict, tabelas: dict) -> None:
    if nome in tabelas:
        print(f"= database '{nome}' já existe ({tabelas[nome]}), não mexi")
        tid = tabelas[nome]
    else:
        tid = gql("""mutation($i: CreateTableInput!){ createTable(input:$i){ table{ id } } }""",
                  {"i": {"organization_id": oid, "name": nome, "authorization": "write"}})["createTable"]["table"]["id"]
        print(f"+ database '{nome}' ({tid})")
    ids.setdefault("tabelas", {})[nome] = {"id": tid, "campos": ids.get("tabelas", {}).get(nome, {}).get("campos", {})}
    salvar_ids(ids)
    atuais = {f["label"]: f["id"] for f in gql(
        """query($id: ID!){ table(id:$id){ table_fields{ id label } } }""", {"id": tid})["table"]["table_fields"]}
    for rotulo, tipo, opc, obrig in campos:
        if rotulo in atuais:
            ids["tabelas"][nome]["campos"][rotulo] = atuais[rotulo]
            continue
        entrada = {"table_id": tid, "label": rotulo, "type": tipo, "required": obrig}
        if tipo == "connector":
            entrada.update(connectedRepoId=ids["tabelas"][opc]["id"], canConnectExisting=True,
                           canCreateNewConnected=False, canConnectMultiples=False)
        elif opc:
            entrada["options"] = opc
        fid = gql("""mutation($i: CreateTableFieldInput!){ createTableField(input:$i){ table_field{ id } } }""",
                  {"i": entrada})["createTableField"]["table_field"]["id"]
        ids["tabelas"][nome]["campos"][rotulo] = fid
        print(f"  + campo '{rotulo}' ({tipo})")
        salvar_ids(ids)


def criar_pipe(oid: str, ids: dict, pipes: dict) -> None:
    if PIPE in pipes:
        pid = pipes[PIPE]
        print(f"= pipe '{PIPE}' já existe ({pid}), completando o que faltar")
    else:
        pid = gql("""mutation($i: CreatePipeInput!){ createPipe(input:$i){ pipe{ id } } }""",
                  {"i": {"organization_id": oid, "name": PIPE,
                         "phases": [{"name": f, "done": f == FASE_FINAL} for f in FASES]}})["createPipe"]["pipe"]["id"]
        print(f"+ pipe '{PIPE}' ({pid})")
        # o Pipefy cria fases padrão junto com o pipe; remove as que estão vazias
        for f in gql("""query($id: ID!){ pipe(id:$id){ phases{ id name cards_count } } }""",
                     {"id": pid})["pipe"]["phases"]:
            if f["name"] not in FASES and f["cards_count"] == 0:
                gql("""mutation($i: DeletePhaseInput!){ deletePhase(input:$i){ success } }""", {"i": {"id": f["id"]}})
                print(f"  - fase padrão '{f['name']}' removida")
    p = gql("""query($id: ID!){ pipe(id:$id){ startFormPhaseId
              phases{ id name fields{ id label } } start_form_fields{ id label } labels{ id name } } }""",
            {"id": pid})["pipe"]
    fases = {f["name"]: f for f in p["phases"]}
    # a equipe precisa mover o card livremente (ex.: Respondido → Aguardando equipe se a família voltar)
    for nome, f in fases.items():
        alvos = [o["id"] for n, o in fases.items() if n != nome]
        gql("""mutation($i: UpdatePhaseJumpsInput!){ updatePhaseJumps(input:$i){ clientMutationId } }""",
            {"i": {"phaseId": f["id"], "targetPhaseIds": alvos}})
    print("  = transições liberadas entre todas as fases")
    ids["pipe"] = {"id": pid, "fases": {n: f["id"] for n, f in fases.items()},
                   "campos": ids.get("pipe", {}).get("campos", {}), "etiquetas": {}}
    salvar_ids(ids)

    for fase, campos in CARD.items():
        if fase == "Nova solicitação":
            phase_id, atuais = p["startFormPhaseId"], {f["label"]: f["id"] for f in p["start_form_fields"]}
        else:
            phase_id, atuais = fases[fase]["id"], {f["label"]: f["id"] for f in fases[fase]["fields"]}
        for rotulo, tipo, opc, obrig in campos:
            if rotulo in atuais:
                ids["pipe"]["campos"][rotulo] = atuais[rotulo]
                continue
            entrada = {"phase_id": phase_id, "label": rotulo, "type": tipo, "required": obrig}
            if tipo == "connector":
                entrada.update(connectedRepoId=ids["tabelas"][opc]["id"], canConnectExisting=True,
                               canCreateNewConnected=False, canConnectMultiples=False)
            elif opc:
                entrada["options"] = opc
            fid = gql("""mutation($i: CreatePhaseFieldInput!){ createPhaseField(input:$i){ phase_field{ id } } }""",
                      {"i": entrada})["createPhaseField"]["phase_field"]["id"]
            ids["pipe"]["campos"][rotulo] = fid
            print(f"  + [{fase}] '{rotulo}' ({tipo})")
            salvar_ids(ids)

    atuais = {l["name"]: l["id"] for l in p["labels"]}
    for nome, cor in ETIQUETAS:
        if nome not in atuais:
            atuais[nome] = gql("""mutation($i: CreateLabelInput!){ createLabel(input:$i){ label{ id } } }""",
                               {"i": {"pipe_id": pid, "name": nome, "color": cor}})["createLabel"]["label"]["id"]
            print(f"  + etiqueta '{nome}'")
        ids["pipe"]["etiquetas"][nome] = atuais[nome]
    salvar_ids(ids)


def semente(ids: dict) -> None:
    ficha = json.loads((RAIZ / "data" / "paciente-ficticio.json").read_text(encoding="utf-8"))
    cp = ids["tabelas"]["Pacientes"]["campos"]
    plano = ficha["plano_cuidados"]
    meds = "\n".join(f"{m['nome']} · {m['dose']} · {m['posologia']}" for m in ficha["medicamentos"])
    valores = {
        "Nome": ficha["nome"], "Data de nascimento": ficha["data_nascimento"], "Sexo": ficha["sexo"],
        "Prontuário": ficha["prontuario"], "Origem do encaminhamento": ficha["origem"],
        "Diagnóstico principal": ficha["diagnostico_principal"],
        "Diagnósticos secundários": "\n".join(ficha["diagnosticos_secundarios"]),
        "Comorbidades": ["HAS", "DM2"], "Tratamentos realizados": ["Quimioterapia"],
        "Sintomas e cuidados": ["Dor", "Náusea", "Constipação", "Inapetência"],
        "Dispositivos": ficha["dispositivos"], "Medicamentos": meds,
        "PPS (%)": str(ficha["pps"]), "Data do PPS": ficha["pps_data"],
        "Metas de cuidado": plano["metas"], "Diretivas antecipadas de vontade": plano["diretivas_antecipadas"],
        "Local de cuidado preferido": "Domicílio", "Orientação para intercorrências": plano["orientacao_intercorrencias"],
        "Plano atualizado em": plano["atualizado_em"], "Consentimento para compartilhar com cuidadores": "Paciente",
        "Profissional responsável": ficha["profissional_responsavel"],
        "Data do encaminhamento": ficha["data_encaminhamento"], "Código de vínculo": "HX4K9P", "Status": "Ativo",
    }
    mut = """mutation($i: CreateTableRecordInput!){ createTableRecord(input:$i){ table_record{ id } } }"""
    rid = gql(mut, {"i": {"table_id": ids["tabelas"]["Pacientes"]["id"], "title": ficha["nome"],
                          "fields_attributes": [{"field_id": cp[k], "field_value": v} for k, v in valores.items()]}}
              )["createTableRecord"]["table_record"]["id"]
    print(f"+ paciente fictícia ({rid})")
    cc = ids["tabelas"]["Cuidadores"]["campos"]
    for c in ficha["cuidadores"]:
        parentesco = "Filho(a)" if c["parentesco"] in ("Filho", "Filha") else "Outro"
        v = {"Nome": c["nome"], "Paciente": [rid], "Parentesco": parentesco, "E-mail": c["email"], "Ativo": "Sim"}
        cid = gql(mut, {"i": {"table_id": ids["tabelas"]["Cuidadores"]["id"], "title": c["nome"],
                              "fields_attributes": [{"field_id": cc[k], "field_value": x} for k, x in v.items()]}}
                  )["createTableRecord"]["table_record"]["id"]
        print(f"+ cuidador fictício {c['nome']} ({cid})")
    ids["semente"] = {"paciente": rid}
    salvar_ids(ids)


def plano() -> None:
    print(f"Database 'Pacientes': {len(PACIENTES)} campos")
    print(f"Database 'Cuidadores': {len(CUIDADORES)} campos (conectado a Pacientes)")
    print(f"Pipe '{PIPE}': {len(FASES)} fases ({' → '.join(FASES)})")
    for fase, campos in CARD.items():
        print(f"  [{fase}] " + ", ".join(c[0] for c in campos))
    print("  Etiquetas: " + ", ".join(e[0] for e in ETIQUETAS))


def main() -> None:
    a = argparse.ArgumentParser()
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--verificar", action="store_true")
    g.add_argument("--plano", action="store_true")
    g.add_argument("--criar", action="store_true")
    g.add_argument("--semente", action="store_true")
    args = a.parse_args()
    if args.plano:
        return plano()
    if args.verificar:
        d = gql("{ me { name } organizations { id name } }")
        print(f"Token OK. Usuário: {d['me']['name']}")
        for o in d["organizations"]:
            print(f"  organização {o['id']}: {o['name']}")
        return
    oid, ids = org_id(), carregar_ids()
    if args.criar:
        pipes, tabelas = existentes(oid)
        criar_tabela(oid, "Pacientes", PACIENTES, ids, tabelas)
        criar_tabela(oid, "Cuidadores", CUIDADORES, ids, tabelas)
        criar_pipe(oid, ids, pipes)
        print(f"Pronto. IDs em {IDS.relative_to(RAIZ)}")
    elif args.semente:
        semente(ids)


if __name__ == "__main__":
    main()
