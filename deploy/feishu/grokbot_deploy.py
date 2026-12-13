#!/usr/bin/env python3
"""Prepare and install a verified release for an incumbent Grokbot task."""

from __future__ import annotations

import argparse
import fcntl
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys


RELEASE = Path(__file__).resolve().parent


def _save(path: Path, data: dict) -> None:
    pending = path.with_suffix(".next")
    pending.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pending.replace(path)


def _call(args: list[str], output: Path) -> dict:
    run = subprocess.run(args, cwd=RELEASE, capture_output=True, check=False, timeout=180)
    output.write_bytes(run.stdout or run.stderr)
    if run.returncode:
        raise RuntimeError(f"{output.stem} failed; inspect the private command receipt")
    result = json.loads(run.stdout)
    if not result.get("ok"):
        raise RuntimeError(f"{output.stem} did not pass; inspect the private command receipt")
    return result


def _backup(database: Path, config: Path, root: Path) -> None:
    root.mkdir(mode=0o700)
    shutil.copyfile(config, root / "config.json")
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as live:
        with sqlite3.connect(root / database.name) as copy:
            live.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise RuntimeError("SQLite backup failed integrity check")


def _routine(path: Path, *, apply: bool) -> dict:
    if path.stat().st_size > 16384:
        raise ValueError("routine receipt is too large")
    data = json.loads(path.read_text(encoding="utf-8"))
    required = {"task_id", "schedule", "timezone", "enabled", "evidence_ref", "in_flight"}
    if not isinstance(data, dict) or not required <= set(data):
        raise ValueError("existing routine readback receipt is required")
    if any(not isinstance(data[k], str) or not data[k].strip()
           for k in ("task_id", "schedule", "timezone", "evidence_ref")) or any(
               type(data[k]) is not bool for k in ("in_flight", "enabled")):
        raise ValueError("existing routine readback receipt has invalid fields")
    if apply and data["in_flight"]:
        raise ValueError("wait for the existing Grokbot execution to finish before applying")
    return {k: data[k] for k in sorted(required)}


def deploy(args) -> dict:
    root = args.evidence_root.resolve()
    config_root = args.config_root.resolve()
    state_root = args.state_root.resolve()
    if root == config_root or root == state_root or root.is_relative_to(RELEASE):
        raise ValueError("use a separate private evidence directory outside the release")
    config, database = config_root / "config.json", state_root / "people-tracking.sqlite3"
    if not config.is_file() or not database.is_file():
        raise ValueError("existing Grokbot config and database roots must be identified")
    routine = _routine(args.routine_receipt, apply=args.apply)
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    record_file = root / "deployment.json"
    python = sys.executable
    version = (RELEASE / "VERSION").read_text(encoding="utf-8").strip()
    flags = ["--home", str(args.install_home.resolve()), "--python", python, "--runtime-mode", "grokbot",
             "--grokbot-runtime-migration", "--config-root", str(config_root),
             "--state-root", str(state_root)]
    if args.skill_root:
        flags.extend(["--grokbot-skill-root", str(args.skill_root.resolve())])
    installer = [python, "-B", str(RELEASE / "install_bundle.py"), *flags]
    binding = {"version": version, "config_root": str(config_root), "state_root": str(state_root),
               "task_id": routine["task_id"], "schedule": routine["schedule"],
               "timezone": routine["timezone"], "enabled": routine["enabled"],
               "install_home": str(args.install_home.resolve()),
               "skill_root": str(args.skill_root.resolve()) if args.skill_root else None}
    lock_path = state_root / ".grokbot-tick.lock"
    lock = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "wb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if record_file.is_file():
            previous = json.loads(record_file.read_text(encoding="utf-8"))
            if previous["binding"] != binding:
                raise ValueError("deployment evidence belongs to a different runtime or routine")
            if previous["phase"] == "applied":
                return previous
            if previous["phase"] == "applying":
                raise RuntimeError("prior install was interrupted; verify live install receipt before any retry")
        existing_config = config.read_bytes()
        payload = json.loads(existing_config)
        configuration_state = payload.get("state") if isinstance(payload, dict) else None
        if configuration_state not in {"enabled", "validated"}:
            raise ValueError("Grokbot migration requires an existing enabled or validated configuration")
        installer.append("--upgrade" if configuration_state == "enabled" else "--grokbot-adopt-validated")
        _call([python, "-B", str(RELEASE / "verify_release.py")], root / "manifest.json")
        for mode in ("doctor", "dry-run"):
            result = _call([*installer, "--" + mode], root / (mode + ".json"))
            if not result["plan"]["ready_to_apply"]:
                raise RuntimeError(f"{mode} is blocked; inspect the private install plan")
        record = {"ok": True, "phase": "prepared", "binding": binding,
                  "routine_evidence": routine["evidence_ref"], "scope": "readback and isolated compatibility",
                  "configuration_state": configuration_state, "activation_required": configuration_state == "validated",
                  "prepared_at": datetime.now(timezone.utc).isoformat(), "production_verified": False}
        _save(record_file, record)
        if not args.apply:
            return record
        if config.read_bytes() != existing_config:
            raise RuntimeError("existing Grokbot configuration changed during installation planning")
        backup = root / "backup"
        _backup(database, config, backup)
        _save(record_file, {**record, "phase": "applying", "backup": str(backup)})
        result = _call([*installer, "--apply"], root / "install.json")["result"]
        installed = result["state"]
        if not result["installed"] or installed["version"] != version or config.read_bytes() != existing_config:
            raise RuntimeError("install receipt or preserved configuration failed validation")
        activation_required = record["activation_required"]
        if result.get("activation_required", False) != activation_required or (
            activation_required and (result.get("resume_argv") or not result.get("activation_argv"))
        ):
            raise RuntimeError("installation activation receipt does not match the preflight")
        record.update(phase="applied", scope=("installed; confirmed activation still required"
                                             if activation_required else "installed; existing scheduled run still needs validation"),
                      backup=str(backup), launcher=installed["launcher"], release_dir=installed["release"],
                      activation_argv=result.get("activation_argv"),
                      resume_argv=result["resume_argv"], post_install_checks={
                          "runtime_readback": [installed["launcher"], "grokbot-status", "--json"],
                          "github_write_receipt": [installed["launcher"], "operations", "verify-github", "--json"],
                      })
        _save(record_file, record)
        return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-root", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--install-home", required=True, type=Path)
    parser.add_argument("--routine-receipt", required=True, type=Path)
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--skill-root", type=Path)
    parser.add_argument("--apply", action="store_true")
    os.umask(0o077)
    try:
        result = deploy(parser.parse_args())
    except (ValueError, KeyError, OSError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired) as exc:
        result = {"ok": False, "error_type": type(exc).__name__, "reason": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
