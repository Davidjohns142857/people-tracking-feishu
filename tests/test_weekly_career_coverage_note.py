from __future__ import annotations

import pytest

from people_tracking_feishu.digest_editor import apply_editorial_review
from people_tracking_feishu.tracking import deliver_digest
from test_reporting_v09 import runtime
from test_weekly_editor_and_recovery import decision, signal


_WEEKLY = {"output_kind": "weekly", "apply": True, "lark": None}
_DOC = "https://example.feishu.cn/docx/synthetic-weekly"


@pytest.mark.parametrize(
    ("coverage", "expected"),
    [
        (False, "公开职业检索覆盖尚未证实完整"),
        (True, "本期既定范围的公开职业检索已完成"),
        (None, None),
    ],
)
def test_paper_only_weekly_freezes_career_coverage_in_document_and_message(
    tmp_path, coverage, expected,
):
    state, paths, config = runtime(tmp_path)
    try:
        signal(state, 1, paper=True)
        first = deliver_digest(
            state, paths, config, **_WEEKLY, career_coverage_complete=coverage,
        )
        apply_editorial_review(state, decision(first["actions"][0]))
        state.update_delivery(first["delivery_key"], doc_url=_DOC, status="document_created")
        next_coverage = coverage is not True
        message = deliver_digest(
            state, paths, config, **_WEEKLY, career_coverage_complete=next_coverage,
        )
        assert message["report"] == first["report"]
        for medium in (message["report"], message["message_markdown"]):
            if expected is None:
                assert "**创业与任职**" not in medium
            else:
                assert expected in medium
        assert message["message_markdown"].endswith(f"[完整人员跟踪报告]({_DOC})")
        repeat = deliver_digest(
            state, paths, config, **_WEEKLY, career_coverage_complete=coverage,
        )
        assert repeat["actions"][0]["message_hash"] == message["actions"][0]["message_hash"]
    finally:
        state.close()


def test_approved_career_fact_does_not_get_zero_career_note(tmp_path):
    state, paths, config = runtime(tmp_path)
    try:
        signal(state, 1)
        first = deliver_digest(
            state, paths, config, **_WEEKLY, career_coverage_complete=False,
        )
        apply_editorial_review(state, decision(first["actions"][0]))
        state.update_delivery(first["delivery_key"], doc_url=_DOC, status="document_created")
        message = deliver_digest(
            state, paths, config, **_WEEKLY, career_coverage_complete=False,
        )
        for medium in (message["report"], message["message_markdown"]):
            assert "担任联合创始人" in medium
            assert "**创业与任职**" not in medium
    finally:
        state.close()


def test_coverage_caveat_does_not_trigger_empty_weekly_delivery(tmp_path):
    state, paths, config = runtime(tmp_path)
    try:
        result = deliver_digest(
            state, paths, config, **_WEEKLY, career_coverage_complete=False,
        )
        assert result["empty_public_report_suppressed"] is True
        assert result["actions"] == []
    finally:
        state.close()
