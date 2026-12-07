"""Pipefy client used by the bot (reads the IDs from config/pipefy_ids.json)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests

URL = "https://api.pipefy.com/graphql"
DEFAULT_IDS = Path(__file__).resolve().parents[1] / "config" / "pipefy_ids.json"


class PipefyError(RuntimeError):
    pass


@dataclass
class Patient:
    record_id: str
    fields: dict  # label -> value (text or list)

    @property
    def name(self) -> str:
        return self.fields.get("Name", "")

    @property
    def first_name(self) -> str:
        return self.name.split()[0] if self.name else ""

    @property
    def record_number(self) -> str:
        return self.fields.get("Record number", self.record_id)

    @property
    def active(self) -> bool:
        return self.fields.get("Status") == "Active"

    @property
    def consent_ok(self) -> bool:
        return self.fields.get("Consent to share with caregivers") in ("Patient", "Legal representative")

    @property
    def crisis_plan(self) -> str:
        return self.fields.get("Crisis plan", "")

    def context(self) -> str:
        """Chart summary for the card and the AI (no detailed diagnosis)."""
        parts = []
        if self.fields.get("Medications"):
            parts.append("Medications: " + "; ".join(
                l.strip() for l in self.fields["Medications"].splitlines() if l.strip()))
        dev = self.fields.get("Devices")
        if dev:
            parts.append("Devices: " + (", ".join(dev) if isinstance(dev, list) else str(dev)))
        if self.fields.get("Symptoms and care"):
            s = self.fields["Symptoms and care"]
            parts.append("Symptoms followed: " + (", ".join(s) if isinstance(s, list) else str(s)))
        return "\n".join(parts)


@dataclass
class Caregiver:
    record_id: str
    name: str
    telegram_id: str | None
    email: str | None
    active: bool
    patient_ids: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"name": self.name, "telegram_id": self.telegram_id, "email": self.email, "active": self.active}


def _value(f: dict):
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
    def __init__(self, token: str | None = None, ids_path: Path = DEFAULT_IDS):
        self.token = token or os.environ["PIPEFY_API_TOKEN"]
        self.ids = json.loads(Path(ids_path).read_text(encoding="utf-8"))
        self.org_id = os.environ.get("PIPEFY_ORG_ID", "")

    # ------------------------------------------------------------ base

    def gql(self, query: str, variables: dict | None = None) -> dict:
        r = requests.post(URL, json={"query": query, "variables": variables or {}},
                          headers={"Authorization": f"Bearer {self.token}"}, timeout=60)
        r.raise_for_status()
        body = r.json()
        if body.get("errors"):
            raise PipefyError(json.dumps(body["errors"], ensure_ascii=False))
        return body["data"]

    def _table(self, name: str) -> tuple[str, dict]:
        t = self.ids["tables"][name]
        return t["id"], t["fields"]

    def _records(self, table: str) -> list[tuple[str, str, dict]]:
        """(id, title, {label: value}) for every record in the table."""
        tid, fields = self._table(table)
        by_id = {v: k for k, v in fields.items()}
        out, after = [], None
        while True:
            d = self.gql("""query($t: ID!, $a: String){ table_records(table_id:$t, first:50, after:$a){
                pageInfo{ hasNextPage endCursor }
                edges{ node{ id title record_fields{ field{ id } value array_value } } } } }""",
                         {"t": tid, "a": after})["table_records"]
            for e in d["edges"]:
                n = e["node"]
                vals = {by_id.get(f["field"]["id"], f["field"]["id"]): _value(f) for f in n["record_fields"]}
                out.append((n["id"], n["title"], vals))
            if not d["pageInfo"]["hasNextPage"]:
                return out
            after = d["pageInfo"]["endCursor"]

    # ------------------------------------------------------------ patients and caregivers

    def patient_by_code(self, code: str) -> Patient | None:
        code = code.strip().upper()
        for rid, _, vals in self._records("Patients"):
            if str(vals.get("Link code", "")).strip().upper() == code:
                return Patient(rid, vals)
        return None

    def patient(self, record_id: str) -> Patient:
        for rid, _, vals in self._records("Patients"):
            if rid == str(record_id):
                return Patient(rid, vals)
        raise PipefyError(f"patient {record_id} not found")

    def caregivers(self, patient_id: str | None = None) -> list[Caregiver]:
        out = []
        for rid, title, vals in self._records("Caregivers"):
            pats = vals.get("Patient") or []
            pats = [str(p) for p in (pats if isinstance(pats, list) else [pats])]
            c = Caregiver(rid, vals.get("Name") or title, vals.get("Telegram chat_id") or None,
                          vals.get("Email") or None, vals.get("Active") == "Yes", pats)
            if patient_id is None or str(patient_id) in pats:
                out.append(c)
        return out

    def caregiver_by_chat(self, chat_id: str) -> Caregiver | None:
        for c in self.caregivers():
            if c.telegram_id == str(chat_id) and c.active:
                return c
        return None

    def link_caregiver(self, patient: Patient, name: str, chat_id: str) -> Caregiver:
        """Reuses the record with the same name (no Telegram yet) or creates a new one."""
        tid, fields = self._table("Caregivers")
        now = datetime.now(timezone.utc)
        for c in self.caregivers(patient.record_id):
            if c.name.strip().lower() == name.strip().lower() and not c.telegram_id:
                for label, val in (("Telegram chat_id", str(chat_id)), ("Active", "Yes"),
                                   ("Linked on", now.date().isoformat()),
                                   ("Terms accepted at", now.isoformat())):
                    self.gql("""mutation($i: SetTableRecordFieldValueInput!){
                        setTableRecordFieldValue(input:$i){ table_record{ id } } }""",
                             {"i": {"table_record_id": c.record_id, "field_id": fields[label], "value": val}})
                c.telegram_id, c.active = str(chat_id), True
                return c
        values = {"Name": name, "Patient": [patient.record_id], "Telegram chat_id": str(chat_id),
                  "Active": "Yes", "Linked on": now.date().isoformat(), "Terms accepted at": now.isoformat()}
        rid = self.gql("""mutation($i: CreateTableRecordInput!){ createTableRecord(input:$i){ table_record{ id } } }""",
                       {"i": {"table_id": tid, "title": name,
                              "fields_attributes": [{"field_id": fields[k], "field_value": v} for k, v in values.items()]}}
                       )["createTableRecord"]["table_record"]["id"]
        return Caregiver(rid, name, str(chat_id), None, True, [patient.record_id])

    # ------------------------------------------------------------ cards

    def create_card(self, title: str, values: dict, labels: list[str] = ()) -> str:
        fields = self.ids["pipe"]["fields"]
        attrs = [{"field_id": fields[k], "field_value": v} for k, v in values.items() if v not in (None, "", [])]
        label_ids = [self.ids["pipe"]["labels"][l] for l in labels if l in self.ids["pipe"]["labels"]]
        return self.gql("""mutation($i: CreateCardInput!){ createCard(input:$i){ card{ id } } }""",
                        {"i": {"pipe_id": self.ids["pipe"]["id"], "title": title,
                               "fields_attributes": attrs, "label_ids": label_ids}})["createCard"]["card"]["id"]

    def move_card(self, card_id: str, phase: str) -> None:
        self.gql("""mutation($i: MoveCardToPhaseInput!){ moveCardToPhase(input:$i){ card{ id } } }""",
                 {"i": {"card_id": card_id, "destination_phase_id": self.ids["pipe"]["phases"][phase]}})

    def update_field(self, card_id: str, label: str, value) -> None:
        self.gql("""mutation($i: UpdateCardFieldInput!){ updateCardField(input:$i){ success } }""",
                 {"i": {"card_id": card_id, "field_id": self.ids["pipe"]["fields"][label], "new_value": value}})

    def cards_in_phase(self, phase: str) -> list[dict]:
        """[{id, title, fields:{label: value}}] for the cards in a phase."""
        by_id = {v: k for k, v in self.ids["pipe"]["fields"].items()}
        d = self.gql("""query($id: ID!){ phase(id:$id){ cards(first:50){ edges{ node{
                id title fields{ field{ id } value array_value } } } } } }""",
                     {"id": self.ids["pipe"]["phases"][phase]})["phase"]["cards"]["edges"]
        return [{"id": e["node"]["id"], "title": e["node"]["title"],
                 "fields": {by_id.get(f["field"]["id"], f["field"]["id"]): _value(f) for f in e["node"]["fields"]}}
                for e in d]

    def upload_attachment(self, file_name: str, content: bytes, content_type: str) -> str:
        """Uploads a file to Pipefy and returns the path to use in an attachment field."""
        url = self.gql("""mutation($i: CreatePresignedUrlInput!){ createPresignedUrl(input:$i){ url } }""",
                       {"i": {"organizationId": self.org_id, "fileName": file_name}})["createPresignedUrl"]["url"]
        r = requests.put(url, data=content, headers={"Content-Type": content_type}, timeout=120)
        r.raise_for_status()
        # the field expects the object path, without domain or query string
        return url.split("?")[0].split(".amazonaws.com/", 1)[-1]

    # ------------------------------------------------------------ open requests

    def open_cards(self, patient_id: str, final_phase: str = "Resolved") -> list[dict]:
        """The patient's requests that are not resolved yet, newest first.
        [{id, rid, subject, phase, attachments:[path]}]"""
        by_id = {v: k for k, v in self.ids["pipe"]["fields"].items()}
        phases = self.gql("""query($id: ID!){ pipe(id:$id){ phases{ name cards(first:50){ edges{ node{
                id fields{ field{ id } value array_value } } } } } } }""",
                          {"id": self.ids["pipe"]["id"]})["pipe"]["phases"]
        out = []
        for ph in phases:
            if ph["name"] == final_phase:
                continue
            for e in ph["cards"]["edges"]:
                fields = {by_id.get(x["field"]["id"], x["field"]["id"]): _value(x) for x in e["node"]["fields"]}
                pats = fields.get("Patient") or []
                pats = [str(p) for p in (pats if isinstance(pats, list) else [pats])]
                if str(patient_id) not in pats:
                    continue
                code = str(fields.get("Request code") or e["node"]["id"])
                rid, _, subject = code.partition(" · ")
                att = fields.get("Attachments") or []
                att = [m.group(1) for a in (att if isinstance(att, list) else [att])
                       if (m := re.search(r"(orgs/[^?\s\"]+)", str(a)))]
                out.append({"id": e["node"]["id"], "rid": rid, "subject": subject or "(no subject)",
                            "phase": ph["name"], "attachments": att})
        return sorted(out, key=lambda c: int(c["id"]), reverse=True)

    def comment(self, card_id: str, text: str) -> None:
        for i in range(0, len(text), 1000):  # Pipefy limits comments to 1000 characters
            self.gql("""mutation($i: CreateCommentInput!){ createComment(input:$i){ comment{ id } } }""",
                     {"i": {"card_id": card_id, "text": text[i:i + 1000]}})
