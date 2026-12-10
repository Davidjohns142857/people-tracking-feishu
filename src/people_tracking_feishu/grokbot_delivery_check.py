"""Verify read-back evidence for an isolated Grokbot weekly delivery."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from .config import RuntimePaths, load_config
from .validation_profile import _time


def _destination(config: dict, audience: str, kind: str) -> dict:
    return ((config.get("outputs") or {}).get(audience) or {}).get(kind) or {}


def verify_delivery(sandbox: RuntimePaths, production: RuntimePaths, receipt: dict) -> dict:
    if (sandbox.config_root.resolve() == production.config_root.resolve()
            or sandbox.database.resolve() == production.database.resolve()):
        raise ValueError("weekly verification requires separate sandbox configuration and database")
    prod = load_config(production)
    test = load_config(sandbox)
    message = _destination(test, "public", "message")
    document = _destination(test, "public", "document")
    folder = document.get("folder_token")
    group = message.get("target_id")
    if (message.get("enabled") is not True or message.get("target_kind") != "chat"
            or not isinstance(group, str) or not group.startswith("oc_")
            or not isinstance(folder, str) or not folder):
        raise ValueError("sandbox weekly verification requires a fixed test chat and test document folder")
    for audience in ("public", "developer"):
        if (group == _destination(prod, audience, "message").get("target_id")
                or folder == _destination(prod, audience, "document").get("folder_token")):
            raise ValueError("sandbox delivery target overlaps a production output")
    old = prod.get("master_database") or {}
    isolated = test.get("master_database") or {}
    if any(old.get(key) and old[key] == isolated.get(key) for key in ("authoritative_source_ref", "url")):
        raise ValueError("sandbox uses a production roster reference")
    required = {"report_key", "doc_url", "message_id", "folder_token", "target_id",
                "documents", "messages", "observed_at", "evidence_ref"}
    if not isinstance(receipt, dict) or set(receipt) != required or any(
        not isinstance(receipt[key], str) or not receipt[key].strip()
        for key in required - {"documents", "messages"}
    ):
        raise ValueError("expected complete sandbox document and message readback receipt")
    if (receipt["target_id"], receipt["folder_token"]) != (group, folder):
        raise ValueError("readback destination does not match the sandbox")
    if any(type(receipt[k]) is not int or receipt[k] != 1 for k in ("documents", "messages")):
        raise ValueError("sandbox replay must leave exactly one document and one notification")
    if _time(receipt["observed_at"]) > datetime.now(timezone.utc):
        raise ValueError("sandbox delivery readback cannot be in the future")
    with sqlite3.connect(sandbox.database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        row = db.execute(
            """SELECT d.doc_url,d.message_id,r.completed_at
               FROM report_ledger r JOIN delivery_outbox d USING(report_key)
               WHERE r.report_key=? AND r.audience='public' AND r.output_kind='weekly'
               AND r.status='completed' AND d.status='completed'
               AND EXISTS(SELECT 1 FROM report_items i WHERE i.report_key=r.report_key)""",
            (receipt["report_key"],),
        ).fetchall()
    if (len(row) != 1 or row[0][:2] != (receipt["doc_url"], receipt["message_id"])
            or _time(receipt["observed_at"]) < _time(row[0][2])):
        raise ValueError("readback does not match one completed, nonempty sandbox weekly delivery")
    return {"status": "passed", "report_key": receipt["report_key"],
            "evidence_ref": receipt["evidence_ref"], "scope": "isolated delivery ledger and host readback",
            "production_verified": False}


def add_parser(commands) -> None:
    parser = commands.add_parser("grokbot-delivery-check", help="check isolated weekly delivery and replay evidence")
    parser.add_argument("--sandbox-config-root", required=True, type=Path)
    parser.add_argument("--sandbox-state-root", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)


def command(args, paths: RuntimePaths) -> dict:
    config, state = args.sandbox_config_root.resolve(), args.sandbox_state_root.resolve()
    sandbox = RuntimePaths(config, state, config / "config.json", state / "people-tracking.sqlite3",
                           state / "reports", config / "install-state.json")
    if args.receipt.stat().st_size > 16384:
        raise ValueError("sandbox delivery receipt is too large")
    return verify_delivery(sandbox, paths, json.loads(args.receipt.read_text(encoding="utf-8")))
