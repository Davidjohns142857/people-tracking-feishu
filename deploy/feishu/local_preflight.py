#!/usr/bin/env python3
"""Validate the unpacked release using an isolated home and loopback HTTP."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


PACKAGE = Path(__file__).resolve().parent


def _fixture(name: str, body: str, directory: Path) -> Path:
    file = directory / name
    file.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    file.chmod(0o700)
    return file


def preflight(root: Path, python: str) -> dict:
    """Run the same installer and launcher used on the target, with inert tools."""
    root.mkdir(parents=True, mode=0o700)
    home = root / "isolated-home"
    (home / ".openclaw").mkdir(parents=True, mode=0o700)
    fixture_bin = root / "fixture-bin"
    fixture_bin.mkdir(mode=0o700)
    temp = root / "tmp"
    temp.mkdir(mode=0o700)
    config = home / ".config" / "people-tracking-feishu"
    state = home / ".local" / "state" / "people-tracking-feishu"
    _fixture(
        "openclaw",
        """case "$*" in
  "plugins list --json") printf '%s\n' '{"plugins":[{"id":"feishu","fixture":true}]}' ;;
  "--version") printf '%s\n' "OpenClaw fixture" ;;
  *) exit 64 ;;
esac""",
        fixture_bin,
    )
    lark = _fixture(
        "lark-cli",
        'if [ "$*" = "--version" ]; then printf "%s\\n" "lark-cli 1.0.82"; else exit 64; fi',
        fixture_bin,
    )
    env = {
        **os.environ,
        "PATH": str(fixture_bin) + os.pathsep + os.environ.get("PATH", os.defpath),
        "TMPDIR": str(temp),
        "PEOPLE_TRACKING_FEISHU_CONFIG_ROOT": str(config),
        "PEOPLE_TRACKING_FEISHU_STATE_ROOT": str(state),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
    }
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    steps = []
    evidence = {
        "ok": False, "scope": "isolated installer fixture and real loopback HTTP",
        "host_tools_are_simulated": True, "production_verified": False, "remote_status": "not_connected",
        "steps": steps, "root": str(root),
    }

    def run(name, command, *, expected=0, environment=None):
        completed = subprocess.run(command, cwd=PACKAGE, env=environment or env, capture_output=True, timeout=180, check=False)
        stdout, stderr = root / f"{name}.json", root / f"{name}.stderr.log"
        stdout.write_bytes(completed.stdout)
        stderr.write_bytes(completed.stderr)
        steps.append({"name": name, "exit_code": completed.returncode, "stdout": str(stdout), "stderr": str(stderr)})
        if completed.returncode != expected:
            raise RuntimeError(f"{name} exited {completed.returncode}; expected {expected}")
        return json.loads(completed.stdout)

    try:
        if not run("manifest", [python, "-B", "verify_release.py"]).get("ok"):
            raise RuntimeError("package manifest verification failed")
        installer = [
            python, "-B", "install_bundle.py", "--home", str(home), "--python", python,
            "--runtime-mode", "openclaw", "--lark-cli", str(lark),
        ]
        for action in ("doctor", "dry-run"):
            result = run(action, [*installer, "--" + action])
            if not result.get("ok") or not result.get("plan", {}).get("ready_to_apply"):
                raise RuntimeError(f"{action} returned ready_to_apply=false")
        result = run("install", [*installer, "--apply"])
        installed = result["result"]
        if installed.get("installation_phase") != "fresh" or not installed.get("installed"):
            raise RuntimeError("isolated installation did not complete")
        launcher = Path(installed["state"]["launcher"]).resolve()
        if not launcher.is_relative_to(home):
            raise RuntimeError("installed launcher is outside the isolated home")
        decoy = root / "unbound-runtime"
        doctor = run("bound-launcher-doctor", [str(launcher), "doctor", "--json"], environment={
            **env, "PEOPLE_TRACKING_FEISHU_CONFIG_ROOT": str(decoy / "config"),
            "PEOPLE_TRACKING_FEISHU_STATE_ROOT": str(decoy / "state"),
        })
        if doctor["data"]["configuration"]["path"] != str(config / "config.json") or decoy.exists():
            raise RuntimeError("installed launcher did not retain its configured runtime roots")
        local_root = root / "control-http"
        validation = [str(launcher), "validation-profile"]
        smoke = run("http-smoke", [*validation, "smoke", "--root", str(local_root),
                                  "--subject-name", "Offline Release Fixture", "--json"])
        data = smoke["data"]
        evaluation = data["evaluation"]
        expected = ["baseline", "candidate", "changed", "candidate", "changed", "candidate", "changed", "unchanged", "unchanged"]
        scenarios = {item["scenario"]: item["status"] for item in evaluation["results"]}
        if not smoke["ok"] or data["decisions"] != expected or data["local_http_verified"] is not True or (
            evaluation["evidence_source"] != "local" or evaluation["production_scheduler_verified"]
            or scenarios != dict.fromkeys(("current", "historical_backfill", "undated", "no_change"), "passed")
        ):
            raise RuntimeError("local HTTP evidence did not cover the four expected cases")
        negative = run("remote-missing", [*validation, "check", "--root", str(local_root),
                                         "--evidence-source", "remote", "--require-transport", "--json"], expected=4)
        reconcile = run("reconcile-missing", [*validation, "reconcile", "--root", str(local_root), "--json"], expected=4)
        if negative["data"]["acceptance_ready"] or reconcile["data"]["status"] == "passed":
            raise RuntimeError("missing target evidence returned success")
        evidence.update(ok=True, local_http_cases=scenarios, production_verified=False,
                        validation_result=str(local_root / "validation-result.json"),
                        release=installed["state"]["version"])
    except (OSError, KeyError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        evidence["error"] = str(exc)
    finally:
        (root / "preflight-result.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="new directory for isolated evidence and runtime")
    parser.add_argument("--python", default=sys.executable, help="Python 3.11/3.12 for the packaged installer")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        evidence = preflight(args.root.resolve(), args.python)
    except OSError as exc:
        evidence = {"ok": False, "error": str(exc)}
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0 if evidence["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
