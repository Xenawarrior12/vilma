"""Builds in Pipefy the structure described in docs/pipefy-model.md.

    .venv/bin/python scripts/pipefy_setup.py --check    # tests the token and lists organizations
    .venv/bin/python scripts/pipefy_setup.py --plan     # shows what will be created, without creating
    .venv/bin/python scripts/pipefy_setup.py --create   # creates it (skips what already exists by name)
    .venv/bin/python scripts/pipefy_setup.py --seed     # creates the fictional patient and 2 caregivers

Reads PIPEFY_API_TOKEN and PIPEFY_ORG_ID from .env. Saves the IDs to config/pipefy_ids.json.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
URL = "https://api.pipefy.com/graphql"
IDS = ROOT / "config" / "pipefy_ids.json"

PIPE = "Care Hub"
PHASES = ["New request", "Waiting for team", "In progress", "Waiting for family",
          "Lab results under review", "Call scheduled", "Answered", "Resolved"]
FINAL_PHASE = "Resolved"

URGENCY = ["🔴 Urgent now", "🟡 Today", "🟢 Can wait"]
OWNERS = ["Nursing", "Physician", "Nutrition", "Psychology", "Social work", "Chaplaincy", "Administrative"]
TYPES = ["Symptom", "Medication", "Nutrition", "Device", "Lab tests", "Caregiver support",
         "Talk with the team", "Administrative", "Other"]
YES_NO = ["Yes", "No"]

# (label, type, options, required)
PATIENTS = [
    ("Name", "short_text", None, True),
    ("Date of birth", "date", None, True),
    ("Sex", "select", ["F", "M", "Other"], False),
    ("Record number", "short_text", None, True),
    ("Referred by", "short_text", None, False),
    ("Primary diagnosis", "short_text", None, True),
    ("Secondary diagnoses", "long_text", None, False),
    ("Comorbidities", "checklist_vertical",
     ["Hypertension", "Type 2 diabetes", "COPD", "Heart failure", "Chronic kidney disease", "Other"], False),
    ("Past treatments", "checklist_vertical", ["Chemotherapy", "Radiotherapy", "Surgery", "Immunotherapy"], False),
    ("Symptoms and care", "checklist_vertical",
     ["Pain", "Nausea", "Constipation", "Loss of appetite", "Breathlessness", "Skin lesions", "Other"], False),
    ("Devices", "checklist_vertical",
     ["Gastrostomy", "Tracheostomy", "Urinary catheter", "Feeding tube", "Colostomy", "Oxygen"], False),
    ("Medications", "long_text", None, False),
    ("PPS (%)", "number", None, False),
    ("PPS date", "date", None, False),
    ("Goals of care", "long_text", None, True),
    ("Advance directives", "long_text", None, False),
    ("Preferred place of care", "select", ["Home", "Hospital", "Hospice", "Not decided"], False),
    ("Crisis plan", "long_text", None, True),
    ("Plan updated on", "date", None, True),
    ("Consent to share with caregivers", "select", ["Patient", "Legal representative", "Pending"], True),
    ("Closing message", "long_text", None, False),
    ("Attending clinician", "short_text", None, True),
    ("Referral date", "date", None, True),
    ("Link code", "short_text", None, True),
    ("Status", "select", ["Active", "Discharged", "Deceased", "Suspended"], True),
]
CAREGIVERS = [
    ("Name", "short_text", None, True),
    ("Patient", "connector", "Patients", True),
    ("Telegram chat_id", "short_text", None, False),
    ("Relationship", "select", ["Child", "Spouse", "Sibling", "Hired caregiver", "Other"], False),
    ("Email", "email", None, False),
    ("Active", "select", YES_NO, True),
    ("Linked on", "date", None, False),
    ("Terms accepted at", "datetime", None, False),
]
# card fields, by phase ("New request" = start form)
CARD = {
    "New request": [
        ("Request code", "short_text", None, False),
        ("Patient", "connector", "Patients", True),
        ("Requesting caregiver", "connector", "Caregivers", False),
        ("Source", "select", ["Family", "Team"], True),
        ("Suggested type", "select", TYPES, False),
        ("Original message", "long_text", None, False),
        ("AI summary", "long_text", None, False),
        ("Chart context", "long_text", None, False),
        ("Attachments", "attachment", None, False),
        ("Urgency set by family", "select", URGENCY, False),
        ("Suggested owner (AI)", "select", OWNERS, False),
    ],
    "Waiting for team": [
        ("Urgency reviewed by team", "select", URGENCY, False),
        ("Assigned owner", "select", OWNERS, False),
    ],
    "In progress": [
        ("Answer to family", "long_text", None, False),
        ("Prefer a live conversation", "radio_horizontal", YES_NO, False),
        ("Team request to family", "long_text", None, False),
        ("Lab tests requested", "long_text", None, False),
    ],
    "Lab results under review": [
        ("Possible missing results (AI)", "long_text", None, False),
    ],
    "Call scheduled": [
        ("Call time", "datetime", None, False),
        ("Calendar event", "short_text", None, False),
        ("Call link", "short_text", None, False),
    ],
    "Answered": [
        ("Delivered to caregivers at", "datetime", None, False),
    ],
}
LABELS = [("🔴 Urgent", "#C23A2B"), ("🟡 Today", "#C98A0C"), ("🟢 Can wait", "#3D8A55"),
          ("Team request", "#69306D"), ("Lab tests", "#A5668B")]


# ---------------------------------------------------------------- API

def gql(query: str, variables: dict | None = None) -> dict:
    token = os.getenv("PIPEFY_API_TOKEN")
    if not token:
        sys.exit("PIPEFY_API_TOKEN is empty in .env")
    r = requests.post(URL, json={"query": query, "variables": variables or {}},
                      headers={"Authorization": f"Bearer {token}"}, timeout=60)
    if r.status_code == 401:
        sys.exit("Pipefy rejected the token (401). Create a new one and update .env.")
    r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        raise RuntimeError(json.dumps(body["errors"], ensure_ascii=False))
    return body["data"]


def org_id() -> str:
    oid = os.getenv("PIPEFY_ORG_ID")
    if not oid:
        sys.exit("PIPEFY_ORG_ID is empty in .env. Run --check to see the ID.")
    return oid


def existing(oid: str) -> tuple[dict, dict]:
    d = gql("""query($id: ID!){ organization(id:$id){ pipes{ id name } tables{ edges{ node{ id name } } } } }""",
            {"id": oid})["organization"]
    pipes = {p["name"]: p["id"] for p in d["pipes"]}
    tables = {e["node"]["name"]: e["node"]["id"] for e in d["tables"]["edges"]}
    return pipes, tables


def load_ids() -> dict:
    return json.loads(IDS.read_text(encoding="utf-8")) if IDS.exists() else {}


def save_ids(ids: dict) -> None:
    IDS.parent.mkdir(parents=True, exist_ok=True)
    IDS.write_text(json.dumps(ids, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- create

def create_table(oid: str, name: str, fields, ids: dict, tables: dict) -> None:
    if name in tables:
        print(f"= database '{name}' already exists ({tables[name]}), left as is")
        tid = tables[name]
    else:
        tid = gql("""mutation($i: CreateTableInput!){ createTable(input:$i){ table{ id } } }""",
                  {"i": {"organization_id": oid, "name": name, "authorization": "write"}})["createTable"]["table"]["id"]
        print(f"+ database '{name}' ({tid})")
    ids.setdefault("tables", {})[name] = {"id": tid, "fields": ids.get("tables", {}).get(name, {}).get("fields", {})}
    save_ids(ids)
    current = {f["label"]: f["id"] for f in gql(
        """query($id: ID!){ table(id:$id){ table_fields{ id label } } }""", {"id": tid})["table"]["table_fields"]}
    for label, kind, opts, req in fields:
        if label in current:
            ids["tables"][name]["fields"][label] = current[label]
            continue
        inp = {"table_id": tid, "label": label, "type": kind, "required": req}
        if kind == "connector":
            inp.update(connectedRepoId=ids["tables"][opts]["id"], canConnectExisting=True,
                       canCreateNewConnected=False, canConnectMultiples=False)
        elif opts:
            inp["options"] = opts
        fid = gql("""mutation($i: CreateTableFieldInput!){ createTableField(input:$i){ table_field{ id } } }""",
                  {"i": inp})["createTableField"]["table_field"]["id"]
        ids["tables"][name]["fields"][label] = fid
        print(f"  + field '{label}' ({kind})")
        save_ids(ids)


def create_pipe(oid: str, ids: dict, pipes: dict) -> None:
    if PIPE in pipes:
        pid = pipes[PIPE]
        print(f"= pipe '{PIPE}' already exists ({pid}), adding what is missing")
    else:
        pid = gql("""mutation($i: CreatePipeInput!){ createPipe(input:$i){ pipe{ id } } }""",
                  {"i": {"organization_id": oid, "name": PIPE,
                         "phases": [{"name": f, "done": f == FINAL_PHASE} for f in PHASES]}})["createPipe"]["pipe"]["id"]
        print(f"+ pipe '{PIPE}' ({pid})")
        # Pipefy creates default phases with the pipe; remove the empty ones
        for f in gql("""query($id: ID!){ pipe(id:$id){ phases{ id name cards_count } } }""",
                     {"id": pid})["pipe"]["phases"]:
            if f["name"] not in PHASES and f["cards_count"] == 0:
                gql("""mutation($i: DeletePhaseInput!){ deletePhase(input:$i){ success } }""", {"i": {"id": f["id"]}})
                print(f"  - default phase '{f['name']}' removed")
    p = gql("""query($id: ID!){ pipe(id:$id){ startFormPhaseId
              phases{ id name fields{ id label } } start_form_fields{ id label } labels{ id name } } }""",
            {"id": pid})["pipe"]
    phases = {f["name"]: f for f in p["phases"]}
    # the team must move cards freely (e.g. Answered → Waiting for team when the family writes back)
    for name, f in phases.items():
        targets = [o["id"] for n, o in phases.items() if n != name]
        gql("""mutation($i: UpdatePhaseJumpsInput!){ updatePhaseJumps(input:$i){ clientMutationId } }""",
            {"i": {"phaseId": f["id"], "targetPhaseIds": targets}})
    print("  = moves allowed between all phases")
    ids["pipe"] = {"id": pid, "phases": {n: f["id"] for n, f in phases.items()},
                   "fields": ids.get("pipe", {}).get("fields", {}), "labels": {}}
    save_ids(ids)

    for phase, fields in CARD.items():
        if phase == "New request":
            phase_id, current = p["startFormPhaseId"], {f["label"]: f["id"] for f in p["start_form_fields"]}
        else:
            phase_id, current = phases[phase]["id"], {f["label"]: f["id"] for f in phases[phase]["fields"]}
        for label, kind, opts, req in fields:
            if label in current:
                ids["pipe"]["fields"][label] = current[label]
                continue
            inp = {"phase_id": phase_id, "label": label, "type": kind, "required": req}
            if kind == "connector":
                inp.update(connectedRepoId=ids["tables"][opts]["id"], canConnectExisting=True,
                           canCreateNewConnected=False, canConnectMultiples=False)
            elif opts:
                inp["options"] = opts
            fid = gql("""mutation($i: CreatePhaseFieldInput!){ createPhaseField(input:$i){ phase_field{ id } } }""",
                      {"i": inp})["createPhaseField"]["phase_field"]["id"]
            ids["pipe"]["fields"][label] = fid
            print(f"  + [{phase}] '{label}' ({kind})")
            save_ids(ids)

    current = {l["name"]: l["id"] for l in p["labels"]}
    for name, color in LABELS:
        if name not in current:
            current[name] = gql("""mutation($i: CreateLabelInput!){ createLabel(input:$i){ label{ id } } }""",
                                {"i": {"pipe_id": pid, "name": name, "color": color}})["createLabel"]["label"]["id"]
            print(f"  + label '{name}'")
        ids["pipe"]["labels"][name] = current[name]
    save_ids(ids)


def seed(ids: dict) -> None:
    chart = json.loads((ROOT / "data" / "sample-patient.json").read_text(encoding="utf-8"))
    fp = ids["tables"]["Patients"]["fields"]
    plan = chart["care_plan"]
    meds = "\n".join(f"{m['name']} · {m['dose']} · {m['schedule']}" for m in chart["medications"])
    values = {
        "Name": chart["name"], "Date of birth": chart["birth_date"], "Sex": chart["sex"],
        "Record number": chart["record_number"], "Referred by": chart["referred_by"],
        "Primary diagnosis": chart["primary_diagnosis"],
        "Secondary diagnoses": "\n".join(chart["secondary_diagnoses"]),
        "Comorbidities": ["Hypertension", "Type 2 diabetes"], "Past treatments": ["Chemotherapy"],
        "Symptoms and care": ["Pain", "Nausea", "Constipation", "Loss of appetite"],
        "Devices": chart["devices"], "Medications": meds,
        "PPS (%)": str(chart["pps"]), "PPS date": chart["pps_date"],
        "Goals of care": plan["goals"], "Advance directives": plan["advance_directives"],
        "Preferred place of care": "Home", "Crisis plan": plan["crisis_plan"],
        "Plan updated on": plan["updated_at"], "Consent to share with caregivers": "Patient",
        "Attending clinician": chart["attending_clinician"],
        "Referral date": chart["referral_date"], "Link code": "HX4K9P", "Status": "Active",
    }
    mut = """mutation($i: CreateTableRecordInput!){ createTableRecord(input:$i){ table_record{ id } } }"""
    rid = gql(mut, {"i": {"table_id": ids["tables"]["Patients"]["id"], "title": chart["name"],
                          "fields_attributes": [{"field_id": fp[k], "field_value": v} for k, v in values.items()]}}
              )["createTableRecord"]["table_record"]["id"]
    print(f"+ fictional patient ({rid})")
    fc = ids["tables"]["Caregivers"]["fields"]
    for c in chart["caregivers"]:
        v = {"Name": c["name"], "Patient": [rid], "Relationship": c["relationship"], "Email": c["email"], "Active": "Yes"}
        cid = gql(mut, {"i": {"table_id": ids["tables"]["Caregivers"]["id"], "title": c["name"],
                              "fields_attributes": [{"field_id": fc[k], "field_value": x} for k, x in v.items()]}}
                  )["createTableRecord"]["table_record"]["id"]
        print(f"+ fictional caregiver {c['name']} ({cid})")
    ids["seed"] = {"patient": rid}
    save_ids(ids)


def plan() -> None:
    print(f"Database 'Patients': {len(PATIENTS)} fields")
    print(f"Database 'Caregivers': {len(CAREGIVERS)} fields (connected to Patients)")
    print(f"Pipe '{PIPE}': {len(PHASES)} phases ({' → '.join(PHASES)})")
    for phase, fields in CARD.items():
        print(f"  [{phase}] " + ", ".join(c[0] for c in fields))
    print("  Labels: " + ", ".join(e[0] for e in LABELS))


def main() -> None:
    a = argparse.ArgumentParser()
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--plan", action="store_true")
    g.add_argument("--create", action="store_true")
    g.add_argument("--seed", action="store_true")
    args = a.parse_args()
    if args.plan:
        return plan()
    if args.check:
        d = gql("{ me { name } organizations { id name } }")
        print(f"Token OK. User: {d['me']['name']}")
        for o in d["organizations"]:
            print(f"  organization {o['id']}: {o['name']}")
        return
    oid, ids = org_id(), load_ids()
    if args.create:
        pipes, tables = existing(oid)
        create_table(oid, "Patients", PATIENTS, ids, tables)
        create_table(oid, "Caregivers", CAREGIVERS, ids, tables)
        create_pipe(oid, ids, pipes)
        print(f"Done. IDs in {IDS.relative_to(ROOT)}")
    elif args.seed:
        seed(ids)


if __name__ == "__main__":
    main()
