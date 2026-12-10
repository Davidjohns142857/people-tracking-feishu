"""Production scan receipts for explicitly marked control profiles."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from tempfile import NamedTemporaryFile
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import __version__

PREFIX = "[TEST] "
SETTINGS = "control_debug_settings"
FIRST = "control-debug:first"
VERSION = rb"CTRL-[a-f0-9]{8}-[0-9]{5,}"
MARKER = re.compile(rb'\bdata-people-tracking-debug-version=["\'](' + VERSION + rb')["\']')
COMPARISON_DECISIONS = {"unchanged", "noise", "candidate", "changed"}


def is_debug_name(name: str) -> bool:
    return name.upper().startswith(PREFIX)


def _has_transport_table(db) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='control_fetch_receipts'").fetchone() is not None


def _ensure_transport_table(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS control_fetch_receipts (
        receipt_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, run_id TEXT,
        observation_id TEXT, attempted_at TEXT NOT NULL, response_at TEXT,
        http_status INTEGER, received_version TEXT, body_sha256 TEXT
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS control_fetch_source_time ON control_fetch_receipts(source_id,attempted_at)")


def control_binding(state, config: dict, source_id: str) -> dict:
    """Resolve exactly one enabled test homepage in the configured authority.

    A locally added [TEST] person or a row from a different roster is insufficient.
    This reads existing trusted sync state; it does not create enrollment evidence.
    """
    ref = (config.get("master_database") or {}).get("authoritative_source_ref")
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("control scan requires the configured authoritative_source_ref")
    row = state.db.execute(
        """SELECT s.*,p.canonical_name FROM sources s JOIN people p USING(person_key)
           WHERE s.source_id=? AND s.kind='homepage' AND s.tracking_enabled=1""", (source_id,)
    ).fetchone()
    if not row or not is_debug_name(row["canonical_name"]):
        raise ValueError("control scan requires an enabled [TEST] homepage source")
    records = state.db.execute(
        """SELECT source_record_id,last_seen_at FROM source_roster_records rr
           WHERE source_ref=? AND person_key=? AND status='active'
           AND EXISTS(SELECT 1 FROM json_each(rr.source_ids_json) WHERE value=?)""",
        (ref, row["person_key"], source_id),
    ).fetchall()
    if len(records) != 1:
        raise ValueError("control source must have exactly one active authoritative roster binding")
    return {**dict(row), "record_id": records[0]["source_record_id"], "source_ref": ref,
            "readback_at": records[0]["last_seen_at"]}


def record_fetch(state, source: dict, started: str, observation, *, run_id: str | None = None) -> str:
    """Save the transport result, even if parsing later rejects the page."""
    key = "control_debug_fetch:" + source["source_id"]
    previous = state.get_meta(key, {})
    result = {
        "due_at": source.get("next_check_at"),
        "attempted_at": started,
        "response_at": observation.observed_at if observation else None,
        "http_status": observation.status_code if observation else None,
        "received_version": None,
        "body_sha256": None,
        "last_version_receipt": previous.get("last_version_receipt"),
    }
    if observation and observation.status_code == 200:
        body = observation.body
        if isinstance(body, str):
            body = body.encode()
        if isinstance(body, bytes):
            result["body_sha256"] = hashlib.sha256(body).hexdigest()
        match = MARKER.search(body) if isinstance(body, bytes) else None
        if match:
            version = match[1].decode()
            result["received_version"] = version
            result["last_version_receipt"] = {
                "version": version, "received_at": observation.observed_at,
                "body_sha256": result["body_sha256"],
            }
    receipt_id = "control_fetch_" + uuid.uuid4().hex
    _ensure_transport_table(state.db)
    state.db.execute(
        """INSERT INTO control_fetch_receipts(receipt_id,source_id,run_id,attempted_at,
           response_at,http_status,received_version,body_sha256) VALUES(?,?,?,?,?,?,?,?)""",
        (receipt_id, source["source_id"], run_id, started, result["response_at"],
         result["http_status"], result["received_version"], result["body_sha256"]),
    )
    result["receipt_id"] = receipt_id
    state.set_meta(key, result)
    return receipt_id


def link_fetch_observation(state, receipt_id: str, *, run_id: str, source_id: str, observed_at: str) -> None:
    row = state.db.execute(
        "SELECT observation_id FROM observations WHERE run_id=? AND source_id=? AND observed_at=?",
        (run_id, source_id, observed_at),
    ).fetchone()
    if row:
        state.db.execute(
            "UPDATE control_fetch_receipts SET observation_id=? WHERE receipt_id=? AND run_id=? AND source_id=?",
            (row[0], receipt_id, run_id, source_id),
        )


def _version_progress(db, source_id: str, receipt: dict | None, *, until: str | None = None) -> dict:
    progress = {
        "first_detected_at": None, "first_detection_observation_id": None,
        "confirmed_at": None, "confirmation_observation_id": None, "fact_review": None,
    }
    if not receipt:
        return progress
    version = receipt["version"]
    # The full-body receipt is post-transport. A delta must contain the matching
    # token in the actual changed item, and not merely in a report summary.
    for row in db.execute(
        """SELECT o.observation_id,o.observed_at,o.decision_status,o.delta_json
           FROM observations o JOIN runs r USING(run_id)
           WHERE o.source_id=? AND o.health_status='healthy' AND r.purpose='production'
           AND o.decision_status IN ('candidate','changed') AND instr(o.delta_json,?)>0
           AND (? IS NULL OR julianday(o.observed_at)<=julianday(?))
           ORDER BY julianday(o.observed_at),o.observation_id""",
        (source_id, version, until, until),
    ):
        delta = json.loads(row["delta_json"])
        items = [
            (item, field)
            for group, field in (("additions", "text"), ("modifications", "after"))
            for item in delta.get(group, [])
            if isinstance(item, dict)
        ]
        if not any(re.search(r"\b" + re.escape(version) + r"\b", str(item.get(field, "")))
                   for item, field in items):
            continue
        if not progress["first_detected_at"]:
            progress["first_detected_at"] = row["observed_at"]
            progress["first_detection_observation_id"] = row["observation_id"]
        if row["decision_status"] == "changed" and not progress["confirmed_at"]:
            progress["confirmed_at"] = row["observed_at"]
            progress["confirmation_observation_id"] = row["observation_id"]
    review = db.execute(
        """SELECT e.disposition,e.updated_at
           FROM event_ledger e WHERE e.source_id=? AND e.event_type='person_signal'
           AND json_extract(e.payload_json,'$.debug_only')=1
           AND instr(COALESCE(json_extract(e.payload_json,'$.raw_item.after'),
                              json_extract(e.payload_json,'$.raw_item.text'),''),?)>0
           ORDER BY julianday(e.updated_at) DESC LIMIT 1""",
        (source_id, version),
    ).fetchone()
    if review:
        progress["fact_review"] = dict(review)
    return progress


def transport_history(state, source_id: str, *, limit: int | None = None) -> list[dict]:
    """Durable transport attempts, including 304/errors; never reconstruct old hashes."""
    if not _has_transport_table(state.db):
        return []
    if limit is not None and (type(limit) is not int or not 1 <= limit <= 10000):
        raise ValueError("history limit must be between 1 and 10000")
    sql = """SELECT f.* FROM control_fetch_receipts f JOIN runs r USING(run_id)
             WHERE f.source_id=? AND r.purpose='production'
             ORDER BY julianday(attempted_at),receipt_id"""
    rows = [dict(row) for row in state.db.execute(sql, (source_id,))]
    return rows[-limit:] if limit else rows


def coverage_by_kind(state, *, since: str, until: str) -> dict:
    """Developer funnel: current enrollment is distinct from historical observations."""
    kinds = ("homepage", "scholar", "github", "linkedin")
    result = {kind: {
        "registered_people": 0, "registered_sources": 0, "enabled_people": 0,
        "enabled_sources": 0, "observed_people": 0, "observed_sources": 0,
        "healthy_comparable_people": 0, "healthy_comparable_sources": 0,
        "healthy_baseline_sources": 0,
        "not_observed_in_window_sources": 0, "never_observed_as_of_sources": 0,
        "overdue_current_schedule_sources": 0, "latest_status_counts_as_of": {},
        "observation_status_counts": {}, "review_disposition_counts_current": {},
    } for kind in kinds}
    rows = state.db.execute(
        """SELECT s.source_id,s.person_key,s.kind,s.tracking_enabled,s.next_check_at,
            (SELECT o.decision_status FROM observations o JOIN runs r USING(run_id)
             WHERE o.source_id=s.source_id AND r.purpose='production'
             AND julianday(o.observed_at)<=julianday(?)
             ORDER BY julianday(o.observed_at) DESC,o.observation_id DESC LIMIT 1) AS latest
           FROM sources s JOIN people p USING(person_key) WHERE p.canonical_name NOT LIKE '[TEST] %'""",
        (until,),
    ).fetchall()
    observations = state.db.execute(
        """SELECT o.source_id,o.decision_status,o.health_status,
                  CASE WHEN json_valid(o.quality_json)
                  THEN json_extract(o.quality_json,'$.usable') END AS quality_usable
           FROM observations o JOIN runs r USING(run_id)
           WHERE r.purpose='production' AND julianday(o.observed_at)>julianday(?)
           AND julianday(o.observed_at)<=julianday(?)""", (since, until)
    ).fetchall()
    by_source: dict[str, list] = {}
    for obs in observations:
        by_source.setdefault(obs["source_id"], []).append(obs)
    sets = {kind: {key: set() for key in ("registered_people", "enabled_people", "observed_people", "healthy_comparable_people")} for kind in kinds}
    for source in rows:
        kind = source["kind"]
        if kind not in result:
            continue
        item = result[kind]
        sets[kind]["registered_people"].add(source["person_key"])
        item["registered_sources"] += 1
        if source["tracking_enabled"]:
            item["enabled_sources"] += 1
            sets[kind]["enabled_people"].add(source["person_key"])
            # SQLite's timezone-aware comparison also tolerates legacy malformed
            # schedule values without breaking the whole developer report.
            if source["next_check_at"] and state.db.execute("SELECT julianday(?)<=julianday(?)", (source["next_check_at"], until)).fetchone()[0]:
                item["overdue_current_schedule_sources"] += 1
        latest = source["latest"] or "never_observed"
        item["latest_status_counts_as_of"][latest] = item["latest_status_counts_as_of"].get(latest, 0) + 1
        item["never_observed_as_of_sources"] += source["latest"] is None
        source_obs = by_source.get(source["source_id"], [])
        if source_obs:
            item["observed_sources"] += 1
            sets[kind]["observed_people"].add(source["person_key"])
        else:
            item["not_observed_in_window_sources"] += 1
        if any(o["health_status"] == "healthy" and o["decision_status"] == "baseline"
               and o["quality_usable"] != 0 for o in source_obs):
            item["healthy_baseline_sources"] += 1
        if any(o["health_status"] == "healthy" and o["decision_status"] in COMPARISON_DECISIONS
               and o["quality_usable"] != 0 for o in source_obs):
            item["healthy_comparable_sources"] += 1
            sets[kind]["healthy_comparable_people"].add(source["person_key"])
        for obs in source_obs:
            key = obs["decision_status"]
            item["observation_status_counts"][key] = item["observation_status_counts"].get(key, 0) + 1
    for kind in kinds:
        result[kind].update({key: len(value) for key, value in sets[kind].items()})
    for row in state.db.execute(
        """SELECT s.kind,e.disposition,COUNT(*) AS n FROM event_ledger e JOIN sources s USING(source_id)
           JOIN people p ON p.person_key=e.person_key
           WHERE e.event_type='person_signal' AND p.canonical_name NOT LIKE '[TEST] %'
           AND julianday(e.created_at)<=julianday(?) GROUP BY s.kind,e.disposition""", (until,)
    ):
        if row["kind"] in result:
            result[row["kind"]]["review_disposition_counts_current"][row["disposition"]] = row["n"]
    return {"since": since, "until": until, "kinds": result,
            "registration_scope": "current retained local sources/enabled state; historical enrollment unavailable; not independent remote list verification",
            "overdue_scope": "current next_check_at only; historical due state unavailable",
            "review_scope": "current disposition for events created by cutoff; not reconstructed historical disposition"}


def status(state, *, now: datetime, timezone_name: str, tick: dict | None = None) -> dict:
    db = state.db
    cutoff = (now - timedelta(hours=84)).isoformat()
    active = db.execute(
        """SELECT COUNT(DISTINCT s.person_key), COUNT(*) FROM sources s
           JOIN people p USING(person_key)
           WHERE s.tracking_enabled=1 AND p.canonical_name NOT LIKE '[TEST] %'"""
    ).fetchone()
    seen = db.execute(
        """SELECT COUNT(DISTINCT s.person_key),COUNT(DISTINCT o.source_id),
                  COUNT(DISTINCT CASE WHEN o.health_status='healthy' AND
                      o.decision_status IN ('unchanged','noise','candidate','changed') AND
                      COALESCE(CASE WHEN json_valid(o.quality_json)
                      THEN json_extract(o.quality_json,'$.usable') END, 1) != 0
                      THEN o.source_id END),
                  COUNT(DISTINCT CASE WHEN o.health_status='healthy' AND o.decision_status='baseline' AND
                      COALESCE(CASE WHEN json_valid(o.quality_json)
                      THEN json_extract(o.quality_json,'$.usable') END, 1) != 0
                      THEN o.source_id END)
           FROM observations o JOIN sources s USING(source_id)
           JOIN people p USING(person_key) JOIN runs r USING(run_id)
           WHERE r.purpose='production' AND p.canonical_name NOT LIKE '[TEST] %'
           AND julianday(o.observed_at)>julianday(?)
           AND julianday(o.observed_at)<=julianday(?)""",
        (cutoff, now.isoformat()),
    ).fetchone()
    last = db.execute(
        """SELECT status,started_at,completed_at FROM runs WHERE purpose='production'
           AND julianday(started_at)<=julianday(?) ORDER BY julianday(started_at) DESC LIMIT 1""",
        (now.isoformat(),),
    ).fetchone()
    scan = db.execute(
        """SELECT completed_at,
                  json_extract(metrics_json,'$.validation.coverage_by_kind') AS coverage
           FROM runtime_runs
           WHERE action='scan' AND julianday(completed_at)<=julianday(?)
             AND json_valid(metrics_json)
             AND COALESCE(json_extract(metrics_json,'$.strict_source_ids'),0)=0
           ORDER BY julianday(completed_at) DESC, run_id DESC LIMIT 1""",
        (now.isoformat(),),
    ).fetchone()
    career_progress = state.get_meta("last_career_search_progress", {})
    sources = []
    for row in db.execute(
        """SELECT s.source_id,s.kind,s.tracking_enabled,s.next_check_at,s.health_status,
                  s.last_checked_at,s.last_success_at,s.candidate_count,
                  s.candidate_first_seen_at,s.last_changed_at,
                  (SELECT decision_status FROM observations o WHERE o.source_id=s.source_id
                   ORDER BY julianday(observed_at) DESC,observation_id DESC LIMIT 1) AS latest_decision,
                  EXISTS(SELECT 1 FROM source_roster_records rr
                         WHERE rr.person_key=s.person_key AND rr.status='active') AS roster_active
           FROM sources s JOIN people p USING(person_key)
           WHERE p.canonical_name LIKE '[TEST] %' AND s.kind='homepage'
           ORDER BY s.source_id LIMIT 8"""
    ):
        source = dict(row)
        fetch = state.get_meta("control_debug_fetch:" + source["source_id"], {})
        source["fetch"] = fetch
        source.update(_version_progress(db, source["source_id"], fetch.get("last_version_receipt"), until=now.isoformat()))
        history = [r for r in transport_history(state, source["source_id"]) if datetime.fromisoformat((r["response_at"] or r["attempted_at"]).replace("Z", "+00:00")) <= now]
        versions = {}
        for receipt in history:
            if receipt["received_version"]:
                version = receipt["received_version"]
                versions.setdefault(version, {"version": version, "first_received_at": receipt["response_at"],
                                              "body_sha256_values": [], "fetch_count": 0})
                entry = versions[version]
                entry["fetch_count"] += 1
                entry["last_received_at"] = receipt["response_at"]
                if receipt["body_sha256"] not in entry["body_sha256_values"]:
                    entry["body_sha256_values"].append(receipt["body_sha256"])
        source["version_history"] = [{**value, **_version_progress(db, source["source_id"], value, until=now.isoformat())} for value in versions.values()]
        source["transport_receipt_count"] = len(history)
        sources.append(source)
    flags = ("roster_sync_failed", "roster_bridge_waiting", "master_bridge_waiting",
             "validation_failed", "reviews_waiting", "weekly_waiting_for_career_search")
    return {
        "version": __version__, "timezone": timezone_name,
        "generated_at": now.isoformat(), "coverage_since": cutoff,
        "coverage": dict(zip(
            ("enabled_people", "enabled_sources", "observed_people",
             "observed_sources", "healthy_comparable_sources", "healthy_baseline_sources"), (*active, *seen)
        )),
        "last_run": dict(last) if last else None,
        "last_scan_coverage": (
            {"completed_at": scan["completed_at"], "by_source_kind": json.loads(scan["coverage"])}
            if scan and scan["coverage"] else None
        ),
        "career_search_coverage": {
            field: career_progress.get(field)
            for field in ("window_key", "coverage_through", "search_target_until",
                          "final_cutoff_at", "pending_count", "eligible_count")
        } if isinstance(career_progress, dict) and career_progress else None,
        "coverage_by_kind": coverage_by_kind(state, since=cutoff, until=now.isoformat()),
        "control_sources": sources,
        "tick_blockers": [flag for flag in flags if tick and tick.get(flag)],
        "scope": "production observation window excludes test profiles; recent scan counts use the recorded run scope",
    }


def markdown(report: dict) -> str:
    zone = ZoneInfo(report["timezone"])

    def when(value):
        return (datetime.fromisoformat(value).astimezone(zone).strftime("%m-%d %H:%M")
                if value else "无记录")

    c = report["coverage"]
    last = report["last_run"] or {}
    lines = [
        "**人员跟踪 Debug 回执**",
        f"{when(report['generated_at'])}（{zone.key}） · {report['version']}",
        f"过去 84 小时：观察 {c['observed_people']} 人、{c['observed_sources']} 个来源，"
        f"可健康比较 {c['healthy_comparable_sources']} 个，健康建立基线 {c.get('healthy_baseline_sources', 0)} 个。"
        f"当前启用 {c['enabled_people']} 人。",
        f"最近扫描：{when(last.get('started_at'))}（{last.get('status', '无记录')}）。",
    ]
    if report["tick_blockers"]:
        lines.append("本轮待处理：" + "、".join(report["tick_blockers"]))
    funnel = report.get("coverage_by_kind", {})
    for kind, row in funnel.get("kinds", {}).items():
        statuses = row["observation_status_counts"]
        issues = sum(statuses.get(key, 0) for key in ("source_issue", "source_issue_pending", "parser_anomaly", "binding_review", "binding_conflict"))
        lines.append(f"- {kind}：当前启用 {row['enabled_people']} 人/{row['enabled_sources']} 源；"
                     f"窗口观察 {row['observed_sources']} 源，可比较 {row['healthy_comparable_sources']} 源；"
                     f"健康建立基线 {row.get('healthy_baseline_sources', 0)} 源；"
                     f"未观察 {row['not_observed_in_window_sources']} 源，异常观察 {issues} 次；"
                     f"候选 {statuses.get('candidate', 0)} 次、确认变化 {statuses.get('changed', 0)} 次。")
    if funnel:
        lines.append("登记/启用与到期数取当前状态；窗口覆盖取实际生产观察，不据此反推历史登记或到期。")
    if scan := report.get("last_scan_coverage"):
        lines.append(f"{when(scan['completed_at'])} 完成的扫描分渠道统计，采用该轮实际范围。")
        labels = {
            "not_selected": "本轮未选中",
            "not_due_or_requested": "本轮无到期或指定来源",
            "not_attempted": "本轮未尝试",
            "failed": "尝试均失败",
            "partial": "部分完成",
            "checked": "已检查",
        }
        for kind, row in scan["by_source_kind"].items():
            if row["enabled"]:
                limit_note = "，失败率超阈值" if row["exceeds_error_limit"] else ""
                lines.append(
                    f"- {kind} {labels.get(row['status'], '状态未知')}。启用 {row['enabled']}，"
                    f"进入计划 {row['planned']}，已尝试 {row['attempted']}，失败 {row['failed']}，"
                    f"健康建立基线 {row['healthy_baselines']}，可比较 {row['healthy_comparable']}，"
                    f"健康但未完成比较 {row['healthy_without_comparison']}，"
                    f"未进入计划 {row['not_planned']}，计划内未尝试 {row['planned_not_attempted']}"
                    f"{limit_note}。"
                )
    if career := report.get("career_search_coverage"):
        lines.append(
            f"职业周搜目标截止 {when(career['search_target_until'])}（{career.get('window_key') or '当前轮次'}），"
            f"完整覆盖至 {when(career['coverage_through'])}，最终截止 {when(career['final_cutoff_at'])}。"
            f"待处理 {career['pending_count']} 项，纳入 {career['eligible_count']} 人。"
        )
    if not report["control_sources"]:
        lines.append("控制主页待接入，尚无线上测试回执。")
    for source in report["control_sources"]:
        fetch = source["fetch"]
        receipt = fetch.get("last_version_receipt") or {}
        review = source["fact_review"] or {}
        lines.append(
            f"- {source['source_id']} · {'已启用' if source['tracking_enabled'] else '停用'}；"
            f"上次到期 {when(fetch.get('due_at'))}，下次 {when(source['next_check_at'])}；"
            f"最近请求 {when(fetch.get('attempted_at'))} "
            f"HTTP {fetch.get('http_status') or '—'}；最近读取版本 {receipt.get('version', '—')} "
            f"({when(receipt.get('received_at'))})；首次发现 {when(source['first_detected_at'])}；"
            f"确认 {when(source['confirmed_at'])}；事实审核 {review.get('disposition', '无记录')}；"
            f"最近观察 {source['latest_decision'] or '无记录'}。"
        )
    return "\n".join(lines)


def export_control_observations(state, config: dict, source_id: str, *, limit: int | None = None) -> dict:
    """Return only the ledger and list readback for one controlled homepage."""
    db = state.db
    if limit is not None and (type(limit) is not int or not 1 <= limit <= 10000):
        raise ValueError("history limit must be between 1 and 10000")
    source = db.execute(
        """SELECT s.url,s.person_key FROM sources s JOIN people p USING(person_key)
           WHERE s.source_id=? AND s.kind='homepage' AND p.canonical_name LIKE '[TEST] %'""",
        (source_id,),
    ).fetchone()
    if not source:
        raise ValueError("source_id must identify a tracked [TEST] homepage")
    ref = (config.get("master_database") or {}).get("authoritative_source_ref")
    records = db.execute(
        """SELECT source_record_id,last_seen_at FROM source_roster_records rr
           WHERE rr.person_key=? AND rr.status='active' AND (? IS NULL OR rr.source_ref=?)
           AND EXISTS(SELECT 1 FROM json_each(rr.source_ids_json) WHERE value=?)
           LIMIT 2""",
        (source["person_key"], ref, ref, source_id),
    ).fetchall()
    if len(records) != 1:
        return {"status": "missing_or_ambiguous_list_readback", "observations": []}
    record = records[0]
    common = {
        "source_id": source_id, "source_url": source["url"],
        "record_id": record["source_record_id"],
    }
    observations = []
    query = """SELECT o.observation_id,o.run_id,o.observed_at,o.health_status,
                  o.decision_status,o.delta_json FROM observations o JOIN runs r USING(run_id)
           WHERE o.source_id=? AND r.purpose='production' AND r.status IN ('completed','partial')
           ORDER BY julianday(o.observed_at) DESC,o.observation_id DESC"""
    parameters = [source_id]
    if limit is not None:
        query += " LIMIT ?"
        parameters.append(limit)
    for row in db.execute(query, parameters):
        delta = json.loads(row["delta_json"])
        decision = {"status": row["decision_status"], "health_status": row["health_status"]}
        for group in ("additions", "modifications", "removals"):
            decision[group] = [
                {k: item[k][:700] for k in ("category", "text", "before", "after",
                                           "stable_id", "after_stable_id")
                 if isinstance(item.get(k), str)}
                for item in delta.get(group, [])
                if isinstance(item, dict) and re.search(VERSION, json.dumps(item).encode())
            ][:12]
        observations.append({
            **common, "observation_id": row["observation_id"], "run_id": row["run_id"],
            "observed_at": row["observed_at"], "decision": decision,
            "evidence_ref": "production-observation:" + row["observation_id"],
        })
    return {
        "status": "ready",
        "registration": {**common, "readback_at": record["last_seen_at"],
                         "evidence_ref": "production-roster:" + record["source_record_id"]},
        "observations": list(reversed(observations)),
        "transport_receipts": [{**common, **receipt,
                                "evidence_ref": "production-control-fetch:" + receipt["receipt_id"]}
                               for receipt in transport_history(state, source_id, limit=limit)],
        "history_complete": limit is None,
        "transport_history_scope": "durable attempts recorded by this version; older transport bytes cannot be reconstructed",
    }


def recipient(config: dict, settings: dict) -> dict | None:
    message = settings.get("target") or (config.get("outputs", {}).get("developer", {}).get("message") or {})
    if not message.get("enabled") or message.get("target_kind") not in {"chat", "user"} or not message.get("target_id"):
        return None
    public = config.get("outputs", {}).get("public", {}).get("message") or {}
    target = {key: message[key] for key in ("enabled", "target_kind", "target_id")}
    if public.get("enabled") and all(public.get(key) == target[key] for key in ("target_kind", "target_id")):
        raise ValueError("debug delivery requires a separate private developer destination")
    return target


def _current_slot(now: datetime, zone: ZoneInfo) -> datetime:
    local = now.astimezone(zone)
    monday = local.date() - timedelta(days=local.weekday())
    at = datetime.combine(monday, time(8), zone)
    return max(slot for slot in (at - timedelta(hours=84), at, at + timedelta(hours=84)) if slot <= local)


def prepare(state, config: dict, *, now: datetime, tick: dict | None = None) -> dict | None:
    settings = state.get_meta(SETTINGS, {})
    if not settings.get("enabled"):
        return None
    target = recipient(config, settings)
    if not target:
        if not settings.get("use_existing_outputs"):
            return {"status": "developer_target_missing", "actions": []}
        document = config.get("outputs", {}).get("developer", {}).get("document") or {}
        target = {"control_destination": "document", "document": document} if document.get("enabled") else {
            "control_destination": "local"
        }
    timezone_name = config["schedule"]["timezone"]
    first = state.delivery(FIRST)
    pending = state.db.execute(
        """SELECT delivery_key FROM delivery_outbox WHERE audience='developer'
           AND output_kind='control_debug' AND status!='completed'
           ORDER BY created_at LIMIT 1"""
    ).fetchone()
    if pending:
        key = pending["delivery_key"]
    elif not first:
        key = FIRST
    else:
        first_report = state.get_meta(FIRST) or {}
        slot = _current_slot(now, ZoneInfo(timezone_name))
        if slot <= datetime.fromisoformat(first_report["generated_at"]):
            return None
        key = "control-debug:" + slot.astimezone(timezone.utc).strftime("%Y%m%dT%H%MZ")
        if state.delivery(key):
            return None
    saved = state.get_meta(key)
    if not saved:
        report = status(state, now=now, timezone_name=timezone_name, tick=tick)
        body = markdown(report)
        saved = {
            "generated_at": report["generated_at"], "markdown": body,
            "message_hash": hashlib.sha256(body.encode()).hexdigest(),
            "target": target,
        }
        # Freeze the first prepared body across retries of the same window.
        state.db.execute(
            "INSERT OR IGNORE INTO portable_meta(key,value_json,updated_at) VALUES(?,?,?)",
            (key, json.dumps(saved, ensure_ascii=False), now.isoformat()),
        )
        state.db.commit()
        saved = state.get_meta(key)
    if saved["target"] != target:
        return {"status": "pending_target_changed", "actions": []}
    destination = target.get("control_destination", "message")
    report_path = ""
    if destination in {"local", "document"}:
        directory = state.path.parent / "reports" / "control-debug"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / (key.removeprefix("control-debug:") + ".md")
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as stream:
            stream.write(saved["markdown"] + "\n")
        Path(stream.name).replace(path)
        report_path = str(path)
    delivery = state.prepare_delivery(
        key=key, output_kind="control_debug", period=key.removeprefix("control-debug:"),
        title="人员跟踪 Debug 回执", report_path=report_path, audience="developer",
    )
    if delivery["status"] == "completed":
        return None
    if destination == "local":
        state.update_delivery(key, status="completed")
        return {"status": "saved_to_existing_developer_reports", "delivery_key": key,
                "report_path": report_path, "actions": []}
    if destination == "document":
        return {"status": "waiting_for_receipt", "delivery_key": key, "actions": [{
            "adapter": "agent_tool_bridge", "operation": "create_document",
            "audience": "developer", "target": target["document"], "identity": "bot",
            "idempotency_key": key + ":doc", "delivery_key": key,
            "message_hash": saved["message_hash"], "title": delivery["title"],
            "markdown_file": report_path,
        }]}
    return {"status": "waiting_for_receipt", "delivery_key": key, "actions": [{
        "adapter": "agent_tool_bridge", "operation": "send_current_or_configured_message",
        "audience": "developer", "target": target, "identity": "bot",
        "idempotency_key": key + ":message", "delivery_key": key,
        "message_hash": saved["message_hash"], "markdown": saved["markdown"],
    }]}


def apply_receipt(state, payload: dict) -> dict:
    key = payload.get("delivery_key")
    delivery = state.delivery(key) if isinstance(key, str) else None
    report = state.get_meta(key) if delivery and delivery["output_kind"] == "control_debug" else None
    if not report or report["message_hash"] != payload.get("message_hash"):
        raise ValueError("debug receipt does not match a frozen delivery")
    if report["target"].get("control_destination") == "document":
        if set(payload) != {"delivery_key", "doc_url", "message_hash"}:
            raise ValueError("debug document receipt requires delivery_key, doc_url and message_hash")
        doc_url = payload["doc_url"]
        if delivery["doc_url"] and delivery["doc_url"] != doc_url:
            raise ValueError("debug receipt cannot replace a previous document")
        return delivery if delivery["status"] == "completed" else state.update_delivery(
            key, doc_url=doc_url, status="completed"
        )
    if set(payload) != {"delivery_key", "message_id", "message_hash"}:
        raise ValueError("debug receipt requires delivery_key, message_id and message_hash")
    message_id = payload["message_id"]
    if not isinstance(message_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", message_id):
        raise ValueError("debug receipt requires a valid message ID")
    if delivery["message_id"] and delivery["message_id"] != message_id:
        raise ValueError("debug receipt cannot replace a previous message")
    if delivery["status"] == "completed":
        return delivery
    return state.update_delivery(key, message_id=message_id, status="completed")
