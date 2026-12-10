from __future__ import annotations

from contextlib import closing
import sqlite3

import pytest

from people_intel.light_tracker import FetchObservation
from people_tracking_feishu.digest_editor import is_publication
from people_tracking_feishu.reporting import materialize_window_events
from people_tracking_feishu.state import PortableState


SITE = "https://example.org/alice/"
PROJECT_URL = "https://example.org/lumen"
PROJECT_DRAFT = "Project Lumen (Private beta)"
PROJECT_LAUNCH = "Project Lumen (Public release at CVPR 2027)"


def homepage(section, item, *, name="Alice Zhang", more=""):
    return f"""<html><head><title>{name}</title></head><body><main><h1>{name}</h1>
    <h2>Research</h2>
    <p>I am a research scientist at Example University. I study distributed
    testing tools and data infrastructure for visual computing.</p>
    <p>My current focus includes efficient parallel programs and repeatable
    experimental methods across multiple computing environments.</p>
    <h2>{section}</h2>{item}{more}</main></body></html>"""


def project_page(text, **kwargs):
    return homepage("Projects", f'<p><a href="{PROJECT_URL}">{text}</a></p>', **kwargs)


def add_source(state):
    return state.tracker.add_person("Alice Zhang", urls=[SITE])["sources"][0]["source_id"]


def observe(state, source_id, body, day, *, status_code=200, purpose="production"):
    run_id = state.tracker.start_run("material test", purpose=purpose)
    decision = state.tracker.observe(
        run_id,
        source_id,
        FetchObservation(
            body=body, status_code=status_code, final_url=SITE,
            observed_at=f"2026-11-{day:02d}T08:00:00Z",
        ),
    )
    state.tracker.complete_run(run_id)
    return decision


def materialize(state, **kwargs):
    return materialize_window_events(
        state,
        window_start="2026-11-01T00:00:00Z",
        window_end="2026-12-01T00:00:00Z",
        **kwargs,
    )


def project_records(records):
    return [
        entry for entry in records
        if (entry["item"].get("after_stable_id") or entry["item"].get("stable_id")) == PROJECT_URL
    ]


def test_launch_routes_once_per_fact_despite_unrelated_edits_and_conditional_fetch(tmp_path):
    with closing(PortableState(tmp_path / "launch.sqlite3")) as state:
        source_id = add_source(state)
        assert observe(state, source_id, project_page(PROJECT_DRAFT), 1).status == "baseline"
        unchanged = observe(state, source_id, None, 2, status_code=304)
        assert not unchanged.material_signals
        assert not unchanged.routed_material_items

        first = observe(state, source_id, project_page(PROJECT_LAUNCH), 8)
        assert first.status == "candidate"
        assert len(first.material_signals) == 1
        assert not first.academic_signals
        signal = first.material_signals[0]
        assert signal["fact"]["family"] == "release"
        assert signal["fact"]["status"] == "released"
        assert signal["first_observed_at"] == "2026-11-08T08:00:00Z"

        unrelated = (
            '<p><a href="https://example.org/forge">Project Forge, a diagnostic program</a></p>',
            '<p><a href="https://example.org/atlas">Project Atlas, an imaging prototype</a></p>',
        )
        first_reread = project_page(PROJECT_LAUNCH, more=unrelated[0])
        last_page = project_page(
            "Project Lumen (Public release at CVPR 2027; runtime uses portable components)",
            more="".join(unrelated),
        )
        for day, body in ((15, first_reread), (22, last_page)):
            repeated = observe(state, source_id, body, day)
            assert not project_records(repeated.material_signals)
            assert not repeated.academic_signals
            assert [row["signal_id"] for row in project_records(repeated.routed_material_items)] == [
                signal["signal_id"]
            ]

        confirmed_304 = observe(state, source_id, None, 23, status_code=304)
        assert not project_records(confirmed_304.material_signals)
        assert not confirmed_304.academic_signals
        assert [row["signal_id"] for row in project_records(confirmed_304.routed_material_items)] == [
            signal["signal_id"]
        ]
        observe(state, source_id, last_page, 24)

        materialize(state, expedited_only=True)
        materialize(state)
        signals = state.db.execute(
            """SELECT event_id, disposition FROM event_ledger
               WHERE event_type='person_signal'
                 AND json_extract(payload_json,'$.action') != 'removal'
                 AND COALESCE(json_extract(payload_json,'$.raw_item.after_stable_id'),
                              json_extract(payload_json,'$.raw_item.stable_id'))=?""",
            (PROJECT_URL,),
        ).fetchall()
        assert len(signals) == 1
        assert signals[0]["event_id"].startswith("evt_material_")
        assert signals[0]["disposition"] == "pending_review"
        assert not is_publication(state.event(signals[0]["event_id"]))
        pending = [row for row in state.pending_agent_reviews() if row["event_id"] == signals[0]["event_id"]]
        assert len(pending) == 1


def test_unclear_item_waits_for_its_own_second_observation(tmp_path):
    with closing(PortableState(tmp_path / "unclear.sqlite3")) as state:
        source_id = add_source(state)
        draft = "Project Lumen (development details to be announced)"
        edit = "Project Lumen (expanded the experimental compiler to target native devices)"
        assert observe(state, source_id, project_page(draft), 1).status == "baseline"
        first = observe(state, source_id, project_page(edit), 8)
        assert first.status == "candidate"
        assert not first.material_signals
        candidate = project_records(first.material_candidates)
        assert len(candidate) == 1
        assert candidate[0]["first_observed_at"] == "2026-11-08T08:00:00Z"
        materialize(state, expedited_only=True)
        assert not state.pending_agent_reviews()

        extra = '<p><a href="https://example.org/forge">Project Forge, a diagnostic program</a></p>'
        repeated = observe(state, source_id, project_page(edit, more=extra), 15)
        assert repeated.status == "candidate"
        ready = project_records(repeated.material_signals)
        assert [(row["signal_id"], row["first_observed_at"]) for row in ready] == [
            (candidate[0]["signal_id"], candidate[0]["first_observed_at"])
        ]
        materialize(state, expedited_only=True)
        assert len(state.pending_agent_reviews()) == 1


@pytest.mark.parametrize(
    ("section", "before", "after", "family"),
    [
        (
            "Patents", "U.S. Patent 12345678 (application pending)",
            "U.S. Patent 12345678 (granted)", "patent",
        ),
        (
            "Education", "PhD in Computer Science (expected graduation 2027)",
            "PhD in Computer Science (successfully defended)", "education",
        ),
        (
            "Service", "Lumen Symposium program committee",
            "Appointed Program Chair of Lumen Symposium", "service",
        ),
    ],
)
def test_state_change_needs_no_link_or_exact_category(tmp_path, section, before, after, family):
    with closing(PortableState(tmp_path / "material.sqlite3")) as state:
        source_id = add_source(state)
        start = observe(state, source_id, homepage(section, f"<p>{before}</p>"), 1)
        update = observe(state, source_id, homepage(section, f"<p>{after}</p>"), 2)
        assert start.status == "baseline"
        assert update.status in {"candidate", "changed"}
        assert [row["fact"]["family"] for row in update.material_signals] == [family]
        assert not update.actionable_signals
        materialize(state, expedited_only=True)
        requests = state.pending_agent_reviews()
        assert len(requests) == 1
        assert requests[0]["event_id"].startswith("evt_material_")


def test_homepage_news_financing_is_routed_for_review_on_first_observation(tmp_path):
    with closing(PortableState(tmp_path / "financing.sqlite3")) as state:
        source_id = add_source(state)
        before = homepage("News", "<p>Example Ventures (developing an early prototype)</p>")
        after = homepage("News", "<p>Example Ventures (raised its $10M Series A funding round)</p>")
        assert observe(state, source_id, before, 1).status == "baseline"
        update = observe(state, source_id, after, 8)
        assert update.status in {"candidate", "changed"}
        assert [(row["fact"]["family"], row["fact"]["status"]) for row in update.material_signals] == [
            ("finance", "funding_raised"),
        ]
        materialize(state, expedited_only=True)
        requests = state.pending_agent_reviews()
        assert len(requests) == 1
        assert requests[0]["event_id"].startswith("evt_material_")


def test_no_first_seen_fact_from_baseline_or_removal(tmp_path):
    with closing(PortableState(tmp_path / "exclusions.sqlite3")) as state:
        source_id = add_source(state)
        launch = project_page(PROJECT_LAUNCH)
        baseline = observe(state, source_id, launch, 1)
        assert baseline.status == "baseline"
        assert not baseline.material_signals
        removed = observe(state, source_id, homepage("Projects", ""), 2)
        assert not removed.material_signals
        materialize(state, expedited_only=True)
        assert not state.pending_agent_reviews()


def test_nonproduction_and_mismatched_identity_do_not_open_material_routes(tmp_path):
    with closing(PortableState(tmp_path / "identity.sqlite3")) as state:
        source_id = add_source(state)
        launch = project_page(PROJECT_LAUNCH)
        assert observe(state, source_id, project_page(PROJECT_DRAFT), 1).status == "baseline"
        for day, purpose in ((2, "acceptance"), (3, "validation")):
            assert not observe(state, source_id, launch, day, purpose=purpose).material_signals
        mismatch = observe(state, source_id, project_page(PROJECT_LAUNCH, name="Unrelated Carol Brown"), 4)
        assert mismatch.status in {"binding_conflict", "binding_review", "source_issue_pending", "source_issue"}
        assert not mismatch.material_signals
        materialize(state, expedited_only=True)
        assert not state.pending_agent_reviews()


def test_failed_observation_rolls_back_material_fact_route(tmp_path):
    with closing(PortableState(tmp_path / "atomic.sqlite3")) as state:
        source_id = add_source(state)
        observe(state, source_id, project_page(PROJECT_DRAFT), 1)
        state.db.execute(
            """CREATE TRIGGER reject_observation BEFORE INSERT ON observations
               BEGIN SELECT RAISE(ABORT, 'injected observation failure'); END"""
        )
        with pytest.raises(sqlite3.IntegrityError, match="injected observation failure"):
            observe(state, source_id, project_page(PROJECT_LAUNCH), 2)
        state.db.execute("DROP TRIGGER reject_observation")
        retried = observe(state, source_id, project_page(PROJECT_LAUNCH), 3)
        assert [(x["first_observed_at"], x["fact"]["family"]) for x in retried.material_signals] == [
            ("2026-11-03T08:00:00Z", "release"),
        ]
