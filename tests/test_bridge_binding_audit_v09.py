from __future__ import annotations

from pathlib import Path

import pytest

from people_tracking_feishu.cli import (
    _authoritative_bridge_binding,
    _bridge_safe_master_records,
    _validated_master_bridge_contract,
)
from people_tracking_feishu import cli
from people_tracking_feishu.state import PortableState


def _config(url: str, **master_values: object) -> dict:
    return {
        "field_mapping": {"person_key": "Person Key", "name": "Name"},
        "master_database": {
            "mode": "existing_base",
            "url": url,
            "authoritative_roster": True,
            **master_values,
        },
    }


def _batch(**values: object) -> dict:
    return {
        "source_complete": True,
        "base_token": "bas_expected",
        "table_id": "tbl_expected",
        "schema_fields": ["Person Key", "Name"],
        **values,
    }


def test_direct_url_only_authoritative_bridge_is_bound_to_opaque_ids() -> None:
    config = _config(
        "https://synthetic.feishu.cn/base/bas_expected?table=tbl_expected&view=viw_1"
    )
    master = config["master_database"]
    assert _authoritative_bridge_binding(
        _batch(), master=master, config=config
    ) == ("bas_expected", "tbl_expected")

    with pytest.raises(ValueError, match="base_token.*configured URL"):
        _authoritative_bridge_binding(
            _batch(base_token="bas_wrong"), master=master, config=config
        )
    with pytest.raises(ValueError, match="table_id.*configured URL"):
        _authoritative_bridge_binding(
            _batch(table_id="tbl_wrong"), master=master, config=config
        )


def test_indirect_url_requires_resolver_and_selected_table_proof() -> None:
    url = "https://synthetic.feishu.cn/wiki/wikcn_expected"
    config = _config(url, people_table_name="People")
    master = config["master_database"]
    with pytest.raises(ValueError, match="locator_proof"):
        _authoritative_bridge_binding(_batch(), master=master, config=config)

    proof = {
        "requested_url": url,
        "object_type": "bitable",
        "base_token": "bas_expected",
        "selected_table": {"table_id": "tbl_expected", "name": "People"},
    }
    assert _authoritative_bridge_binding(
        _batch(locator_proof=proof), master=master, config=config
    ) == ("bas_expected", "tbl_expected")
    with pytest.raises(ValueError, match="locator_proof"):
        _authoritative_bridge_binding(
            _batch(locator_proof={**proof, "requested_url": url + "-wrong"}),
            master=master,
            config=config,
        )


def _visible_person() -> dict:
    return {
        "entity_key": "person_existing",
        "field_values": {
            "name": "Human Name",
            "person_key": "person_existing",
            "record_type": "人员",
            "sync_status": "正常",
        },
    }


def test_openclaw_master_bridge_reuses_live_stable_key_without_local_link(
    tmp_path: Path,
) -> None:
    state = PortableState(tmp_path / "state.sqlite3")
    try:
        safe = _bridge_safe_master_records(
            state,
            {"People": [_visible_person()], "Sources": []},
            authoritative_roster=False,
            base_token="bas_expected",
            people_table_id="tbl_expected",
            live_records={
                "People": [
                    {
                        "record_id": "rec_existing",
                        "fields": {
                            "Name": "Human Name",
                            "Person Key": "person_existing",
                            "Human Notes": "preserve me",
                        },
                    }
                ]
            },
            field_mapping={"People": {"name": "Name", "person_key": "Person Key"}},
        )
    finally:
        state.close()

    item = safe["People"][0]
    assert item["target_record_id"] == "rec_existing"
    assert item["write_contract"]["operation"] == "update"
    assert item["write_contract"]["expected_before_fields"]["fields"][
        "Human Notes"
    ] == "preserve me"
    assert "name" not in item["write_contract"]["machine_patch"]


def test_openclaw_master_bridge_rejects_duplicate_live_stable_keys(
    tmp_path: Path,
) -> None:
    state = PortableState(tmp_path / "duplicate.sqlite3")
    try:
        with pytest.raises(ValueError, match="duplicate stable key"):
            _bridge_safe_master_records(
                state,
                {"People": [_visible_person()], "Sources": []},
                authoritative_roster=False,
                base_token="bas_expected",
                people_table_id="tbl_expected",
                live_records={
                    "People": [
                        {
                            "record_id": "rec_one",
                            "fields": {"Person Key": "person_existing"},
                        },
                        {
                            "record_id": "rec_two",
                            "fields": {"Person Key": "person_existing"},
                        },
                    ]
                },
                field_mapping={"People": {"person_key": "Person Key"}},
            )
    finally:
        state.close()


def test_grokbot_authoritative_plan_preserves_existing_roster_at_production_scale(
    tmp_path: Path,
) -> None:
    roster = []
    projected = []
    state = PortableState(tmp_path / "state.sqlite3")
    try:
        for index in range(1993):
            key, record_id = f"internal-{index}", f"rec-{index}"
            fields = {
                "人员编号": f"original-{index}",
                "审核说明": [{"text": "人工审核记录"}] if index < 509 else "",
                "跟踪状态": {"name": "已暂停"} if index < 32 else "跟踪中",
                "维护者": "人工维护",
                "同步状态": "旧状态",
            }
            roster.append({"record_id": record_id, "fields": fields})
            state.set_feishu_record_link(
                entity_kind="person", entity_key=key, base_token="base",
                table_id="people", record_id=record_id,
            )
            projected.append({
                "entity_key": key,
                "field_values": {
                    "person_key": key, "review_detail": "系统建议",
                    "tracking_status": "跟踪中", "managed_by": "people-tracking-feishu",
                    "sync_status": "有效",
                },
            })
        projected.extend({"entity_key": f"unbound-{i}"} for i in range(3))
        records = {"People": projected, "Sources": []}
        with pytest.raises(ValueError, match="fresh complete live roster"):
            _bridge_safe_master_records(
                state, records, authoritative_roster=True,
                base_token="base", people_table_id="people", preserve_roster=True,
            )
        safe = _bridge_safe_master_records(
            state, records, authoritative_roster=True, base_token="base",
            people_table_id="people", live_records={"People": roster},
            field_mapping={"People": {"managed_by": "维护者"}}, preserve_roster=True,
        )
    finally:
        state.close()

    assert len(safe["People"]) == 1993
    for index, (item, before) in enumerate(zip(safe["People"], roster, strict=True)):
        contract = item["write_contract"]
        assert contract["expected_before_fields"]["fields"] == before["fields"]
        assert contract["operation"] == "update"
        assert contract["target_record_id"] == before["record_id"]
        assert contract["machine_patch"] == (
            {"sync_status": "有效"} if index < 509
            else {"sync_status": "有效", "review_detail": "系统建议"}
        )
        assert all(
            "维护者" not in candidates
            for candidates in contract["machine_field_candidates"].values()
        )


def test_grokbot_authoritative_bridge_requires_a_regenerated_plan(monkeypatch) -> None:
    monkeypatch.setattr(cli, "_validate_bridge_result", lambda *args, **kwargs: {})
    config = {
        **_config("https://synthetic.feishu.cn/base/bas_expected?table=tbl_expected"),
        "runtime": {"mode": "grokbot"},
    }
    with pytest.raises(ValueError, match="obsolete People write plan"):
        _validated_master_bridge_contract(
            None, {"completed_refs": []}, config=config, state=None,
        )
