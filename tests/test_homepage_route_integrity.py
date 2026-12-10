from __future__ import annotations

import json
import sys

import pytest

from people_intel import light_cli
from people_intel.light_tracker import FetchObservation, LightTracker, extract_snapshot, health_status


URL = "https://alice.example/"
BASE = """<html><head><title>Alice Zhang</title></head><body><main>
<h1>Alice Zhang</h1><h2>Research</h2><p>Reliable machine learning and evaluation.</p>
<h2>Publications</h2><p>Paper A, ICML 2025</p><p>Paper B, NeurIPS 2025</p>
</main></body></html>"""
CAREER = BASE.replace("</main>", "<p>I joined NewCo as Chief Scientist.</p></main>")


def _source(**extra):
    return {"kind": "homepage", "url": URL, "canonical_name": "Alice Zhang", **extra}


@pytest.mark.parametrize("bad_body", [
    "<html><title>Alice Zhang</title><body><h1>Alice Zhang</h1></body></html>",
    BASE.replace("Alice Zhang", "Bob Smith"),
    BASE + "\ufffd",
    "<html><title>Sign in</title><body><h1>Login required</h1></body></html>",
])
def test_unusable_registered_route_does_not_hide_later_healthy_route(monkeypatch, bad_body):
    first, second = "https://first.example/profile", "https://second.example/profile"
    calls = []

    def fetch(url, *, headers, timeout=30):
        calls.append(url)
        body = bad_body if url == first else BASE
        return FetchObservation(body=body, final_url=url)

    monkeypatch.setattr(light_cli, "_http_fetch", fetch)
    observation = light_cli._fetch_alternate_routes(
        {"alternate_urls": [first, second]}, site_url=URL,
        headers={"User-Agent": "offline"},
        source=_source(profile={"registry_person_id": "curated-person"}),
    )

    assert calls == [first, second]
    assert observation is not None and observation.body == BASE
    assert observation.final_url == second


def test_alternate_must_pass_previous_baseline_completeness(monkeypatch):
    # A name and a little text can pass a first-read check, but not replace a
    # large, structured baseline whose main/heading/canonical sentinels vanished.
    baseline = extract_snapshot("homepage", BASE.replace(
        "</main>", "".join(f"<p>Research result {i}, ICML 2025</p>" for i in range(12)) + "</main>",
    ))
    thin = "<html><title>Alice Zhang</title><body><p>Alice Zhang researches reliable learning.</p></body></html>"
    source = _source(snapshot_json=baseline.to_json())
    assert not light_cli._route_observation_is_usable(
        FetchObservation(body=thin), source, alternate=True,
    )


def test_wrong_direct_identity_tries_registered_mirror(monkeypatch):
    backup = "https://backup.example/profile"
    calls = []

    def fetch(url, *, headers, timeout=30):
        calls.append(url)
        return FetchObservation(
            body=BASE.replace("Alice Zhang", "Bob Smith") if url == URL else BASE,
            final_url=url,
        )

    monkeypatch.setattr(light_cli, "_http_fetch", fetch)
    observation = light_cli._fetch(_source(retrieval_config={"alternate_urls": [backup]}))
    assert calls == [URL, backup]
    assert observation.body == BASE
    assert observation.retrieval_mode == "alternate_public_url"


def test_captcha_research_is_healthy_in_fetch_and_production_observation(tmp_path, monkeypatch):
    body = BASE.replace("</main>", "<p>Our paper studies CAPTCHA challenge detection for web security.</p></main>")
    calls = []

    def fetch(url, *, headers, timeout=30):
        calls.append(url)
        return FetchObservation(body=body, final_url=url)

    monkeypatch.setattr(light_cli, "_http_fetch", fetch)
    source = _source(retrieval_config={"alternate_urls": ["https://backup.example/"]})
    observation = light_cli._fetch(source)
    assert calls == [URL]
    assert light_cli._observation_fingerprint(observation) is None
    assert health_status(observation, "homepage") == ("healthy", "ok")
    assert light_cli._route_observation_is_usable(observation, source, alternate=True)
    tracker = LightTracker(tmp_path / "tracker.sqlite3")
    registered = tracker.add_person("Alice Zhang", urls=[URL])["sources"][0]
    try:
        run = tracker.start_run("captcha-research-production")
        decision = tracker.observe(run, registered["source_id"], observation)
        tracker.complete_run(run)
        assert decision.status == "baseline" and decision.quality_usable is True
    finally:
        tracker.close()


@pytest.mark.parametrize("body,url,headers", [
    ('<html><title>CAPTCHA</title><script>captcha challenge; window.requestId="r";</script></html>', URL, {}),
    ("<html><h1>CAPTCHA</h1></html>", URL, {}),
    ("<html><h1>Just a moment...</h1></html>", URL, {}),
    (BASE, URL, {"CF-Mitigated": "challenge"}),
    ("Our systems have detected unusual traffic from your computer network.", "https://google.example/sorry/index", {}),
    (BASE, "https://profiles.example/authwall", {}),
])
def test_real_challenges_stay_blocked_in_shared_fetch_and_health_predicate(body, url, headers):
    observation = FetchObservation(body=body, final_url=url)
    observation._diagnostic_headers = headers
    fingerprint = light_cli._observation_fingerprint(observation)
    assert fingerprint is not None
    assert health_status(observation, "homepage") == ("blocked", f"access_fingerprint={fingerprint}")
    assert not light_cli._route_observation_is_usable(observation, _source(), alternate=True)


def test_registered_priority_remains_explicit_and_fetch_does_not_learn(monkeypatch):
    # Fetch is shared by production, acceptance and validation, so it must not
    # mutate persistent preference based on a single successful read.
    first, second = "https://first.example/", "https://second.example/"
    config = {"alternate_urls": [first, second]}
    source = _source(retrieval_config=config)
    before = json.dumps(source, sort_keys=True)
    calls = []

    def fetch(url, *, headers, timeout=30):
        calls.append(url)
        return FetchObservation(body=None, status_code=503) if url == URL else FetchObservation(body=BASE)

    monkeypatch.setattr(light_cli, "_http_fetch", fetch)
    for _ in range(2):
        assert light_cli._fetch(source).body == BASE
    assert calls == [URL, first, URL, first]
    assert json.dumps(source, sort_keys=True) == before


@pytest.mark.parametrize("context", [
    {"aliases": ["Alice Zhang"]},
    {"aliases_json": '["Alice Zhang"]'},
    {"external_id": "homepage:alice", "profile": {
        "source_identity_names": {"homepage:alice": ["Alice Zhang"]},
    }},
])
def test_alternate_identity_validation_uses_person_aliases_and_source_names(context):
    assert light_cli._route_observation_is_usable(
        FetchObservation(body=BASE),
        _source(canonical_name="张艾丽", **context),
        alternate=True,
    )


def test_standalone_scan_passes_identity_and_confirmed_manifest_to_fetch(tmp_path, monkeypatch, capsys):
    database = tmp_path / "tracker.sqlite3"
    tracker = LightTracker(database)
    person = tracker.add_person("Alice Zhang", urls=[URL], aliases=["Alice Example"])
    source = person["sources"][0]
    _observe(tracker, source, BASE, "direct", 0)
    manifest = tracker.db.execute("SELECT snapshot_json FROM sources").fetchone()[0]
    tracker.close()
    seen = []

    def fetch(context):
        seen.append(context)
        return FetchObservation(body=BASE)

    monkeypatch.setattr(light_cli, "_fetch", fetch)
    monkeypatch.setattr(sys, "argv", ["people-tracker-lite", "--db", str(database), "scan-live"])
    light_cli.main()
    capsys.readouterr()
    assert len(seen) == 1
    assert seen[0]["canonical_name"] == "Alice Zhang"
    assert seen[0]["aliases"] == ["Alice Example"]
    assert seen[0]["snapshot_json"] == manifest


def _observe(tracker, source, body, mode, sequence, *, purpose="production"):
    run = tracker.start_run(f"route-integrity-{sequence}", purpose=purpose)
    decision = tracker.observe(run, source["source_id"], FetchObservation(
        body=body, retrieval_mode=mode, final_url=URL,
        observed_at=f"2026-11-{sequence + 1:02d}T00:00:00+00:00",
    ))
    tracker.complete_run(run)
    return decision


@pytest.mark.parametrize("mode", ["alternate_raw_html", "alternate_public_url", "meta_refresh"])
def test_healthy_html_route_switch_preserves_career_discovery_and_confirmation(tmp_path, mode):
    tracker = LightTracker(tmp_path / "tracker.sqlite3")
    source = tracker.add_person("Alice Zhang", urls=[URL])["sources"][0]
    try:
        assert _observe(tracker, source, BASE, "direct", 0).status == "baseline"
        baseline = tracker.db.execute("SELECT snapshot_json FROM sources").fetchone()[0]
        first = _observe(tracker, source, CAREER, mode, 1)
        assert first.status == "candidate"
        assert first.confirmation_count == 1
        assert len(first.actionable_signals) == 1
        assert tracker.db.execute("SELECT snapshot_json FROM sources").fetchone()[0] == baseline
        second = _observe(tracker, source, CAREER, "direct", 2)
        assert second.status == "changed"
        assert second.actionable_signals == []
        assert second.routed_career_items[0]["signal_id"] == first.actionable_signals[0]["signal_id"]
        assert _observe(tracker, source, CAREER, mode, 3).status == "unchanged"
    finally:
        tracker.close()


def test_html_route_change_alone_is_unchanged_and_initial_read_is_baseline(tmp_path):
    tracker = LightTracker(tmp_path / "tracker.sqlite3")
    source = tracker.add_person("Alice Zhang", urls=[URL])["sources"][0]
    try:
        first = _observe(tracker, source, CAREER, "alternate_raw_html", 0)
        assert first.status == "baseline" and first.actionable_signals == []
        same = _observe(tracker, source, CAREER, "direct", 1)
        assert same.status == "unchanged" and same.actionable_signals == []
    finally:
        tracker.close()


@pytest.mark.parametrize("purpose", ["acceptance", "validation"])
def test_html_route_switch_cannot_promote_acceptance_or_validation_evidence(tmp_path, purpose):
    tracker = LightTracker(tmp_path / "tracker.sqlite3")
    source = tracker.add_person("Alice Zhang", urls=[URL])["sources"][0]
    try:
        _observe(tracker, source, BASE, "direct", 0)
        baseline = tracker.db.execute("SELECT snapshot_json FROM sources").fetchone()[0]
        decision = _observe(tracker, source, CAREER, "alternate_raw_html", 1, purpose=purpose)
        assert decision.actionable_signals == []
        assert tracker.db.execute("SELECT snapshot_json FROM sources").fetchone()[0] == baseline
        assert tracker.db.execute("SELECT COUNT(*) FROM career_signal_routes").fetchone()[0] == 0
    finally:
        tracker.close()
