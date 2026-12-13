from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path

import pytest

from people_tracking_feishu import cli
from people_tracking_feishu.scheduler import grokbot_tick_lock
from people_tracking_feishu.state import PortableState
from test_reporting_v09 import runtime


def test_grokbot_installer_requires_explicit_legacy_adoption_and_keeps_runtime_roots(
    tmp_path, monkeypatch
):
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "test_portable_installer", root / "deploy/feishu/install_bundle.py"
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    monkeypatch.setattr(installer, "choose_python", lambda _: {"ok": True, "selected": "/python"})
    monkeypatch.setattr(installer, "detect_openclaw_plugin", lambda: pytest.fail("OpenClaw probed"))
    config_root = tmp_path / "persisted-settings"
    state_root = tmp_path / "persisted-state"
    config_root.mkdir()
    state_root.mkdir()
    config = config_root / "config.json"
    config.write_text(json.dumps({
        "schema_version": "people-tracking-config-v1", "state": "enabled",
        "runtime": {"mode": "claude_lark_cli"},
    }))
    config.chmod(0o600)
    database = state_root / "people-tracking.sqlite3"
    database.touch()
    monkeypatch.setenv("PEOPLE_TRACKING_FEISHU_CONFIG_ROOT", str(config_root))
    monkeypatch.setenv("PEOPLE_TRACKING_FEISHU_STATE_ROOT", str(state_root))
    flags = ["--dry-run", "--upgrade", "--runtime-mode", "grokbot"]
    with pytest.raises(RuntimeError, match="differs from the existing configuration"):
        installer.plan(installer.parser().parse_args(flags), root, tmp_path)
    preview = installer.plan(
        installer.parser().parse_args([*flags, "--grokbot-runtime-migration"]), root, tmp_path,
    )
    assert preview["ready_to_apply"]
    assert preview["existing_setup"]["config"] == str(config)
    assert preview["existing_setup"]["database"] == str(database)
    assert preview["dependencies"]["external_host"]["status"] == "unverified"
    assert preview["scheduled_jobs_added_by_installer"] == []
    assert preview["paths"]["skills"] == []
    assert json.loads(config.read_text())["runtime"]["mode"] == "claude_lark_cli"


def test_grokbot_tick_surfaces_operations_and_keeps_regular_diagnostics_local(
    tmp_path, monkeypatch
):
    state, paths, config = runtime(tmp_path)
    state.close()
    config["runtime"] = {"mode": "claude_lark_cli"}
    config["schedule"].update(scan="weekly", weekly_digest="MON 08:30")
    monkeypatch.setenv("PEOPLE_TRACKING_FEISHU_UPGRADE_RUNTIME", "grokbot")
    monkeypatch.setattr(cli, "load_config", lambda _: config)
    monkeypatch.setattr(cli, "_scheduled_scan_due", lambda *args, **kwargs: (False, None))
    monkeypatch.setattr(cli, "has_due_source_work", lambda *args, **kwargs: False)
    monkeypatch.setattr(cli, "_queue_scheduled_authoritative_roster_refresh", lambda *args: None)
    monkeypatch.setattr(cli, "_digest_due_now", lambda kind, *_: kind == "weekly")
    monkeypatch.setattr(
        cli, "deliver_digest", lambda *_args, **_kwargs: {"delivery": {"status": "completed"}}
    )
    observed = {}

    def deliver_developer(_state, _paths, dev_config, **_kwargs):
        observed["scheduled_developer"] = dev_config["outputs"]["developer"]
        return {"delivery": {"status": "completed"}}

    def operations_tick(root, tick, *, developer_target, public_target):
        observed["ops"] = (root, tick["grokbot_host"]["run_id"], developer_target, public_target)
        return {"status": "queued", "actions": [{"operation": "operations_github_issue"}]}

    monkeypatch.setattr(cli, "deliver_developer_digest", deliver_developer)
    monkeypatch.setattr(cli.operations, "observe_tick", operations_tick)
    monkeypatch.setattr(cli.operations, "auto_flush_github",
                        lambda root: {"status": "pending", "reason": "github_cli_unavailable"})
    result = cli.command_schedule_tick(
        argparse.Namespace(
            lark_cli=None, grokbot_task_id="original-task",
            grokbot_run_id="natural-run-opaque", grokbot_trigger="scheduled",
        ),
        paths,
    )
    assert not result.get("agent_turn_required")
    assert result["grokbot_host"]["task_id"] == "original-task"
    assert result["grokbot_host"]["provenance"] == "host_attestation"
    assert result["operations"] == {"status": "queued", "github_delivery": {
        "status": "pending", "reason": "github_cli_unavailable",
    }}
    assert result["weekly_career_coverage"]["status"] in {"no_eligible", "unverified"}
    assert {"operation": "operations_github_issue"} in result["actions"]
    assert observed["scheduled_developer"] == {"local_markdown": {"enabled": True}}
    assert observed["ops"] == (
        paths.state_root, "natural-run-opaque",
        config["outputs"]["developer"]["message"], config["outputs"]["public"]["message"],
    )
    assert config["runtime"]["mode"] == "claude_lark_cli"
    state = PortableState(paths.database)
    try:
        assert state.get_meta("last_grokbot_tick")["run_id"] == "natural-run-opaque"
        assert state.get_meta("last_grokbot_scheduled_tick")["run_id"] == "natural-run-opaque"
    finally:
        state.close()


def test_weekly_career_coverage_requires_this_cutoff_and_completed_receipts():
    progress = {"eligible_count": 3, "completed_count": 2, "pending_count": 0, "skipped_count": 1,
                "final_cutoff_at": "2026-12-13T17:00:00+08:00", "coverage_through": "2026-12-13T09:00:00Z"}
    assert cli._weekly_career_coverage(progress)["status"] == "complete"
    assert cli._weekly_career_coverage({**progress, "coverage_through": "2026-12-13T08:59:00Z"})["status"] == "partial"
    assert cli._weekly_career_coverage({**progress, "completed_count": 1, "pending_count": 1})["status"] == "partial"
    assert cli._weekly_career_coverage({**progress, "completed_count": 0})["status"] == "unverified"
    assert cli._weekly_career_coverage({"completed_count": 2})["status"] == "unverified"


def test_status_readback_excludes_host_ids_and_observes_exact_state_root(tmp_path, monkeypatch):
    state, paths, config = runtime(tmp_path)
    state.set_meta("last_grokbot_scheduled_tick", {"run_id": "internal-id", "task_id": "secret-task",
                   "trigger": "scheduled", "started_at": "2026-12-13T08:00:00Z", "provenance": "host_attestation"})
    state.close()
    config["runtime"] = {"mode": "grokbot"}
    monkeypatch.setattr(cli, "load_config", lambda *_args, **_kwargs: config)
    result = cli.command_grokbot_status(None, paths)
    assert result["runtime_mode"] == "grokbot" and result["state"] == "present"
    assert result["tracked_people"] == 0
    assert result["last_scheduled_tick"]["trigger"] == "scheduled"
    assert "internal-id" not in json.dumps(result) and "secret-task" not in json.dumps(result)


def test_validated_grokbot_returns_activation_required_and_keeps_exact_roots(tmp_path, monkeypatch):
    state, paths, config = runtime(tmp_path)
    state.close()
    config.update(state="validated", runtime={"mode": "grokbot"})
    monkeypatch.setattr(cli, "load_config", lambda *_args, **_kwargs: config)
    monkeypatch.setenv("PEOPLE_TRACKING_FEISHU_CONFIG_ROOT", str(tmp_path / "wrong-config"))
    monkeypatch.setenv("PEOPLE_TRACKING_FEISHU_STATE_ROOT", str(tmp_path / "wrong-state"))
    args = argparse.Namespace(launcher=tmp_path / "existing-launcher")
    handoff = cli._install_configured_scheduler(config, args, paths)
    assert handoff["tick_argv"] == [str(args.launcher), "--config-root", str(paths.config_root),
                                   "--state-root", str(paths.state_root), "schedule-tick", "--json"]

    resume = cli.command_upgrade_resume(args, paths)
    tick = cli.command_schedule_tick(args, paths)
    assert resume["status"] == tick["status"] == "activation_required"
    assert resume["required_confirmation"] == tick["required_confirmation"] == "确认启用"
    assert resume["public_delivery_blocked"] and tick["public_delivery_blocked"]
    assert tick["skipped"] and not resume["actions"] and not tick["actions"]
    assert cli.command_grokbot_status(args, paths)["activation_required"] is True
    assert config["state"] == "validated"


def test_grokbot_resume_does_not_report_a_verified_task_or_edit_existing_debug_settings(
    tmp_path, monkeypatch
):
    state, paths, config = runtime(tmp_path)
    settings = {"enabled": True, "use_existing_outputs": False}
    state.set_meta(cli.debug_status.SETTINGS, settings)
    state.close()
    config["runtime"] = {"mode": "grokbot"}
    monkeypatch.setattr(cli, "load_config", lambda _: config)
    monkeypatch.setattr(cli, "refresh_existing_openclaw", lambda *a, **kw: pytest.fail("unexpected scheduler"))
    launcher = tmp_path / "launcher"
    result = cli.command_upgrade_resume(argparse.Namespace(launcher=str(launcher)), paths)
    assert result["existing_schedule_verified"] is False
    assert result["scheduler"]["status"] == "external_task_unverified"
    assert result["scheduler"]["tick_argv"] == [
        str(launcher), "--config-root", str(paths.config_root),
        "--state-root", str(paths.state_root), "schedule-tick", "--json",
    ]
    assert result["actions"] == []
    state = PortableState(paths.database)
    try:
        assert state.get_meta(cli.debug_status.SETTINGS) == settings
    finally:
        state.close()


def test_grokbot_preserves_single_core_writer_and_requires_complete_run_refs(tmp_path, monkeypatch):
    state, paths, config = runtime(tmp_path)
    state.close()
    config["runtime"] = {"mode": "grokbot"}
    monkeypatch.setattr(cli, "load_config", lambda _: config)
    with pytest.raises(ValueError, match="requires task ID"):
        cli.command_schedule_tick(argparse.Namespace(grokbot_run_id="no-task-id"), paths)
    with grokbot_tick_lock(paths.state_root) as acquired:
        assert acquired
        result = cli.command_schedule_tick(argparse.Namespace(), paths)
    assert result["status"] == "grokbot_tick_already_running"
    assert result["public_delivery_blocked"]
    assert result["actions"] == []
