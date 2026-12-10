from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from people_tracking_feishu import operations


DEVELOPER = {"enabled": True, "target_kind": "chat", "target_id": "oc_operator"}


def ready_faults(root):
    return operations.observe_tick(root, {
        "roster_sync_failed": True,
        "validation_failed": True,
        "actions": [{"operation": "scan_due_only", "result": {"validation": {
            "coverage_by_kind": {"homepage": {"failed": 4}}
        }}}],
        "scan_error": {"message": "cookie=secret https://private.example/profile"},
        "person": "Never Transmit Name",
    }, developer_target=DEVELOPER)


def github_receipt(action, number=14):
    return {
        "operation": "operations_github_issue",
        "incident_key": action["incident_key"],
        "repository": operations.DEFAULT_REPOSITORY,
        "repository_visibility": "private",
        "issue_number": number,
    }


def apply(root, receipt):
    return operations.apply_receipts(root, {"schema": operations.SCHEMA, "receipts": [receipt]})


def test_allowlisted_faults_and_critical_feishu_only(tmp_path):
    result = ready_faults(tmp_path)
    # Operational bodies contain stable codes and counts, never scan payloads.
    assert [action["operation"] for action in result["actions"]].count("operations_github_issue") == 3
    alerts = [action for action in result["actions"] if action["operation"] == "operations_feishu_alert"]
    assert len(alerts) == 1 and alerts[0]["target"]["target_id"] == "oc_operator"
    assert "Never Transmit Name" not in json.dumps(result)
    assert "private.example" not in json.dumps(result)
    assert "cookie=secret" not in json.dumps(result)
    matching = [a for a in result["actions"] if "[homepage_degraded]" in a.get("title", "")]
    assert "`4`" in matching[0]["body"]
    repeated = ready_faults(tmp_path)
    assert {a["incident_key"] for a in repeated["actions"]} == {a["incident_key"] for a in result["actions"]}


def test_waiting_actions_do_not_open_issues(tmp_path):
    result = operations.observe_tick(tmp_path, {
        "roster_bridge_waiting": True, "public_delivery_blocked": True,
        "reviews_waiting": True, "career_search_waiting": True,
        "actions": [{"operation": "digest_weekly", "public": {"delivery": {"status": "pending"}}}],
    })
    assert result["actions"] == []


def test_duplicate_claims_and_destination_safe_receipts(tmp_path):
    result = ready_faults(tmp_path)
    issue = next(a for a in result["actions"] if "[roster_read_failed]" in a.get("title", ""))
    alert = next(a for a in result["actions"] if a["operation"] == "operations_feishu_alert")
    key = issue["incident_key"]
    with ThreadPoolExecutor(max_workers=4) as workers:
        claims = list(workers.map(lambda _: operations.claim(tmp_path, key, "github"), range(4)))
    assert claims.count(True) == 1
    assert operations.claim(tmp_path, key, "feishu")
    assert not operations.claim(tmp_path, key, "feishu")
    with pytest.raises(ValueError, match="invalid private GitHub"):
        apply(tmp_path, {**github_receipt(issue), "repository_visibility": "public"})
    assert apply(tmp_path, github_receipt(issue)) == 1
    with pytest.raises(ValueError, match="conflicting issue"):
        apply(tmp_path, github_receipt(issue, 53))
    sent = {
        "operation": "operations_feishu_alert", "incident_key": key, **alert["target"],
        "message_id": "om_confirmed",
    }
    with pytest.raises(ValueError, match="invalid Feishu"):
        apply(tmp_path, {**sent, "target_id": "oc_wrong"})
    assert apply(tmp_path, sent) == 1
    assert all(a["incident_key"] != key for a in ready_faults(tmp_path)["actions"])


def test_public_or_dynamic_target_cannot_receive_fault(tmp_path):
    for developer, public in ((DEVELOPER, DEVELOPER), ({"enabled": True, "target_kind": "current_chat"}, None)):
        result = operations.observe_tick(tmp_path, {"roster_sync_failed": True},
                                         developer_target=developer, public_target=public)
        assert {a["operation"] for a in result["actions"]} == {"operations_github_issue"}


def test_private_issue_readback_after_uncertain_create(tmp_path, monkeypatch):
    result = operations.observe_tick(tmp_path, {"roster_sync_failed": True})
    action = result["actions"][0]
    calls = []
    actual = []

    def github_api(endpoint, request=None):
        calls.append((endpoint, request))
        if endpoint.endswith(operations.DEFAULT_REPOSITORY):
            return {"full_name": operations.DEFAULT_REPOSITORY, "visibility": "private", "has_issues": True}
        if request is None:
            return actual
        actual.append({"number": 19, "body": request["body"]})
        raise operations.GitHubUnavailable("github_request_failed")

    monkeypatch.setattr(operations, "_github_api", github_api)
    assert operations.flush_github(tmp_path)["status"] == "pending"
    next_action = operations.observe_tick(tmp_path, {})["actions"][0]
    assert next_action["mode"] == "reconcile_only"
    assert next_action["incident_key"] == action["incident_key"]
    assert operations.flush_github(tmp_path)["issue_numbers"] == [19]
    assert operations.flush_github(tmp_path)["status"] == "nothing_to_send"
    assert len([request for _, request in calls if request is not None]) == 1


def test_repository_must_be_private_and_authenticated(tmp_path, monkeypatch):
    operations.observe_tick(tmp_path, {"roster_sync_failed": True})
    calls = []

    def github_api(endpoint, request=None):
        calls.append(endpoint)
        return {"full_name": operations.DEFAULT_REPOSITORY, "visibility": "public", "has_issues": True}

    monkeypatch.setattr(operations, "_github_api", github_api)
    assert operations.flush_github(tmp_path)["reason"] == "github_private_issue_repository_required"
    assert calls == [f"repos/{operations.DEFAULT_REPOSITORY}"]
    assert operations.observe_tick(tmp_path, {})["actions"][0]["mode"] == "find_then_claim"


def test_watchdog_requires_separate_scheduled_heartbeat(tmp_path):
    operations.observe_tick(tmp_path, {"skipped": False}, developer_target=DEVELOPER)
    check = operations.heartbeat(tmp_path, max_age_seconds=120)
    assert check["status"] == "missed"
    assert {a["operation"] for a in check["actions"]} == {"operations_github_issue", "operations_feishu_alert"}
    first_alert = next(a for a in check["actions"] if a["operation"] == "operations_feishu_alert")
    assert operations.heartbeat(tmp_path)["status"] == "recorded"
    assert operations.heartbeat(tmp_path, max_age_seconds=120)["status"] == "healthy"
    assert all(a["operation"] == "operations_github_issue" for a in operations.observe_tick(
        tmp_path, {}, developer_target=DEVELOPER,
    )["actions"])
    with operations._db(tmp_path) as connection:
        operations._write(connection, "last_scheduled_run_at", "2026-01-01T00:00:00+00:00")
    recurrence = operations.heartbeat(tmp_path, max_age_seconds=120)
    next_alert = next(a for a in recurrence["actions"] if a["operation"] == "operations_feishu_alert")
    assert first_alert["incident_key"] != next_alert["incident_key"]


def test_actual_search_counters_survive_provider_failure_as_sanitized_faults(tmp_path):
    outcome = {"ok": True, "command": "career-search-apply", "data": {
        "search_unavailable": 2, "search_partial": 1, "event_ids": ["private-record"],
        "idempotent_replay": False,
    }}
    result = operations.observe_tick(tmp_path, outcome)
    assert result["newly_observed_codes"] == ["search_unavailable", "source_read_unavailable"]
    assert "private-record" not in json.dumps(result)
    outcome["data"]["idempotent_replay"] = True
    assert operations.observe_tick(tmp_path, outcome)["newly_observed_codes"] == []


def test_github_explicit_rejection_leaves_safe_retry_available(tmp_path, monkeypatch):
    operations.observe_tick(tmp_path, {"roster_sync_failed": True})
    calls = []

    def reply(endpoint, request=None):
        if endpoint.endswith(operations.DEFAULT_REPOSITORY):
            return {"full_name": operations.DEFAULT_REPOSITORY, "visibility": "private", "has_issues": True}
        if request is None:
            return []
        calls.append(request)
        if len(calls) == 1:
            raise operations.GitHubRejected("github_request_rejected")
        return {"number": 41}

    monkeypatch.setattr(operations, "_github_api", reply)
    assert operations.flush_github(tmp_path)["reason"] == "github_request_rejected"
    assert operations.observe_tick(tmp_path, {})["actions"][0]["mode"] == "find_then_claim"
    assert operations.flush_github(tmp_path)["issue_numbers"] == [41]
