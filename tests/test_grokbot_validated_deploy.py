from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile

import pytest

from people_tracking_feishu.config import normalize_answers, secure_write_json
from people_tracking_feishu.state import PortableState


ROOT = Path(__file__).resolve().parents[1]


def installer_module():
    spec = importlib.util.spec_from_file_location(
        "test_validated_installer", ROOT / "deploy/feishu/install_bundle.py"
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    return installer


def test_validated_adoption_is_explicit_and_requires_existing_database(tmp_path, monkeypatch):
    installer = installer_module()
    monkeypatch.setattr(installer, "choose_python", lambda _: {"ok": True, "selected": "/python"})
    config_root = tmp_path / "config"
    state_root = tmp_path / "state"
    state_root.mkdir()
    monkeypatch.setenv("PEOPLE_TRACKING_FEISHU_CONFIG_ROOT", str(config_root))
    monkeypatch.setenv("PEOPLE_TRACKING_FEISHU_STATE_ROOT", str(state_root))
    config = config_root / "config.json"
    payload = {"schema_version": "people-tracking-config-v1", "state": "validated",
               "runtime": {"mode": "claude_lark_cli"}}
    secure_write_json(config, payload)
    args = ["--dry-run", "--runtime-mode", "grokbot", "--grokbot-runtime-migration"]

    with pytest.raises(RuntimeError, match="previously enabled"):
        installer.plan(installer.parser().parse_args([*args, "--upgrade"]), ROOT, tmp_path)
    with pytest.raises(RuntimeError, match="existing regular database"):
        installer.plan(installer.parser().parse_args([*args, "--grokbot-adopt-validated"]), ROOT, tmp_path)

    database = state_root / "people-tracking.sqlite3"
    database.touch()
    adoption_args = installer.parser().parse_args([*args, "--grokbot-adopt-validated"])
    plan = installer.plan(adoption_args, ROOT, tmp_path)
    assert plan["existing_setup"]["phase"] == "validated_adoption"
    assert plan["runtime_mode"] == "grokbot"
    assert plan["scheduled_jobs_added_by_installer"] == []
    assert json.loads(config.read_text()) == payload

    secure_write_json(config, {**payload, "state": "draft"})
    with pytest.raises(RuntimeError, match="previously validated"):
        installer.plan(adoption_args, ROOT, tmp_path)


def test_packaged_grokbot_deploy_reuses_validated_configuration_without_enabling(tmp_path):
    installer = installer_module()
    candidate = installer.choose_python(None)
    if not candidate["ok"]:
        pytest.skip("portable installer needs Python 3.11 or 3.12")
    python = candidate["selected"]
    output = tmp_path / "release"
    built = subprocess.run(
        [sys.executable, str(ROOT / "scripts/build_feishu_release.py"), "--output-dir", str(output)],
        capture_output=True, text=True, check=True,
    )
    archive = Path(json.loads(built.stdout)["archive"])
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert archive.with_suffix(".zip.sha256").read_text().split()[0] == digest
    with zipfile.ZipFile(archive) as package:
        package.extractall(output)
    release = output / archive.stem

    config_root = tmp_path / "old-config"
    state_root = tmp_path / "old-state"
    state_root.mkdir()
    config = config_root / "config.json"
    payload = normalize_answers({
        "runtime": {"mode": "claude_lark_cli"},
        "master_database": {
            "mode": "existing_base", "url": "https://example.feishu.cn/base/fixture?table=tblFixture",
        },
    })
    secure_write_json(config, {**payload, "state": "validated"})
    database = state_root / "people-tracking.sqlite3"
    state = PortableState(database)
    try:
        state.set_meta("legacy_marker", {"retained": True})
    finally:
        state.close()
    database_before = hashlib.sha256(database.read_bytes()).hexdigest()
    config_before = config.read_bytes()
    routine = tmp_path / "routine.json"
    secure_write_json(routine, {
        "task_id": "incumbent-sunday", "schedule": "0 17 * * 0", "timezone": "Asia/Shanghai",
        "enabled": True, "evidence_ref": "fixture-readback", "in_flight": False,
    })
    routine_before = routine.read_bytes()
    evidence = tmp_path / "evidence"
    command = [
        python, str(release / "grokbot_deploy.py"), "--config-root", str(config_root),
        "--state-root", str(state_root), "--install-home", str(tmp_path / "install-home"),
        "--routine-receipt", str(routine), "--evidence-root", str(evidence),
    ]

    preflight = subprocess.run(command, capture_output=True, text=True, check=True, timeout=220)
    prepared = json.loads(preflight.stdout)
    assert prepared["phase"] == "prepared"
    assert prepared["configuration_state"] == "validated"
    assert not (tmp_path / "install-home").exists()
    installed = subprocess.run([*command, "--apply"], capture_output=True, text=True, check=True, timeout=220)
    receipt = json.loads(installed.stdout)
    assert receipt["phase"] == "applied"
    assert receipt["activation_required"] is True
    assert receipt["activation_argv"] == [
        receipt["launcher"], "--config-root", str(config_root), "--state-root", str(state_root),
        "bootstrap", "--confirmation", "确认启用", "--launcher", receipt["launcher"], "--json",
    ]
    assert receipt["resume_argv"] is None
    assert receipt["binding"]["task_id"] == "incumbent-sunday"
    assert receipt["binding"]["schedule"] == "0 17 * * 0"
    assert config.read_bytes() == config_before
    assert routine.read_bytes() == routine_before
    assert hashlib.sha256(database.read_bytes()).hexdigest() == database_before
    backup = evidence / "backup"
    assert (backup / "config.json").read_bytes() == config_before
    with sqlite3.connect(f"{(backup / database.name).as_uri()}?mode=ro", uri=True) as snapshot:
        marker = snapshot.execute("SELECT value_json FROM portable_meta WHERE key='legacy_marker'").fetchone()[0]
        assert json.loads(marker) == {"retained": True}
    status = subprocess.run(
        receipt["post_install_checks"]["runtime_readback"], capture_output=True, text=True, check=True, timeout=30
    )
    assert json.loads(status.stdout)["data"]["configuration"] == "validated"
