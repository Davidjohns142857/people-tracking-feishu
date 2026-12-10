from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from people_intel.light_tracker import FetchObservation
from people_tracking_feishu import debug_status, tracking, validation_profile as profile
from people_tracking_feishu.ingest import canonical_records
from people_tracking_feishu.state import PortableState
from test_feishu_portable import _enabled_scan_config


def enrolled(tmp_path, monkeypatch):
    paths, config = _enabled_scan_config(tmp_path)
    config["master_database"] = {"authoritative_source_ref": "base:control"}
    root = tmp_path / "controlled"
    profile.init_profile(root, subject_name="Control Example", public_url="https://example.org/control")
    record = profile.export_registration(root)["record"]
    state = PortableState(paths.database)
    state.reconcile_source_records("base:control", canonical_records([{"record_id": "rec-control", "fields": record}], {}), authoritative=True)
    sid = state.tracker.list_people()[0]["sources"][0]["source_id"]
    calls = []

    def fetch(source):
        calls.append(source)
        return FetchObservation(body=(root / "public/index.html").read_bytes(), final_url=source["url"])

    monkeypatch.setattr(tracking, "_fetch", fetch)
    return paths, config, root, state, sid, calls


def publication(root, event):
    return profile.record_publication_receipt(root, {
        "event_id": event["event_id"], "published_at": datetime.now(timezone.utc).isoformat(),
        "source_url": "https://example.org/control", "evidence_ref": "origin-readback:" + event["event_id"],
        "page_version": event["page_version"], "body_sha256": event["body_sha256"],
    })


def import_export(root, state, config, sid):
    exported = debug_status.export_control_observations(state, config, sid)
    profile.record_registration_receipt(root, exported["registration"])
    profile.import_remote_observations(root, exported["observations"])
    profile.import_remote_transports(root, exported["transport_receipts"])
    return exported


def test_strict_control_scan_never_fetches_other_due_sources_and_has_context(tmp_path, monkeypatch):
    paths, config, root, state, sid, calls = enrolled(tmp_path, monkeypatch)
    try:
        ordinary = state.tracker.add_person("Ordinary Fixture", urls=["https://example.net/ordinary"])
        first = tracking.scan_control_source(state, paths, config, source_id=sid)
        assert [c["source_id"] for c in calls] == [sid]
        assert first["metrics"]["strict_source_ids"] is True
        assert first["outcomes"][0]["decision"] == "baseline"
        assert {"aliases_json", "profile_json", "snapshot_json"} <= set(calls[0])
        second = tracking.scan_control_source(state, paths, config, source_id=sid)
        assert calls[-1]["snapshot_json"]
        assert second["outcomes"][0]["decision"] == "unchanged"
        assert state.db.execute("SELECT COUNT(*) FROM observations WHERE source_id=?", (ordinary["sources"][0]["source_id"],)).fetchone()[0] == 0
        with pytest.raises(ValueError, match=r"\[TEST\]"):
            tracking.scan_control_source(state, paths, config, source_id=ordinary["sources"][0]["source_id"])
        config["master_database"]["authoritative_source_ref"] = "base:other"
        with pytest.raises(ValueError, match="authoritative"):
            tracking.scan_control_source(state, paths, config, source_id=sid)
        assert len(calls) == 2
    finally:
        state.close()


def test_opt_in_control_cadence_respects_attempt_and_recovery_cooldown(tmp_path, monkeypatch):
    paths, config, root, state, sid, calls = enrolled(tmp_path, monkeypatch)
    try:
        now = datetime.now(timezone.utc)
        assert not tracking.control_source_due(state, config, now=now)
        config["schedule"]["control_page"] = {"enabled": True, "source_id": sid, "interval_minutes": 15}
        assert tracking.control_source_due(state, config, now=now)
        tracking.scan_control_source(state, paths, config, source_id=sid)
        assert not tracking.control_source_due(state, config, now=now + timedelta(minutes=14))
        assert tracking.control_source_due(state, config, now=now + timedelta(minutes=16))
        state.set_meta("network_recovery_queue", {sid: {"status": "pending", "next_retry_at": (now + timedelta(hours=2)).isoformat()}})
        assert not tracking.control_source_due(state, config, now=now + timedelta(minutes=16))
        state.set_meta("network_recovery_queue", {sid: {"status": "needs_attention"}})
        assert not tracking.control_source_due(state, config, now=now + timedelta(days=1))
        state.db.execute("UPDATE source_roster_records SET status='removed'")
        with pytest.raises(ValueError, match="authoritative"):
            tracking.control_source_due(state, config, now=now + timedelta(days=1))
    finally:
        state.close()


def test_versions_hashes_and_no_change_join_persist_across_reopen(tmp_path, monkeypatch):
    paths, config, root, state, sid, calls = enrolled(tmp_path, monkeypatch)
    try:
        tracking.scan_control_source(state, paths, config, source_id=sid)
        first = profile.advance_profile(root, scenario="startup")
        publication(root, first)
        for _ in range(3):
            tracking.scan_control_source(state, paths, config, source_id=sid)
        first_export = import_export(root, state, config, sid)
        assert profile.reconcile_profile(root)["status"] == "passed"
        second = profile.advance_profile(root, scenario="job_change")
        publication(root, second)
        for _ in range(3):
            tracking.scan_control_source(state, paths, config, source_id=sid)
        no_change = profile.advance_profile(root, scenario="no_change")
        assert no_change["page_version"] == second["event_id"]
        assert no_change["body_sha256"] == second["body_sha256"]
        publication(root, no_change)
        tracking.scan_control_source(state, paths, config, source_id=sid)
        exported = import_export(root, state, config, sid)
        assert exported["history_complete"]
        assert len(exported["transport_receipts"]) == 8
        assert exported["transport_receipts"][:4] == first_export["transport_receipts"]
        assert all(r["observation_id"] for r in exported["transport_receipts"])
        assert debug_status.export_control_observations(state, config, sid, limit=1)["history_complete"] is False
        result = profile.evaluate_profile(root, evidence_source="remote", require_transport=True)
        assert result["status"] == "passed" and result["acceptance_ready"]
        assert [r["status"] for r in result["transport_reconciliation"]["results"]] == ["passed"] * 3
        assert result["transport_reconciliation"]["results"][-1]["no_change_verified"]
        state.close()
        state = PortableState(paths.database)
        report = debug_status.status(state, now=datetime.now(timezone.utc), timezone_name="Asia/Shanghai")
        history = report["control_sources"][0]["version_history"]
        assert {first["event_id"], second["event_id"]} <= {h["version"] for h in history}
        assert len(debug_status.transport_history(state, sid)) == 8
        assert profile.import_remote_transports(root, exported["transport_receipts"])["imported"] == 0
        tampered = dict(exported["transport_receipts"][0], body_sha256="a" * 64)
        with pytest.raises(ValueError, match="replayed"):
            profile.import_remote_transports(root, [tampered])
    finally:
        state.close()


def test_304_does_not_fabricate_new_body_hash_or_matching_observation(tmp_path, monkeypatch):
    paths, config, root, state, sid, calls = enrolled(tmp_path, monkeypatch)
    try:
        tracking.scan_control_source(state, paths, config, source_id=sid)
        event = profile.advance_profile(root, scenario="startup")
        publication(root, event)
        monkeypatch.setattr(tracking, "_fetch", lambda source: FetchObservation(status_code=304, body=None, final_url=source["url"]))
        tracking.scan_control_source(state, paths, config, source_id=sid)
        exported = import_export(root, state, config, sid)
        last = exported["transport_receipts"][-1]
        assert last["http_status"] == 304 and last["received_version"] is None and last["body_sha256"] is None
        result = profile.reconcile_profile(root)
        assert result["status"] == "pending"
        assert result["results"][0]["transport_receipt_ids"] == []
        assert result["results"][0]["joined_observation_ids"] == []
    finally:
        state.close()


def test_missing_hash_legacy_publication_is_not_strict_acceptance(tmp_path, monkeypatch):
    paths, config, root, state, sid, calls = enrolled(tmp_path, monkeypatch)
    try:
        tracking.scan_control_source(state, paths, config, source_id=sid)
        event = profile.advance_profile(root, scenario="startup")
        receipt = {"event_id": event["event_id"], "published_at": datetime.now(timezone.utc).isoformat(),
                   "source_url": "https://example.org/control", "evidence_ref": "origin-legacy"}
        profile.record_publication_receipt(root, receipt)
        for _ in range(3):
            tracking.scan_control_source(state, paths, config, source_id=sid)
        import_export(root, state, config, sid)
        result = profile.evaluate_profile(root, evidence_source="remote", require_transport=True)
        assert result["status"] == "blocked" and result["acceptance_ready"] is False
        profile.record_publication_receipt(root, {**receipt, "page_version": event["page_version"], "body_sha256": event["body_sha256"]})
        assert profile.reconcile_profile(root)["status"] == "passed"
    finally:
        state.close()


def test_same_version_wrong_body_fails_instead_of_matching_by_token_alone(tmp_path, monkeypatch):
    paths, config, root, state, sid, calls = enrolled(tmp_path, monkeypatch)
    try:
        tracking.scan_control_source(state, paths, config, source_id=sid)
        event = profile.advance_profile(root, scenario="startup")
        publication(root, event)
        page = root / "public/index.html"
        page.write_bytes(page.read_bytes() + b"<!-- unexpected origin bytes -->")
        for _ in range(3):
            tracking.scan_control_source(state, paths, config, source_id=sid)
        import_export(root, state, config, sid)
        result = profile.reconcile_profile(root)
        assert result["status"] == "failed"
        assert result["results"][0]["failures"] == ["same_version_body_hash_mismatch"]
        assert result["results"][0]["joined_observation_ids"] == []
    finally:
        state.close()


def test_future_transport_and_observation_cannot_create_early_success(tmp_path, monkeypatch):
    paths, config, root, state, sid, calls = enrolled(tmp_path, monkeypatch)
    try:
        tracking.scan_control_source(state, paths, config, source_id=sid)
        event = profile.advance_profile(root, scenario="startup")
        published = publication(root, event)
        future = datetime.now(timezone.utc) + timedelta(minutes=20)
        monkeypatch.setattr(tracking, "_fetch", lambda source: FetchObservation(
            body=(root / "public/index.html").read_bytes(), final_url=source["url"], observed_at=future.isoformat()))
        for offset in range(3):
            future += timedelta(seconds=1)
            tracking.scan_control_source(state, paths, config, source_id=sid)
        import_export(root, state, config, sid)
        result = profile.reconcile_profile(root, at=published["published_at"])
        assert result["status"] == "pending"
        assert not result["results"][0]["transport_receipt_ids"]
        assert not result["results"][0]["joined_observation_ids"]
        later = profile.reconcile_profile(root, at=(future + timedelta(seconds=1)).isoformat())
        assert later["status"] == "passed"
        assert later["results"][0]["transport_delay_seconds"] > 1200
        manifest = profile._read(root / "manifest.json")
        manifest["detection_sla_seconds"] = 60
        manifest["confirmation_sla_seconds"] = 120
        profile._write(root / "manifest.json", manifest)
        overdue = profile.reconcile_profile(root, at=(future + timedelta(seconds=1)).isoformat())
        assert overdue["status"] == "failed"
        assert overdue["results"][0]["failures"] == ["page_transport_sla_exceeded", "version_observation_join_sla_exceeded"]
    finally:
        state.close()


def test_same_binding_later_roster_readback_preserves_prior_receipt(tmp_path, monkeypatch):
    paths, config, root, state, sid, calls = enrolled(tmp_path, monkeypatch)
    try:
        first = debug_status.export_control_observations(state, config, sid)["registration"]
        profile.record_registration_receipt(root, first)
        later = {**first, "readback_at": (datetime.fromisoformat(first["readback_at"]) + timedelta(seconds=1)).isoformat(), "evidence_ref": "roster-readback:later"}
        profile.record_registration_receipt(root, later)
        profile.record_registration_receipt(root, first)
        assert profile.export_registration(root)["registration_receipt"] == later
        assert len(profile._records(root / "registration-readbacks.jsonl")) == 2
        with pytest.raises(ValueError, match="binding.*frozen"):
            profile.record_registration_receipt(root, {**later, "source_id": "another-source"})
    finally:
        state.close()


def test_per_kind_funnel_uses_window_observations_not_current_health(tmp_path, monkeypatch):
    paths, config = _enabled_scan_config(tmp_path)
    state = PortableState(paths.database)
    try:
        person = state.tracker.add_person("Coverage Fixture", urls=["https://example.org/person", "https://scholar.google.com/citations?user=FIXTURE"])
        sources = {s["kind"]: s for s in person["sources"]}
        now = datetime.now(timezone.utc)
        run = state.tracker.start_run("fixture")
        for kind, status, health, delta in [("homepage", "unchanged", "healthy", -1), ("scholar", "source_issue", "http_error", -1), ("scholar", "unchanged", "healthy", -2), ("homepage", "source_issue", "http_error", 1)]:
            at = (now + timedelta(hours=delta)).isoformat()
            quality = '{"usable":false}' if kind == "scholar" and status == "unchanged" else '{}'
            state.db.execute("INSERT INTO observations(observation_id,run_id,source_id,observed_at,health_status,decision_status,score,delta_json,summary,reviewer,quality_json) VALUES(?,?,?,?,?,?,0,'{}','','fixture',?)",
                             (kind + str(delta), run, sources[kind]["source_id"], at, health, status, quality))
        state.tracker.complete_run(run)
        state.db.execute("UPDATE sources SET tracking_enabled=0,health_status='http_error' WHERE kind='homepage'")
        result = debug_status.coverage_by_kind(state, since=(now-timedelta(hours=84)).isoformat(), until=now.isoformat())
        homepage = result["kinds"]["homepage"]
        assert homepage["enabled_sources"] == 0 and homepage["observed_sources"] == 1
        assert homepage["healthy_comparable_sources"] == 1
        assert homepage["latest_status_counts_as_of"] == {"unchanged": 1}
        assert result["kinds"]["scholar"]["healthy_comparable_sources"] == 0
        assert result["kinds"]["scholar"]["observation_status_counts"] == {"source_issue": 1, "unchanged": 1}
        assert "historical enrollment unavailable" in result["registration_scope"]
    finally:
        state.close()


def test_scan_receipt_exposes_failed_and_unselected_channels_without_global_failure(tmp_path, monkeypatch):
    paths, config = _enabled_scan_config(tmp_path)
    state = PortableState(paths.database)
    try:
        state.tracker.add_person("Homepage Fixture", urls=["https://example.org/profile"])
        state.tracker.add_person("Scholar Fixture", urls=["https://scholar.google.com/citations?user=FIXTURE"])
        for index in range(10):
            state.tracker.add_person(f"GitHub Fixture {index}", urls=[f"https://github.com/gittest{index}"])

        def fetch(source):
            if source["kind"] == "homepage":
                return FetchObservation(body=None, status_code=404, final_url=source["url"])
            assert source["kind"] == "github"
            return FetchObservation(
                body={
                    "profile": {"login": source["url"].rsplit("/", 1)[-1], "name": source["canonical_name"]},
                    "repositories": [{"name": "fixture", "description": "Repository for a test project"}],
                },
                status_code=200,
                final_url=source["url"],
            )

        monkeypatch.setattr(tracking, "_fetch", fetch)
        result = tracking.scan_due(
            state, paths, config, force_all=True, source_kinds=["homepage", "github"], homepage_retries=0,
        )
        assert result["validation"]["passed"]
        channels = result["validation"]["coverage_by_kind"]
        assert channels["homepage"]["exceeds_error_limit"] is True
        assert channels["homepage"]["status"] == "failed"
        assert channels["github"]["healthy_baselines"] == 10
        assert channels["github"]["healthy_comparable"] == 0
        assert channels["scholar"]["not_planned"] == 1
        assert channels["scholar"]["status"] == "not_selected"
        assert channels["scholar"]["error_rate"] is None
        now = datetime.now(timezone.utc)
        state.set_meta("last_career_search_progress", {
            "coverage_through": now.isoformat(),
            "search_target_until": now.isoformat(),
            "final_cutoff_at": now.isoformat(),
            "pending_count": 2, "eligible_count": 10,
        })
        debug = debug_status.status(state, now=now, timezone_name="Asia/Shanghai")
        assert debug["last_scan_coverage"]["by_source_kind"] == channels
        assert debug["coverage"]["healthy_baseline_sources"] == 10
        assert debug["coverage"]["healthy_comparable_sources"] == 0
        markdown = debug_status.markdown(debug)
        assert "失败率超阈值" in markdown
        assert "scholar 本轮未选中" in markdown
        assert "职业周搜目标截止" in markdown
        assert "待处理 2 项，纳入 10 人" in markdown
    finally:
        state.close()
