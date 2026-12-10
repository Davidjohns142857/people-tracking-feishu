"""Reconcile a bounded control-homepage cycle with the existing Grokbot task."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import fcntl
import json
from pathlib import Path
import subprocess
from typing import Any

from people_intel.light_cli import _fetch

from . import validation_profile as profile
from .config import RuntimePaths, load_config
from .debug_status import _version_progress, export_control_observations
from .state import PortableState
from .tracking import control_binding


CASES = ("startup", "job_change", "no_change")
CONTROL_GATE = "grokbot_control_acceptance"
PAGES_ORIGIN = "https://davidjohns142857.github.io/people-tracking-control/"
PAGES_FILE = "repos/Davidjohns142857/people-tracking-control/contents/index.html"


def control_schedule(config: dict, state: PortableState) -> dict:
    """Temporarily check the enrolled test source on the existing host cadence."""
    schedule = config["schedule"]
    gate = state.get_meta(CONTROL_GATE)
    if (schedule.get("control_page") or {}).get("enabled") or not gate:
        return config
    if profile._time(gate["expires_at"]) <= datetime.now(timezone.utc):
        return config
    return {**config, "schedule": {**schedule, "control_page": {
        "enabled": True, "source_id": gate["source_id"], "interval_minutes": 15,
    }}}


def _routine_scan(receipt: dict, routine_id: str, source_id: str, observations: list[dict]) -> dict:
    header = receipt["routine"]
    if header["routine_id"] != routine_id or header["trigger"] != "scheduled":
        raise ValueError("control acceptance requires the original scheduled Grokbot task")
    host_run = header["run_id"]
    if not isinstance(host_run, str) or not host_run.strip() or not isinstance(header["evidence_ref"], str) or not header["evidence_ref"].strip():
        raise ValueError("a real Grokbot execution reference is required")
    fired_at = profile._time(header["triggered_at"])
    if fired_at > datetime.now(timezone.utc):
        raise ValueError("Grokbot execution cannot be in the future")
    tick = receipt["tick"]
    if tick.get("command") == "schedule-tick":
        tick = tick.get("data", {})
    host = tick.get("grokbot_host") or {}
    if (host.get("task_id"), host.get("run_id"), host.get("trigger"), host.get("provenance")) != (
        routine_id, host_run, "scheduled", "host_attestation",
    ):
        raise ValueError("Grokbot task readback and tick host attestation must refer to the same scheduled run")
    for action in tick.get("actions", []):
        if action.get("operation") != "scan_control_homepage":
            continue
        scan = action.get("result") or {}
        if (scan.get("control_source") or {}).get("source_id") != source_id:
            continue
        run_id = scan.get("tracker_run_id")
        if any(o["run_id"] == run_id and fired_at <= profile._time(o["observed_at"]) <= fired_at + timedelta(hours=2)
               for o in observations):
            return {"host_run_id": host_run, "tracker_run_id": run_id, "triggered_at": header["triggered_at"],
                    "evidence_ref": header["evidence_ref"]}
    raise ValueError("no targeted scheduled scan in this run has a matching tracker observation")


def _period_status(result: dict, scans: list[dict], observations: list[dict], reviews: dict) -> dict:
    scheduled_ids = {scan["tracker_run_id"] for scan in scans}
    observer_runs = {o["observation_id"]: o["run_id"] for o in observations}
    transport = {row["event_id"]: row for row in result["transport_reconciliation"]["results"]}
    cases = []
    for row in result["results"]:
        joined = transport.get(row["event_id"], {})
        scheduled = any(observer_runs.get(obs_id) in scheduled_ids for obs_id in joined.get("joined_observation_ids", []))
        review = reviews.get(row["event_id"])
        if row["scenario"] != "no_change" and review and review.get("disposition") == "suppress":
            status = "failed"
        elif row["status"] == "failed" or joined.get("status") == "failed":
            status = "failed"
        elif joined.get("status") == "passed" and row["status"] == "passed" and scheduled and (
            row["scenario"] == "no_change" or (review or {}).get("disposition") == "publish"
        ):
            status = "passed"
        else:
            status = "pending"
        cases.append({"scenario": row["scenario"], "event_id": row["event_id"], "status": status,
                      "scheduled_receipt_joined": scheduled, "fact_review": review,
                      "expected_version": joined.get("page_version"),
                      "failures": sorted(set(row.get("failures", []) + joined.get("failures", [])))})
    complete = tuple(row["scenario"] for row in cases) == CASES and all(row["status"] == "passed" for row in cases)
    return {"control_acceptance_ready": complete and result["acceptance_ready"], "cases": cases,
            "status": "failed" if any(row["status"] == "failed" for row in cases) else "passed" if complete else "pending"}


def _origin_matches(url: str, expected: str) -> bool:
    observed = _fetch({"url": url, "kind": "homepage"})
    if observed.status_code != 200 or observed.body is None:
        return False
    body = observed.body if isinstance(observed.body, bytes) else observed.body.encode("utf-8")
    return sha256(body).hexdigest() == expected


def _publish_action(url: str, root: Path, page: dict) -> dict:
    return {"operation": "publish_test_homepage", "audience": "developer", "url": url,
            "public_file": str(root / "public" / "index.html"), "body_sha256": page["body_sha256"],
            "page_version": page["page_version"]}


def publish_pages(action: dict, control_root: Path) -> dict:
    """Update only the dedicated synthetic page using the host's existing GitHub auth."""
    if action["url"] != PAGES_ORIGIN:
        raise ValueError("the GitHub publisher is restricted to the dedicated test homepage")
    manifest = profile._read(control_root / "manifest.json")
    if manifest["display_name"] != "[TEST] People Tracking Control — Controlled Profile":
        raise ValueError("the public GitHub fixture requires the dedicated synthetic identity")
    body = (control_root / "public" / "index.html").read_bytes()
    if sha256(body).hexdigest() != action["body_sha256"]:
        raise ValueError("controlled page changed since the publication action")
    existing = subprocess.run(["gh", "api", PAGES_FILE, "-f", "ref=main", "--method", "GET"],
                              capture_output=True, check=False, timeout=45)
    if existing.returncode:
        return {"status": "github_contents_read_blocked"}
    current = json.loads(existing.stdout)
    if base64.b64decode(current["content"]) == body:
        return {"status": "awaiting_public_readback", "wrote": False}
    payload = {"message": "Refresh synthetic control homepage", "branch": "main",
               "sha": current["sha"], "content": base64.b64encode(body).decode("ascii")}
    run = subprocess.run(["gh", "api", PAGES_FILE, "--method", "PUT", "--input", "-"],
                         input=json.dumps(payload).encode(), capture_output=True, check=False, timeout=45)
    if run.returncode:
        return {"status": "github_publish_unconfirmed"}
    return {"status": "awaiting_public_readback", "wrote": True}


def verify_cycle(
    state: PortableState, config: dict, root: Path, *, source_id: str, routine_id: str,
    advance: bool = False, receipt: dict | None = None,
) -> dict[str, Any]:
    """Import only real ledger evidence. Stage one update after each passed case."""
    control_binding(state, config, source_id)
    configured = (config["schedule"].get("control_page") or {})
    if configured.get("enabled") and configured.get("source_id") != source_id:
        raise ValueError("the original schedule already has a different enabled control page")
    exported = export_control_observations(state, config, source_id, limit=1000)
    if exported["status"] != "ready":
        return {"status": exported["status"], "actions": [], "control_acceptance_ready": False}
    registered = exported["registration"]
    url = registered["source_url"]
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / "grokbot-acceptance.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        active = state.get_meta(CONTROL_GATE)
        if advance and active and active["source_id"] != source_id and profile._time(active["expires_at"]) > datetime.now(timezone.utc):
            raise ValueError("another control acceptance run is already active")
        result = _cycle(state, root, registered, exported, url, source_id, routine_id,
                        advance=advance, receipt=receipt)
        if active and active["source_id"] == source_id and result["status"] in {"passed", "failed"}:
            state.set_meta(CONTROL_GATE, None)
        if advance and result["status"] not in {"passed", "failed"} and not configured.get("enabled"):
            if not active or profile._time(active["expires_at"]) <= datetime.now(timezone.utc):
                state.set_meta(CONTROL_GATE, {"source_id": source_id, "expires_at": (
                    datetime.now(timezone.utc) + timedelta(days=3)).isoformat()})
        return result


def _cycle(state, root, registered, exported, url, source_id, routine_id, *, advance, receipt) -> dict:
    # Create in a child so the coordinating lock does not make the initial profile nonempty.
    control = root / "profile"
    if not (control / "manifest.json").is_file():
        if not advance:
            return {"status": "not_started", "actions": [], "control_acceptance_ready": False}
        person = state.db.execute(
            "SELECT p.canonical_name FROM people p JOIN sources s USING(person_key) WHERE s.source_id=?",
            (source_id,),
        ).fetchone()["canonical_name"]
        subject = person.removeprefix("[TEST] ").removesuffix(" — Controlled Profile")
        profile.init_profile(control, subject_name=subject, public_url=url, interval_seconds=900)
    record = root / "routine-attestations.json"
    runs = profile._read(record) if record.is_file() else {"routine_id": routine_id, "scans": []}
    if runs["routine_id"] != routine_id:
        raise ValueError("acceptance is bound to the originally selected Grokbot routine")
    profile.record_registration_receipt(control, registered)
    profile.import_remote_observations(control, exported["observations"])
    profile.import_remote_transports(control, exported["transport_receipts"])
    if receipt is not None:
        scan = _routine_scan(receipt, routine_id, source_id, exported["observations"])
        if scan not in runs["scans"]:
            runs["scans"].append(scan)
        profile._write(record, runs)

    pages = profile._records(control / "page-versions.jsonl")
    events = profile._records(control / "injections.jsonl")
    if tuple(row["scenario"] for row in events) != CASES[:len(events)]:
        raise ValueError("the managed acceptance cycle has unexpected events")
    publications = {p["event_id"] for p in profile._records(control / "publications.jsonl")}
    current = pages[-1]
    actions = []
    if events and current["event_id"] not in publications:
        if _origin_matches(url, current["body_sha256"]):
            profile.record_publication_receipt(control, {
                "event_id": current["event_id"], "published_at": profile._now(), "source_url": url,
                "page_version": current["page_version"], "body_sha256": current["body_sha256"],
                "evidence_ref": "controlled-origin-http-readback:" + current["page_version"],
            })
        elif advance:
            actions.append(_publish_action(url, control, current))

    report = profile.evaluate_profile(control, evidence_source="remote", require_transport=True)
    reviews = {event["event_id"]: _version_progress(state.db, source_id, {"version": event["event_id"]})["fact_review"]
               for event in events if event["scenario"] != "no_change"}
    result = _period_status(report, runs["scans"], exported["observations"], reviews)
    if advance and len(events) < len(CASES) and all(case["status"] == "passed" for case in result["cases"]):
        if not events:
            baseline = pages[0]
            observations = {row["observation_id"]: row["decision"] for row in exported["observations"]}
            matching = [observations.get(row["observation_id"], {}) for row in exported["transport_receipts"]
                        if row["body_sha256"] == baseline["body_sha256"] and row["received_version"] == baseline["page_version"]]
            if not any(o.get("health_status") == "healthy" and o.get("status") in {"baseline", "unchanged", "changed"}
                       for o in matching):
                result["status"] = "waiting_for_baseline"
                if not _origin_matches(url, baseline["body_sha256"]):
                    actions.append(_publish_action(url, control, baseline))
            else:
                actions.append(_advance(control, url, len(events)))
        else:
            actions.append(_advance(control, url, len(events)))
    result.update(actions=actions, evidence_file=str(control / "remote-validation-result.json"),
                  scope="target roster, public bytes and target tracker ledger with host-attested scheduled executions")
    profile._write(root / "grokbot-acceptance-result.json", result)
    return result


def _advance(root: Path, url: str, index: int) -> dict:
    page = profile.advance_profile(root, scenario=CASES[index])
    return _publish_action(url, root, page)


def add_parser(commands) -> None:
    parser = commands.add_parser("grokbot-acceptance", help="reconcile actual Grokbot control-page runs")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--routine-id", required=True)
    parser.add_argument("--run-receipt", type=Path)
    parser.add_argument("--advance", action="store_true", help="stage only the next synthetic test version")
    parser.add_argument("--publish-github-pages", action="store_true", help="use existing gh auth for the dedicated synthetic Pages site")


def command(args, paths: RuntimePaths) -> dict:
    config = load_config(paths)
    root = args.root.resolve()
    if root == paths.config_root.resolve() or root == paths.state_root.resolve():
        raise ValueError("control acceptance requires an isolated evidence directory")
    receipt = None
    if args.run_receipt:
        if args.run_receipt.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("control run receipt is too large")
        receipt = json.loads(args.run_receipt.read_text(encoding="utf-8"))
    state = PortableState(paths.database)
    try:
        result = verify_cycle(state, config, root, source_id=args.source_id, routine_id=args.routine_id,
                              advance=args.advance, receipt=receipt)
        if args.publish_github_pages and result["actions"]:
            try:
                result["publication"] = publish_pages(result["actions"][0], root / "profile")
            except (OSError, subprocess.TimeoutExpired):
                result["publication"] = {"status": "github_publish_unavailable"}
            profile._write(root / "grokbot-acceptance-result.json", result)
        return result
    finally:
        state.close()
