from __future__ import annotations

import argparse
import copy
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from people_tracking_feishu import cli, conference_watch, reporting, tracking
from people_tracking_feishu.config import ConfigError, validate_config
from people_tracking_feishu.state import PortableState
from test_feishu_portable import _enabled_scan_config


def _add_window(state, config, now):
    primaries = [
        state.tracker.add_person(f"Conference Person {index}", urls=[f"https://profiles.example.org/{index}/"])
        for index in range(3)
    ]
    test_only = state.tracker.add_person("[TEST] Excluded Person", urls=["https://another.example.org/test/"])
    state.db.execute(
        "UPDATE sources SET last_checked_at=?,health_status='healthy',next_check_at=?",
        ((now - timedelta(hours=13)).isoformat(), (now + timedelta(days=1)).isoformat()),
    )
    state.db.commit()
    config["conference_watch"] = [{
        "key": "demo-awards", "label": "Example Conference 2026",
        "starts_at": (now - timedelta(hours=1)).isoformat(),
        "ends_at": (now + timedelta(days=2)).isoformat(),
        "source_urls": ["https://conference.example.org/awards"],
        "person_keys": [person["person_key"] for person in [*primaries, test_only]],
    }]
    validate_config(config)
    return primaries


def test_configured_conference_window_selects_bounded_healthy_homepages_and_exact_roster(tmp_path):
    paths, config = _enabled_scan_config(tmp_path)
    now = datetime(2026, 11, 30, 8, tzinfo=timezone.utc)
    with closing(PortableState(paths.database)) as state:
        primaries = _add_window(state, config, now)
        selected = conference_watch.accelerated_homepages(state, config, now=now)
        assert len(selected) == 2
        assert set(selected) < {person["sources"][0]["source_id"] for person in primaries}
        state.set_meta("network_recovery_queue", {selected[0]: {"status": "needs_attention"}})
        assert selected[0] not in conference_watch.accelerated_homepages(state, config, now=now)
        request = conference_watch.prepare_watch(state, config, now=now)
        assert {p["person_key"] for p in request["people"]} == {p["person_key"] for p in primaries}
        assert conference_watch.prepare_watch(state, config, now=now) == request
        assert not conference_watch.accelerated_homepages(state, config, now=now + timedelta(days=3))
        assert conference_watch.prepare_watch(state, config, now=now + timedelta(days=3)) is None
        config["conference_watch"][0]["source_urls"] = ["http://127.0.0.1/private"]
        with pytest.raises(ConfigError):
            validate_config(config)


def test_official_watch_keeps_validated_evidence_pending_and_deduplicates_replays(tmp_path):
    paths, config = _enabled_scan_config(tmp_path)
    now = datetime(2026, 11, 30, 8, tzinfo=timezone.utc)
    with closing(PortableState(paths.database)) as state:
        _add_window(state, config, now)
        request = conference_watch.prepare_watch(state, config, now=now)
        rows = [
            {"person_key": p["person_key"], "status": "no_result", "findings": []}
            for p in request["people"]
        ]
        rows[0].update(status="searched", findings=[{
            "title": "Verified Paper", "status": "award",
            "source_url": "https://conference.example.org/awards",
            "evidence_quote": "Verified Paper won Best Paper.",
            "identity_evidence": "The official entry links the tracked author's homepage.", "event_date": None,
        }])
        payload = {**{field: request[field] for field in ("request_id", "schema_version", "evidence_hash")},
                   "decided_by": "execution-agent:fixture", "results": rows}
        invalid = copy.deepcopy(payload)
        invalid["results"][0]["findings"][0]["source_url"] = "https://other.example.org/"
        with pytest.raises(ValueError, match="exact official source"):
            conference_watch.apply_watch(state, config, invalid, now=now)
        assert not state.pending_agent_reviews()
        result = conference_watch.apply_watch(state, config, payload, now=now)
        assert conference_watch.apply_watch(state, config, payload, now=now) == result
        assert conference_watch.prepare_watch(state, config, now=now) is None
        later = now + timedelta(days=1)
        next_request = conference_watch.prepare_watch(state, config, now=later)
        next_payload = {**payload, "request_id": next_request["request_id"],
                        "evidence_hash": next_request["evidence_hash"]}
        assert conference_watch.apply_watch(state, config, next_payload, now=later)["event_ids"] == result["event_ids"]
        event = state.event(result["event_ids"][0])
        assert event["disposition"] == "pending_review"
        assert not state.unreported_public_events(through=later.isoformat())
        bundle = reporting.build_agent_review_bundle(state)["requests"]
        assert len(bundle) == 1
        assert bundle[0]["evidence"]["conference_evidence"]["evidence_quote"] == "Verified Paper won Best Paper."


def test_control_tick_does_not_advance_normal_scan_cadence(tmp_path, monkeypatch):
    paths, config = _enabled_scan_config(tmp_path)
    now = datetime.now(timezone.utc)
    config["runtime"]["mode"] = "openclaw"
    config["schedule"]["control_page"] = {"enabled": True, "source_id": "control-fixture"}
    with closing(PortableState(paths.database)) as state:
        marker = (now - timedelta(minutes=10)).isoformat()
        state.set_meta("scheduler_last_scan_at", marker)
    monkeypatch.setattr(cli, "load_config", lambda _: config)
    monkeypatch.setattr(cli, "_digest_due_now", lambda *_: False)
    monkeypatch.setattr(cli, "command_sync", lambda *_: {"apply": True, "scan_source_ids": ["control-fixture"]})
    monkeypatch.setattr(cli, "scan_due", lambda *_a, **_kw: pytest.fail("ordinary scan must not run"))
    monkeypatch.setattr(tracking, "control_source_due", lambda *_a, **_kw: True)
    calls = []
    def control_scan(*_a, source_id):
        calls.append(source_id)
        return {"validation": {"passed": True}}
    monkeypatch.setattr(tracking, "scan_control_source", control_scan)
    result = cli.command_schedule_tick(argparse.Namespace(lark_cli=None), paths)
    assert calls == ["control-fixture"]
    assert any(action["operation"] == "scan_control_homepage" for action in result["actions"])
    with closing(PortableState(paths.database)) as state:
        assert state.get_meta("scheduler_last_scan_at") == marker
