from datetime import datetime, timedelta, timezone

import pytest

from people_intel.light_tracker import FetchObservation
from people_tracking_feishu import grokbot_acceptance as acceptance
from people_tracking_feishu import grokbot_delivery_check, reporting, tracking
from test_control_transport import enrolled
from test_reporting_v09 import runtime


def test_control_cycle_requires_public_bytes_scheduled_run_review_and_unchanged(
    tmp_path, monkeypatch,
):
    paths, config, _, state, source_id, _ = enrolled(tmp_path, monkeypatch)
    root = tmp_path / "acceptance"
    page = root / "profile" / "public" / "index.html"
    origin = b"previous hosted fixture"
    started = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    task_id = "incumbent"
    call = dict(source_id=source_id, routine_id=task_id, advance=True)

    def fetch(source):
        return FetchObservation(body=origin, status_code=200, final_url=source["url"])

    monkeypatch.setattr(acceptance, "_fetch", fetch)
    monkeypatch.setattr(tracking, "_fetch", fetch)

    def tick(number, trigger="scheduled"):
        run_id = f"host:{number}"
        fired = datetime.now(timezone.utc).isoformat()
        output = tracking.scan_control_source(state, paths, config, source_id=source_id)
        return {
            "routine": {"routine_id": task_id, "run_id": run_id, "trigger": trigger,
                        "triggered_at": fired, "evidence_ref": f"routine-history:{number}"},
            "tick": {"grokbot_host": {"task_id": task_id, "run_id": run_id, "trigger": trigger,
                                    "provenance": "host_attestation"},
                     "actions": [{"operation": "scan_control_homepage", "result": output}]},
        }

    try:
        baseline = acceptance.verify_cycle(state, config, root, **call)
        assert baseline["status"] == "waiting_for_baseline"
        assert baseline["actions"][0]["operation"] == "publish_test_homepage"
        assert "control_page" not in config["schedule"]
        assert acceptance.control_schedule(config, state)["schedule"]["control_page"]["source_id"] == source_id
        origin = page.read_bytes()
        baseline_receipt = tick(0)
        stage = acceptance.verify_cycle(state, config, root, receipt=baseline_receipt, **call)

        for index, expected in enumerate(acceptance.CASES, 1):
            assert stage["actions"][0]["operation"] == "publish_test_homepage"
            # Serve only the bytes the explicit publishing action selected.
            origin = page.read_bytes()
            acceptance.verify_cycle(state, config, root, **call)
            manual = tick(index * 10, "manual")
            with pytest.raises(ValueError, match="scheduled"):
                acceptance.verify_cycle(state, config, root, receipt=manual, **call)
            receipt = tick(index * 10 + 1)
            if expected != "no_change":
                receipt = tick(index * 10 + 2)
                now = datetime.now(timezone.utc).isoformat()
                reporting.materialize_window_events(state, window_start=started, window_end=now)
                pending = acceptance.verify_cycle(state, config, root, receipt=receipt, **call)
                assert pending["cases"][-1]["status"] == "pending"
                assert pending["cases"][-1]["fact_review"]["disposition"] == "pending_review"
                review = state.pending_agent_reviews()[-1]
                state.db.execute("UPDATE event_ledger SET disposition='publish' WHERE event_id=?", (review["event_id"],))
                state.db.commit()
                assert not state.unreported_public_events(through=now)
            stage = acceptance.verify_cycle(state, config, root, receipt=receipt, **call)
            assert stage["cases"][-1]["scenario"] == expected
            assert stage["cases"][-1]["status"] == "passed"
        assert stage["control_acceptance_ready"] and not stage["actions"]
        assert acceptance.control_schedule(config, state) == config
    finally:
        state.close()


def test_isolated_delivery_requires_matching_external_and_local_receipts(tmp_path, monkeypatch):
    live, production, prod_config = runtime(tmp_path / "production")
    copy, sandbox, config = runtime(tmp_path / "sandbox")
    live.close()
    outputs = config["outputs"]["public"]
    outputs["document"] = {"enabled": True, "folder_token": "fixture-folder"}
    outputs["message"]["target_id"] = "oc_private_fixture"
    monkeypatch.setattr(grokbot_delivery_check, "load_config",
                        lambda paths: config if paths == sandbox else prod_config)
    start = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    key = "sandbox-weekly"
    end = datetime.now(timezone.utc).isoformat()
    url = "https://example.feishu.cn/docx/isolated"
    report = {"audience": "public", "output_kind": "weekly", "period": "fixture",
              "title": "Sandbox", "report_path": "sandbox.md", "window_start": start, "window_end": end}
    copy.prepare_report(key=key, event_ids=["test-event"], content_hash="fixture", **report)
    copy.prepare_delivery(key="delivery", report_key=key, **report)
    copy.update_delivery("delivery", status="completed", doc_url=url, message_id="om_fixture")
    copy.close()
    receipt = {"report_key": key, "doc_url": url, "message_id": "om_fixture", "folder_token": "fixture-folder",
               "target_id": "oc_private_fixture", "documents": 1, "messages": 1,
               "observed_at": datetime.now(timezone.utc).isoformat(), "evidence_ref": "sandbox-readback:fixture"}
    assert grokbot_delivery_check.verify_delivery(sandbox, production, receipt)["status"] == "passed"
    with pytest.raises(ValueError, match="exactly one"):
        grokbot_delivery_check.verify_delivery(sandbox, production, {**receipt, "messages": 2})
    with pytest.raises(ValueError, match="does not match"):
        grokbot_delivery_check.verify_delivery(sandbox, production, {**receipt, "message_id": "om_wrong"})
    prod_config["outputs"]["public"]["message"]["target_id"] = "oc_private_fixture"
    with pytest.raises(ValueError, match="overlaps"):
        grokbot_delivery_check.verify_delivery(sandbox, production, receipt)
