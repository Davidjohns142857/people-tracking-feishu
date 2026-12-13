"""Durable, allowlisted operations receipts for an external host Agent."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from . import __version__


DEFAULT_REPOSITORY = "Davidjohns142857/people-tracking-ops"
SCHEMA = "people-tracking-operations-receipt-v1"
# Descriptions are intentionally fixed. Never use source IDs, exception text,
# tool output, document contents, names, paths, or environment as issue data.
FAULTS = {
    "host_runtime_blocked": ("host", True, "宿主无法继续定时运行"),
    "deployment_failed": ("host", True, "部署或状态迁移验收失败"),
    "scheduled_run_missing": ("host", True, "未收到预定的宿主运行记录"),
    "roster_read_failed": ("roster", True, "权威名单读取不完整，已暂停出刊"),
    "roster_permission_denied": ("roster", True, "权威名单读取权限失效"),
    "master_sync_failed": ("roster", False, "飞书人员总表同步失败"),
    "homepage_degraded": ("scan", False, "部分主页未完成健康抓取"),
    "scholar_degraded": ("scan", False, "部分 Scholar 来源检查失败"),
    "github_degraded": ("scan", False, "部分 GitHub 来源检查失败"),
    "linkedin_degraded": ("scan", False, "部分 LinkedIn 来源检查失败"),
    "scan_validation_failed": ("scan", False, "扫描未通过质量检查"),
    "control_homepage_failed": ("control", False, "控制主页验收失败"),
    "search_unavailable": ("search", False, "公开搜索未完成，保留未覆盖范围"),
    "source_read_unavailable": ("search", False, "公开来源原文未完成读取"),
    "career_coverage_incomplete": ("search", False, "周报创业与任职检索覆盖未完成"),
    "review_apply_failed": ("review", False, "事实审核未成功回填"),
    "editorial_failed": ("report", False, "周报编排未完成"),
    "delivery_failed": ("delivery", True, "正式飞书周报投递失败"),
    "github_transport_verification": ("verification", False, "GitHub 运维写入验收"),
}
_SOURCE_FAULTS = {
    "homepage": "homepage_degraded", "scholar": "scholar_degraded",
    "github": "github_degraded", "linkedin": "linkedin_degraded",
}
_COMMAND_FAULTS = {
    "review-apply": "review_apply_failed", "review-supplement": "review_apply_failed",
    "digest-review-apply": "editorial_failed", "career-search-apply": "search_unavailable",
    "conference-watch-apply": "source_read_unavailable",
}
_CHANNELS = {"github", "feishu"}
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
_KEY = re.compile(r"[0-9a-f]{32}\Z")
_MAX_ACTIONS = 20
_MAX_COUNT = 10_000_000
_GITHUB_PROBE_CODE = "github_transport_verification"
_GITHUB_AUTO_BACKOFF = timedelta(minutes=15)


class GitHubUnavailable(Exception):
    """A safe, fixed reason code from the local GitHub adapter."""

    def __init__(self, reason: str, http_status: int | None = None):
        super().__init__(reason)
        self.http_status = http_status


class GitHubRejected(GitHubUnavailable):
    """GitHub explicitly rejected a request without creating the issue."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def _repository(value: str) -> str:
    if not isinstance(value, str) or not _REPO.fullmatch(value):
        raise ValueError("operations requires a literal GitHub owner/repository")
    return value


def _target(message, public_message=None) -> dict | None:
    message = _mapping(message)
    public_message = _mapping(public_message)
    target_kind = message.get("target_kind")
    target_id = message.get("target_id")
    prefix = {"chat": "oc_", "user": "ou_"}.get(target_kind) if isinstance(target_kind, str) else None
    if (message.get("enabled") is not True or not prefix or not isinstance(target_id, str)
            or not re.fullmatch(prefix + r"[A-Za-z0-9_-]{1,128}", target_id)):
        return None
    if public_message.get("target_id") == target_id:
        return None
    return {"target_kind": target_kind, "target_id": target_id}


@contextmanager
def _db(state_root: Path):
    root = Path(state_root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    database = root / "operations.sqlite3"
    descriptor = os.open(database, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    os.close(descriptor)
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    try:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS ops_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ops_incidents(
                incident_key TEXT PRIMARY KEY,
                code TEXT NOT NULL,
                version TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                observations INTEGER NOT NULL,
                affected_count INTEGER,
                resolved_at TEXT,
                github_repo TEXT,
                github_attempted INTEGER NOT NULL DEFAULT 0,
                github_issue_number INTEGER,
                feishu_target TEXT,
                feishu_attempted INTEGER NOT NULL DEFAULT 0,
                feishu_message_id TEXT
            );
        """)
        with connection:
            yield connection
    finally:
        connection.close()


def _read(connection, key: str, default=None):
    row = connection.execute("SELECT value FROM ops_meta WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def _write(connection, key: str, value) -> None:
    connection.execute("INSERT OR REPLACE INTO ops_meta VALUES(?,?)", (key, json.dumps(value)))


def _record(connection, code: str, count: int | None = None) -> str:
    if code not in FAULTS:
        raise ValueError("unknown operations fault")
    if type(count) is not int or not 1 <= count <= _MAX_COUNT:
        count = None
    connection.execute("INSERT OR IGNORE INTO ops_meta VALUES('instance',?)", (json.dumps(uuid4().hex),))
    instance = _read(connection, "instance")
    old = connection.execute("""
        SELECT incident_key FROM ops_incidents WHERE code=? AND version=? AND resolved_at IS NULL
        ORDER BY first_seen_at LIMIT 1
    """, (code, __version__)).fetchone()
    key = (old["incident_key"] if old else
           hashlib.sha256(f"{instance}:{__version__}:{code}:{uuid4().hex}".encode()).hexdigest()[:32])
    now = _now()
    connection.execute("""
        INSERT INTO ops_incidents(incident_key,code,version,first_seen_at,last_seen_at,observations,affected_count)
        VALUES(?,?,?,?,?,1,?)
        ON CONFLICT(incident_key) DO UPDATE SET
            last_seen_at=excluded.last_seen_at, observations=min(10000000, observations+1),
            affected_count=coalesce(excluded.affected_count,affected_count)
    """, (key, code, __version__, now, now, count))
    return key


def _recover(connection, code: str) -> int:
    if code not in FAULTS:
        raise ValueError("unknown operations fault")
    return connection.execute("""
        UPDATE ops_incidents SET resolved_at=? WHERE code=? AND resolved_at IS NULL
    """, (_now(), code)).rowcount


def _event_faults(envelope: dict) -> dict[str, int | None]:
    """Project trusted local outcome fields into fixed categories, never arbitrary text."""
    command = envelope.get("command")
    tick = _mapping(envelope.get("data", envelope))
    if envelope.get("ok") is False:
        code = _COMMAND_FAULTS.get(command) if isinstance(command, str) else None
        if code:
            return {code: None}
        if command != "schedule-tick":
            return {}
        if not isinstance(envelope.get("data"), dict):
            return {"host_runtime_blocked": None}
    if command == "career-search-apply":
        if tick.get("idempotent_replay") is True:
            return {}
        faults = {}
        for field, code in (("search_unavailable", "search_unavailable"),
                            ("search_partial", "source_read_unavailable")):
            count = tick.get(field)
            if type(count) is int and 1 <= count <= _MAX_COUNT:
                faults[code] = count
        return faults
    faults = {}
    if tick.get("agent_turn_required") is True:
        faults["host_runtime_blocked"] = None
    if tick.get("roster_sync_failed") is True:
        faults["roster_read_failed"] = None
    if tick.get("scan_error") or (
        tick.get("validation_failed") is True and not faults
    ):
        faults["scan_validation_failed"] = None
    career_coverage = _mapping(tick.get("weekly_career_coverage"))
    if career_coverage.get("status") in ("partial", "unverified"):
        pending = career_coverage.get("pending_count")
        if type(pending) is not int or pending < 1:
            eligible, completed, skipped = (
                career_coverage.get(key) for key in ("eligible_count", "completed_count", "skipped_count")
            )
            if all(type(count) is int and count >= 0 for count in (eligible, completed, skipped)):
                pending = eligible - completed - skipped
        faults["career_coverage_incomplete"] = pending if type(pending) is int and pending > 0 else None
    raw_actions = tick.get("actions")
    for action in (raw_actions[:200] if isinstance(raw_actions, list) else []):
        action = _mapping(action)
        operation = action.get("operation")
        if operation == "scan_control_homepage" and action.get("error"):
            faults["control_homepage_failed"] = None
        if operation == "sync_visible_master_after_scan" and action.get("error"):
            faults["master_sync_failed"] = None
        if operation == "scan_due_only":
            validation = _mapping(_mapping(action.get("result")).get("validation"))
            coverage = _mapping(validation.get("coverage_by_kind"))
            for kind, code in _SOURCE_FAULTS.items():
                failed = _mapping(coverage.get(kind)).get("failed")
                if type(failed) is int and failed > 0:
                    faults[code] = failed
        if operation in ("digest_daily", "digest_weekly"):
            delivery = _mapping(_mapping(action.get("public")).get("delivery"))
            if delivery.get("status") == "failed":
                faults["delivery_failed"] = None
    return faults


def _issue_content(row) -> tuple[str, str]:
    stage, urgent, description = FAULTS[row["code"]]
    title = f"人员跟踪 · {description} [{row['code']}]"
    body = "\n".join((
        ("合成验收回执，用于验证私有 GitHub 运维链路，不代表生产故障。"
         if row["code"] == _GITHUB_PROBE_CODE
         else "由人员跟踪 Skill 自动登记。仅包含脱敏字段。"),
        "",
        f"- 阶段 `{stage}`",
        f"- 故障类别 `{row['code']}`",
        f"- 优先级 `{'important' if urgent else 'normal'}`",
        f"- 版本 `{row['version']}`",
        f"- 首次发现（UTC） `{row['first_seen_at']}`",
        f"- 部署内累计记录 `{row['observations']}`",
        *([f"- 最近受影响数量 `{row['affected_count']}`"] if row["affected_count"] is not None else []),
        *([f"- 已恢复（UTC） `{row['resolved_at']}`"] if row["resolved_at"] else []),
        "",
        f"<!-- people-tracking-incident:{row['incident_key']} -->",
    ))
    return title, body


def _actions(connection, repository: str) -> list[dict]:
    target = _read(connection, "developer_target")
    urgent_codes = tuple(code for code, (_, urgent, _) in FAULTS.items() if urgent)
    pending = connection.execute("""
        SELECT * FROM ops_incidents WHERE github_issue_number IS NULL
           OR (feishu_message_id IS NULL AND resolved_at IS NULL AND code IN (%s))
        ORDER BY first_seen_at,incident_key
    """ % ",".join("?" for _ in urgent_codes), urgent_codes)
    alerts, github = [], []
    for row in pending:
        key = row["incident_key"]
        _, urgent, description = FAULTS[row["code"]]
        if row["github_issue_number"] is None:
            title, body = _issue_content(row)
            github.append({
                "operation": "operations_github_issue", "repository": row["github_repo"] or repository,
                "requires_visibility": "private", "incident_key": key, "title": title, "body": body,
                "mode": "reconcile_only" if row["github_attempted"] else "find_then_claim",
            })
        if urgent and target and row["feishu_message_id"] is None and row["resolved_at"] is None:
            bound_target = json.loads(row["feishu_target"]) if row["feishu_target"] else target
            # A previously attempted Feishu alert keeps its original destination.
            if bound_target != target:
                continue
            issue = row["github_issue_number"]
            link = f"\nGitHub https://github.com/{row['github_repo']}/issues/{issue}" if issue else ""
            alerts.append({
                "operation": "operations_feishu_alert", "audience": "developer",
                "incident_key": key, "target": bound_target,
                "idempotency_key": f"people-tracking-ops-{key}",
                "mode": "reconcile_only" if row["feishu_attempted"] else "find_then_claim",
                "markdown": f"人员跟踪故障 · {description}\n版本 {row['version']} · 回执 {key}{link}",
            })
    alerts.sort(key=lambda action: action["mode"] == "reconcile_only")
    github.sort(key=lambda action: action["mode"] == "reconcile_only")
    return alerts[:_MAX_ACTIONS // 2] + github[:_MAX_ACTIONS // 2]


def observe_tick(state_root: Path, tick: dict, *, developer_target: dict | None = None,
                 public_target: dict | None = None) -> dict:
    """Hook for the Grokbot scheduler. Never makes external writes itself."""
    faults = _event_faults(tick)
    with _db(state_root) as connection:
        _write(connection, "developer_target", _target(developer_target, public_target))
        payload = _mapping(tick.get("data", tick))
        if _mapping(payload.get("weekly_career_coverage")).get("status") == "complete":
            _recover(connection, "career_coverage_incomplete")
        for code, count in faults.items():
            _record(connection, code, count)
        return {"status": "ready", "newly_observed_codes": sorted(faults),
                "actions": _actions(connection, DEFAULT_REPOSITORY)}


def _row(connection, incident_key: str):
    if not _KEY.fullmatch(incident_key):
        raise ValueError("invalid incident key")
    row = connection.execute(
        "SELECT * FROM ops_incidents WHERE incident_key=?", (incident_key,)
    ).fetchone()
    if not row:
        raise ValueError("unknown incident key")
    return row


def claim(state_root: Path, incident_key: str, channel: str, repository: str = DEFAULT_REPOSITORY) -> bool:
    """Atomically reserve one external write. Unknown outcomes require readback."""
    if channel not in _CHANNELS:
        raise ValueError("unknown operations channel")
    with _db(state_root) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = _row(connection, incident_key)
        if channel == "github":
            repository = _repository(repository)
            if row["github_issue_number"] is not None or row["github_attempted"]:
                return False
            if row["github_repo"] and row["github_repo"].casefold() != repository.casefold():
                return False
            connection.execute("UPDATE ops_incidents SET github_attempted=1, github_repo=? WHERE incident_key=?",
                               (repository, incident_key))
        else:
            target = _read(connection, "developer_target")
            if (not target or not FAULTS[row["code"]][1] or row["feishu_attempted"] or row["resolved_at"]
                    or row["feishu_message_id"] is not None):
                return False
            connection.execute("UPDATE ops_incidents SET feishu_attempted=1, feishu_target=? WHERE incident_key=?",
                               (json.dumps(target), incident_key))
        return True


def apply_receipts(state_root: Path, payload: dict, repository: str = DEFAULT_REPOSITORY) -> int:
    if (set(payload) != {"schema", "receipts"} or payload.get("schema") != SCHEMA
            or not isinstance(payload.get("receipts"), list) or len(payload["receipts"]) > _MAX_ACTIONS):
        raise ValueError("invalid operations receipt envelope")
    with _db(state_root) as connection:
        connection.execute("BEGIN IMMEDIATE")
        for receipt in payload["receipts"]:
            row = _row(connection, str(receipt.get("incident_key", "")))
            if receipt.get("operation") == "operations_github_issue":
                allowed = {"operation", "incident_key", "repository", "repository_visibility", "issue_number"}
                repo = _repository(receipt.get("repository"))
                expected = row["github_repo"] or _repository(repository)
                issue = receipt.get("issue_number")
                if (set(receipt) != allowed or repo.casefold() != expected.casefold()
                        or receipt.get("repository_visibility") != "private"
                        or type(issue) is not int or not 1 <= issue < 10**10):
                    raise ValueError("invalid private GitHub issue receipt")
                if row["github_issue_number"] is not None and row["github_issue_number"] != issue:
                    raise ValueError("conflicting issue receipt")
                connection.execute("""
                    UPDATE ops_incidents SET github_repo=?, github_issue_number=? WHERE incident_key=?
                """, (repo, issue, row["incident_key"]))
            elif receipt.get("operation") == "operations_feishu_alert":
                allowed = {"operation", "incident_key", "target_kind", "target_id", "message_id"}
                target = json.loads(row["feishu_target"]) if row["feishu_target"] else _read(connection, "developer_target")
                message_id = receipt.get("message_id")
                if (set(receipt) != allowed or not FAULTS[row["code"]][1] or not target
                        or any(receipt.get(key) != value for key, value in target.items())
                        or not isinstance(message_id, str) or not re.fullmatch(r"om_[A-Za-z0-9_-]{1,128}", message_id)):
                    raise ValueError("invalid Feishu alert receipt")
                if row["feishu_message_id"] is not None and row["feishu_message_id"] != message_id:
                    raise ValueError("conflicting Feishu alert receipt")
                connection.execute("""
                    UPDATE ops_incidents SET feishu_message_id=?, feishu_target=? WHERE incident_key=?
                """, (message_id, json.dumps(target), row["incident_key"]))
            else:
                raise ValueError("unknown operations receipt")
    return len(payload["receipts"])


def _github_api(endpoint: str, request: dict | None = None, *,
                method: str = "POST", deadline: float | None = None):
    command = ["gh", "api", "--hostname", "github.com", "--include", endpoint]
    if request is not None:
        command.extend(("--method", method, "--input", "-"))
    timeout = min(20.0, deadline - time.monotonic()) if deadline is not None else 20.0
    if timeout <= 0:
        raise GitHubRejected("github_time_budget_exhausted")
    try:
        result = subprocess.run(command, input=json.dumps(request) if request is not None else None,
                                capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise GitHubUnavailable("github_request_timeout") from exc
    except FileNotFoundError as exc:
        raise GitHubRejected("github_cli_unavailable") from exc
    except OSError as exc:
        raise GitHubUnavailable("github_cli_unavailable") from exc
    headers, _, body = result.stdout.partition("\n\n")
    status = re.match(r"HTTP/[^ ]+ (\d{3})\b", headers)
    http_status = int(status[1]) if status else None
    if result.returncode and http_status in {400, 401, 403, 404, 405, 410, 415, 422, 429}:
        reasons = {401: "github_authentication_required", 403: "github_forbidden",
                   404: "github_not_accessible", 429: "github_rate_limited"}
        raise GitHubRejected(reasons.get(http_status, "github_request_rejected"), http_status)
    if result.returncode and not status and "gh auth login" in result.stderr:
        raise GitHubRejected("github_authentication_required")
    if result.returncode or not status:
        raise GitHubUnavailable("github_request_failed", http_status)
    try:
        return json.loads(body)
    except (ValueError, TypeError) as exc:
        raise GitHubUnavailable("github_invalid_response") from exc


def _find_issue(repository: str, incident_key: str, *, deadline: float | None = None) -> int | None:
    marker = f"<!-- people-tracking-incident:{incident_key} -->"
    for page in range(1, 11):
        items = _github_api(f"repos/{repository}/issues?state=all&per_page=100&page={page}", deadline=deadline)
        if not isinstance(items, list):
            raise GitHubUnavailable("github_invalid_issue_list")
        for issue in items:
            if "pull_request" not in issue and marker in str(issue.get("body") or ""):
                number = issue.get("number")
                if type(number) is not int or number <= 0:
                    raise GitHubUnavailable("github_invalid_issue_receipt")
                return number
        if len(items) < 100:
            return None
    raise GitHubUnavailable("github_issue_lookup_incomplete")


def _verify_private_repo(repository: str, deadline: float | None) -> None:
    metadata = _mapping(_github_api(f"repos/{repository}", deadline=deadline))
    if (metadata.get("visibility") != "private" or metadata.get("has_issues") is not True
            or str(metadata.get("full_name", "")).casefold() != repository.casefold()):
        raise GitHubUnavailable("github_private_issue_repository_required")


def _create_issue(state_root: Path, action: dict, deadline: float | None) -> int | None:
    repo = action["repository"]
    key = action["incident_key"]
    if not claim(state_root, key, "github", repo):
        return None
    try:
        created = _mapping(_github_api(f"repos/{repo}/issues",
                                       {field: action[field] for field in ("title", "body")},
                                       deadline=deadline))
    except GitHubRejected:
        with _db(state_root) as connection:
            connection.execute("""
                UPDATE ops_incidents SET github_attempted=0
                WHERE incident_key=? AND github_issue_number IS NULL
            """, (key,))
        raise
    number = created.get("number")
    if type(number) is not int or number <= 0:
        raise GitHubUnavailable("github_invalid_issue_receipt")
    return number


def _apply_issue(state_root: Path, repository: str, key: str, number: int) -> None:
    apply_receipts(state_root, {"schema": SCHEMA, "receipts": [{
        "operation": "operations_github_issue", "incident_key": key, "repository": repository,
        "repository_visibility": "private", "issue_number": number,
    }]}, repository=repository)


def _github_failure(exc: GitHubUnavailable | ValueError) -> dict:
    if isinstance(exc, GitHubUnavailable):
        detail = {"reason": str(exc)}
        if exc.http_status is not None:
            detail["http_status"] = exc.http_status
        return detail
    return {"reason": "github_invalid_issue_receipt"}


def flush_github(state_root: Path, repository: str = DEFAULT_REPOSITORY, *,
                 limit: int = 4, deadline: float | None = None) -> dict:
    """Use the already-authorized gh transport, if available. No auth fallback."""
    repository = _repository(repository)
    with _db(state_root) as connection:
        actions = [x for x in _actions(connection, repository)
                   if x["operation"] == "operations_github_issue"][:limit]
    if not actions:
        return {"status": "nothing_to_send", "issue_numbers": []}
    completed = []
    reconciled = []
    unresolved = []
    verified = set()
    try:
        for action in actions:
            repo = action["repository"]
            key = action["incident_key"]
            if repo not in verified:
                _verify_private_repo(repo, deadline)
                verified.add(repo)
            issue = _find_issue(repo, key, deadline=deadline)
            if issue is None:
                issue = _create_issue(state_root, action, deadline)
                if issue is None:
                    unresolved.append(key)
                    continue
            _apply_issue(state_root, repo, key, issue)
            completed.append(issue)
            reconciled.append(key)
    except (GitHubUnavailable, ValueError) as exc:
        return {"status": "pending", **_github_failure(exc), "issue_numbers": completed,
                "incident_keys": reconciled}
    return {"status": "reconciliation_pending" if unresolved else "flushed",
            "issue_numbers": completed, "incident_keys": reconciled, "unresolved_incidents": unresolved}


def auto_flush_github(state_root: Path) -> dict:
    """Try one pending incident with a short budget, then back off on failures."""
    now = datetime.now(timezone.utc)
    with _db(state_root) as connection:
        connection.execute("BEGIN IMMEDIATE")
        retry_at = _read(connection, "github_auto_retry_at")
        if retry_at and now < datetime.fromisoformat(retry_at):
            return {"status": "backoff", "retry_at": retry_at}
        pending = connection.execute(
            "SELECT 1 FROM ops_incidents WHERE github_issue_number IS NULL LIMIT 1",
        ).fetchone()
        if not pending:
            return {"status": "nothing_to_send", "issue_numbers": []}
        # Persist before the external request so concurrent or interrupted
        # routines cannot stampede an unavailable transport.
        retry_at = (now + _GITHUB_AUTO_BACKOFF).isoformat()
        _write(connection, "github_auto_retry_at", retry_at)
    result = flush_github(state_root, limit=1, deadline=time.monotonic() + 5)
    if result["status"] in {"pending", "reconciliation_pending"}:
        return {**result, "retry_at": retry_at}
    with _db(state_root) as connection:
        _write(connection, "github_auto_retry_at", None)
    return result


def pending_actions(state_root: Path) -> list[dict]:
    with _db(state_root) as connection:
        return _actions(connection, DEFAULT_REPOSITORY)


def _probe_issue(repository: str, number: int, key: str, deadline: float) -> str:
    issue = _mapping(_github_api(f"repos/{repository}/issues/{number}", deadline=deadline))
    marker = f"<!-- people-tracking-incident:{key} -->"
    status = issue.get("state")
    if (issue.get("number") != number or marker not in str(issue.get("body") or "")
            or "pull_request" in issue or status not in ("open", "closed")):
        raise GitHubUnavailable("github_probe_readback_mismatch")
    return status


def verify_github(state_root: Path, repository: str = DEFAULT_REPOSITORY) -> dict:
    """Verify this host's current Issues write permission via one synthetic issue."""
    repository = _repository(repository)
    with _db(state_root) as connection:
        connection.execute("BEGIN IMMEDIATE")
        key = _read(connection, "github_probe_incident")
        if key is None:
            key = _record(connection, _GITHUB_PROBE_CODE)
            _write(connection, "github_probe_incident", key)
        row = _row(connection, key)
        title, body = _issue_content(row)
        number = row["github_issue_number"]
        bound_repo = row["github_repo"]
    if bound_repo and bound_repo.casefold() != repository.casefold():
        return {"status": "pending", "phase": "repository", "write_verified": False,
                "reason": "github_probe_repository_mismatch"}
    deadline = time.monotonic() + 25
    phase = "repository"
    try:
        _verify_private_repo(repository, deadline)
        phase = "lookup"
        number = number or _find_issue(repository, key, deadline=deadline)
        if number is None:
            phase = "create_issue"
            number = _create_issue(state_root, {
                "repository": repository, "incident_key": key, "title": title, "body": body,
            }, deadline)
            if number is None:
                raise GitHubUnavailable("github_probe_reconciliation_pending")
        else:
            prior_state = _probe_issue(repository, number, key, deadline)
            phase = "verify_write"
            _github_api(f"repos/{repository}/issues/{number}", {"state": prior_state},
                        method="PATCH", deadline=deadline)
        phase = "readback"
        _probe_issue(repository, number, key, deadline)
        _apply_issue(state_root, repository, key, number)
    except (GitHubUnavailable, ValueError) as exc:
        return {"status": "pending", "phase": phase, "write_verified": False,
                "repository": repository, "incident_key": key, **_github_failure(exc)}
    with _db(state_root) as connection:
        _write(connection, "github_auto_retry_at", None)
    return {"status": "verified", "phase": "readback", "transport": "gh", "write_verified": True,
            "repository": repository, "incident_key": key, "issue_number": number,
            "issue_url": f"https://github.com/{repository}/issues/{number}", "verified_at": _now()}


def heartbeat(state_root: Path, *, max_age_seconds: int | None = None) -> dict:
    with _db(state_root) as connection:
        if max_age_seconds is None:
            _write(connection, "last_scheduled_run_at", _now())
            _recover(connection, "scheduled_run_missing")
            return {"status": "recorded"}
        last = _read(connection, "last_scheduled_run_at")
        healthy = bool(last and (
            datetime.now(timezone.utc) - datetime.fromisoformat(last)
        ).total_seconds() <= max_age_seconds)
        if not healthy:
            _record(connection, "scheduled_run_missing")
        return {"status": "healthy" if healthy else "missed", "last_scheduled_run_at": last,
                "actions": _actions(connection, DEFAULT_REPOSITORY)}


def _read_input(path: Path) -> dict:
    with path.open("rb") as stream:
        content = stream.read(16_000_001)
    if len(content) > 16_000_000:
        raise ValueError("operations input exceeds limit")
    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        raise ValueError("operations input must be an object")
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="people-tracking-operations")
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--repository", default=DEFAULT_REPOSITORY)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("observe", "apply"):
        commands.add_parser(name).add_argument("--input", type=Path, required=True)
    fault = commands.add_parser("fault")
    fault.add_argument("--code", choices=sorted(FAULTS), required=True)
    fault.add_argument("--count", type=int)
    commands.add_parser("recover").add_argument("--code", choices=sorted(FAULTS), required=True)
    reserve = commands.add_parser("claim")
    reserve.add_argument("--channel", choices=sorted(_CHANNELS), required=True)
    reserve.add_argument("--incident-key", required=True)
    for name in ("actions", "flush-github", "verify-github", "heartbeat-record"):
        commands.add_parser(name)
    commands.add_parser("heartbeat-check").add_argument("--max-age-seconds", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        repository = _repository(args.repository)
        if args.command == "apply":
            result = {"applied": apply_receipts(args.state_root, _read_input(args.input), repository)}
        elif args.command == "claim":
            result = {"can_write": claim(args.state_root, args.incident_key, args.channel, repository)}
        elif args.command == "flush-github":
            result = flush_github(args.state_root, repository)
        elif args.command == "verify-github":
            result = verify_github(args.state_root, repository)
        elif args.command == "heartbeat-record":
            result = heartbeat(args.state_root)
        elif args.command == "heartbeat-check":
            if not 1 <= args.max_age_seconds <= 7 * 86400:
                raise ValueError("operations heartbeat interval is invalid")
            result = heartbeat(args.state_root, max_age_seconds=args.max_age_seconds)
        elif args.command == "recover":
            with _db(args.state_root) as connection:
                result = {"recovered": _recover(connection, args.code)}
        else:
            with _db(args.state_root) as connection:
                faults = ({args.code: args.count} if args.command == "fault" else
                          _event_faults(_read_input(args.input)) if args.command == "observe" else {})
                if _GITHUB_PROBE_CODE in faults:
                    raise ValueError("start the reserved GitHub probe with verify-github")
                for code, count in faults.items():
                    _record(connection, code, count)
                result = {"actions": _actions(connection, repository), "newly_observed_codes": sorted(faults)}
    except (ValueError, OSError, sqlite3.Error, TypeError, AttributeError) as exc:
        # No raw local path, command response, or user-supplied values on error.
        print(json.dumps({"ok": False, "error_type": type(exc).__name__}))
        return 2
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
