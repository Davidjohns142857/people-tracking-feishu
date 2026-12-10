"""Bounded public conference checks for a curated list of tracked people."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import re
import unicodedata
from urllib.parse import urlparse

from .state import stable_hash


SCHEMA = "people-tracking-conference-watch-v1"
STATUSES = {"accepted", "oral", "spotlight", "award", "published"}
RESULTS = {"searched", "no_result", "search_unavailable"}


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("conference window time must be an ISO timestamp")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("conference window times require a time zone")
    return result.astimezone(timezone.utc)


def validate_windows(value, validate_url):
    if not isinstance(value, list) or len(value) > 8:
        raise ValueError("conference_watch must be a list of at most eight windows")
    seen = set()
    for row in value:
        fields = {"key", "label", "starts_at", "ends_at", "source_urls", "person_keys"}
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError("conference window must contain key, label, starts_at, ends_at, source_urls and person_keys")
        key = row["key"]
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9-]{1,48}", key) or key in seen:
            raise ValueError("conference window keys must be unique short slugs")
        seen.add(key)
        _text(row["label"], 100)
        start, end = _timestamp(row["starts_at"]), _timestamp(row["ends_at"])
        if not timedelta(0) < end - start <= timedelta(days=14):
            raise ValueError("conference windows must span at most 14 days")
        for field, maximum in (("source_urls", 5), ("person_keys", 40)):
            items = row[field]
            if not isinstance(items, list) or not 1 <= len(items) <= maximum or any(not isinstance(x, str) for x in items) or len(set(items)) != len(items):
                raise ValueError(f"conference {field} must contain 1 to {maximum} unique strings")
        for source in row["source_urls"]:
            validate_url(source, name="conference_watch.source_urls")
            if urlparse(source).scheme != "https":
                raise ValueError("conference official sources must use HTTPS")
        if any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", person) for person in row["person_keys"]):
            raise ValueError("conference person_keys must be stable tracking IDs")


def _active_windows(config, now):
    for row in config.get("conference_watch", []):
        if _timestamp(row["starts_at"]) <= now < _timestamp(row["ends_at"]):
            yield row


def _people(state, keys):
    selected = set(keys)
    people = []
    for person in state.tracker.list_people():
        if person["person_key"] not in selected or person["canonical_name"].upper().startswith("[TEST] "):
            continue
        enabled = [source for source in person["sources"] if source["tracking_enabled"]]
        if enabled:
            people.append((person, enabled))
    return people


def accelerated_homepages(state, config, *, now):
    """At most 12 healthy, allowlisted Homepages per visit, two per host."""
    if not config.get("conference_watch"):
        return []
    selected = {key for window in _active_windows(config, now) for key in window["person_keys"]}
    if not selected:
        return []
    queued = state.get_meta("network_recovery_queue", {})
    candidates = [
        source
        for _, sources in _people(state, selected)
        for source in sources
        if source["kind"] == "homepage" and source["health_status"] == "healthy"
        and source.get("last_checked_at")
        and _timestamp(source["last_checked_at"]) <= now - timedelta(hours=12)
        and (queued.get(source["source_id"]) or {}).get("status") not in {"pending", "needs_attention"}
    ]
    result, host_counts = [], {}
    for source in sorted(candidates, key=lambda row: (row["last_checked_at"], row["source_id"])):
        host = urlparse(source["url"]).hostname
        if host_counts.get(host, 0) >= 2:
            continue
        host_counts[host] = host_counts.get(host, 0) + 1
        result.append(source["source_id"])
        if len(result) == 12:
            break
    return result


def _signature(value):
    return stable_hash(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")), 64)


def prepare_watch(state, config, *, now):
    """One frozen, bounded official-source check per active window and UTC date."""
    for window in _active_windows(config, now):
        key = f"conference-watch:{window['key']}:{now.date().isoformat()}"
        saved = state.get_meta(key)
        window_hash = _signature(window)
        if saved and saved["window_hash"] == window_hash:
            if saved.get("completed"):
                continue
            return saved["request"]
        people = [{
            "person_key": person["person_key"], "canonical_name": person["canonical_name"],
            "aliases": person["aliases"][:6],
            "source_urls": [source["url"] for source in sources][:8],
        } for person, sources in _people(state, window["person_keys"])]
        if not people:
            continue
        request = {
            "schema_version": SCHEMA, "request_id": key, "window": window,
            "people": people,
            "finding_fields": ["title", "status", "source_url", "evidence_quote", "identity_evidence", "event_date"],
            "allowed_statuses": sorted(STATUSES),
            "result_statuses": sorted(RESULTS),
            "max_findings_per_person": 3,
        }
        request["evidence_hash"] = _signature(request)
        state.set_meta(key, {"window_hash": window_hash, "request": request, "completed": False})
        return request
    return None


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or any(ord(ch) < 32 for ch in value):
        raise ValueError("conference text field is required and must fit the request length")
    return " ".join(value.split())


def _checked_findings(row, official_urls, now):
    if set(row) != {"person_key", "status", "findings"} or row["status"] not in sorted(RESULTS):
        raise ValueError("conference result must match the request schema")
    findings = row["findings"]
    if not isinstance(findings, list) or len(findings) > 3 or (findings and row["status"] != "searched"):
        raise ValueError("conference results allow at most three verified findings")
    fields = {"title", "status", "source_url", "evidence_quote", "identity_evidence", "event_date"}
    checked = []
    for finding in findings:
        if not isinstance(finding, dict) or set(finding) != fields or finding["source_url"] not in official_urls or finding["status"] not in sorted(STATUSES):
            raise ValueError("conference finding needs an allowed status and an exact official source")
        if finding["event_date"] is not None:
            event_date = date.fromisoformat(finding["event_date"])
            if event_date.isoformat() != finding["event_date"] or event_date > now.date():
                raise ValueError("conference event date must be a non-future ISO date or null")
        checked.append({**finding, **{
            field: _text(finding[field], limit)
            for field, limit in (("title", 260), ("evidence_quote", 600), ("identity_evidence", 360))
        }})
    return checked


def apply_watch(state, config, payload, *, now):
    with state.db:
        state.db.execute("BEGIN IMMEDIATE")
        return _apply_watch(state, config, payload, now=now)


def _apply_watch(state, config, payload, *, now):
    from .reporting import _review_request_payload

    fields = {"schema_version", "request_id", "evidence_hash", "decided_by", "results"}
    if not isinstance(payload, dict) or set(payload) != fields or payload["schema_version"] != SCHEMA:
        raise ValueError("invalid conference response schema")
    key = payload["request_id"]
    if not isinstance(key, str) or not re.fullmatch(r"conference-watch:[a-z0-9-]{1,48}:\d{4}-\d{2}-\d{2}", key):
        raise ValueError("invalid conference request ID")
    if not re.fullmatch(r"execution-agent:[A-Za-z0-9_.-]{1,100}", _text(payload["decided_by"], 116)):
        raise ValueError("conference importer requires an execution Agent label")
    saved = state.get_meta(key)
    if not saved or saved["request"]["evidence_hash"] != payload["evidence_hash"]:
        raise ValueError("conference response does not match frozen evidence")
    request = saved["request"]
    response_hash = _signature(payload)
    if saved.get("completed"):
        if saved.get("response_hash") != response_hash:
            raise ValueError("conference request already completed with a different response")
        return saved["result"]
    if key.rsplit(":", 1)[1] != now.date().isoformat() or not any(
        _signature(window) == saved["window_hash"] for window in _active_windows(config, now)
    ):
        raise ValueError("conference request is outside the active configured window")
    expected = {person["person_key"]: person for person in request["people"]}
    rows = payload["results"]
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("conference results must cover the exact frozen names")
    keys = [row.get("person_key") for row in rows]
    if any(not isinstance(person_key, str) for person_key in keys) or set(keys) != set(expected) or len(keys) != len(expected):
        raise ValueError("conference results must cover the exact frozen names once")
    findings_by_person = {row["person_key"]: _checked_findings(row, request["window"]["source_urls"], now) for row in rows}
    current = {person["person_key"] for person, _ in _people(state, expected)}
    events = set()
    for person_key, findings in findings_by_person.items():
        if person_key not in current:
            continue
        for finding in findings:
            title_key = re.sub(r"\W+", "", unicodedata.normalize("NFKC", finding["title"]).casefold())
            conference = request["window"]["label"]
            conference_key = re.sub(r"\W+", "", conference.casefold())
            event_id = "evt_academic_official_" + _signature([person_key, conference_key, title_key, finding["status"]])[:32]
            date_text = f"；来源明确日期 {finding['event_date']}" if finding["event_date"] else "；事件日期未披露"
            description = f"{finding['title']} · {conference} · {finding['status']}{date_text}"
            event = state.record_event(
                event_id=event_id, person_key=person_key, audience="public", event_type="person_signal",
                occurred_at=now.isoformat(), disposition="pending_review", reason_code="awaiting_execution_agent",
                commit=False,
                payload={
                    "person_name": expected[person_key]["canonical_name"], "person_key": person_key,
                    "source_url": finding["source_url"], "source_kind": "conference_watch", "action": "addition",
                    "change_type": "publication_modification", "headline": finding["title"], "what_changed": description,
                    "why_material": "官方会议来源的论文状态证据", "priority": "high",
                    "raw_item": {"category": "publication", "text": description + " · " + finding["evidence_quote"]},
                    "conference_evidence": {**finding, "conference": conference},
                },
            )
            if event["disposition"] == "pending_review":
                evidence_hash, evidence = _review_request_payload(event)
                request_id = "rev_" + stable_hash(event_id, 32)
                state.prepare_agent_review(
                    request_id=request_id, event_id=event_id, evidence_hash=evidence_hash,
                    request={"request_id": request_id, "evidence_hash": evidence_hash, "evidence": evidence},
                    commit=False,
                )
            events.add(event_id)
    result = {
        "status": "recorded_for_fact_review", "request_id": key,
        "event_ids": sorted(events), "result_counts": {status: sum(row["status"] == status for row in rows) for status in sorted(RESULTS)},
    }
    completed = {**saved, "completed": True, "response_hash": response_hash, "result": result}
    state.db.execute(
        "UPDATE portable_meta SET value_json=?,updated_at=? WHERE key=?",
        (json.dumps(completed, ensure_ascii=False), now.isoformat(), key),
    )
    return result
