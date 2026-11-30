from __future__ import annotations

import copy
import json

import pytest

from people_intel.material_signals import material_fact


@pytest.mark.parametrize("category,text,family,status", [
    ("content", "Acme raised $20 million in Series A funding.", "finance", "funding_raised"),
    ("content", "我们完成了5000万美元的A轮融资。", "finance", "funding_raised"),
    ("content", "Acme was acquired by Example Corp.", "finance", "acquired"),
    ("content", "Google acquired DeepMind.", "finance", "acquired"),
    ("content", "我们正式完成对Beta公司的收购。", "finance", "acquired"),
    ("content", "Acme announced the acquisition of Beta Ltd.", "finance", "acquisition_announced"),
    ("content", "Acme signed a definitive agreement to acquire Beta Ltd.", "finance", "acquisition_announced"),
    ("content", "Awarded an ERC Starting Grant for independent research.", "finance", "grant_awarded"),
    ("content", "获批国家自然科学基金青年项目。", "finance", "grant_awarded"),
    ("project", "Released Atlas 2.0, an open source reasoning model.", "release", "open_sourced"),
    ("project", "We released Atlas v2.0 model.", "release", "released"),
    ("content", "We launched the Atlas Data dataset.", "release", "released"),
    ("content", "我们发布了Atlas模型。", "release", "released"),
    ("project", "Project Lumen (Public release at CVPR 2027)", "release", "released"),
    ("project", "Project Lumen (Private beta)", "release", "private_beta"),
    ("project", "Project Lumen (Public beta)", "release", "beta_available"),
    ("award", "Received the ACM Research Fellowship.", "award", "fellowship_received"),
    ("content", "Won first place in the Kaggle Forecasting Competition.", "award", "winner"),
    ("content", "Selected as a finalist in the Robotics Challenge.", "award", "finalist"),
    ("award", "获得国家优秀研究生奖学金。", "award", "fellowship_received"),
    ("content", "Elected an IEEE Fellow.", "award", "fellow_elected"),
    ("content", "当选ACM会士。", "award", "fellow_elected"),
    ("education", "I successfully defended my doctoral dissertation.", "education", "defended"),
    ("education", "PhD in Computer Science (successfully defended)", "education", "defended"),
    ("content", "PhD in Computer Science (defended)", "education", "defended"),
    ("education", "Passed my doctoral defense.", "education", "defended"),
    ("education", "I received my Ph.D. degree from Example University.", "education", "degree_awarded"),
    ("education", "Graduated with a PhD in Computer Science.", "education", "graduated"),
    ("education", "通过博士论文答辩。", "education", "defended"),
    ("education", "获得计算机科学博士学位。", "education", "degree_awarded"),
    ("content", "U.S. Patent 12345678 (granted)", "patent", "granted"),
    ("content", "My patent for sensor calibration was granted.", "patent", "granted"),
    ("content", "传感器标定专利已获授权。", "patent", "granted"),
    ("content", "Invited to give the keynote at the Systems Forum.", "service", "keynote_invited"),
    ("content", "Delivered a plenary talk at the Systems Forum.", "service", "keynote_delivered"),
    ("content", "受邀作大会主旨报告。", "service", "keynote_invited"),
    ("content", "Serving as program chair for the Systems Forum.", "service", "chair_appointed"),
    ("content", "Appointed General Co-Chair for Systems Forum 2027.", "service", "chair_appointed"),
    ("content", "担任本届大会程序委员会主席。", "service", "chair_appointed"),
])
def test_explicit_material_assertions(category, text, family, status):
    result = material_fact(action="addition", item={"category": category, "text": text}, source_kind="homepage")
    assert result is not None
    assert (result["family"], result["status"]) == (family, status)
    assert result["subject"]
    assert result["evidence_text"] == text
    assert result["change_kind"] == "addition"
    json.dumps(result["signature"], ensure_ascii=False, sort_keys=True)


@pytest.mark.parametrize("text", [
    "We plan to release the Atlas model next year.",
    "The Atlas model will be released in December.",
    "The Atlas model has not been released.",
    "Acme may acquire Beta Ltd.",
    "Rumored acquisition of Acme by Beta Corp.",
    "据传Acme即将完成融资。",
    "计划下个月发布Atlas模型。",
    "PhD in Computer Science (will defend next year)",
    "PhD in Computer Science (not yet defended)",
    "PhD in Computer Science (third year)",
    "I received feedback on my doctoral dissertation.",
    "I received a PhD offer from Example University.",
    "Patent application pending.",
    "Filed a patent application for sensor calibration.",
    "Our model uses Atlas v2.0 for evaluation.",
    "Updated dependency Atlas to v2.0.",
    "Release notes: released Atlas model v2.0.",
    "Powered by Atlas model, released by Other Company.",
    "Copyright 2026 Acme. Released a new model.",
    "Interested in research funding and startup financing.",
    "Serving as an ordinary program committee member.",
    "Reviewer for Systems Forum 2027.",
    "Fellowship application was received by the committee.",
    "Award application eligibility and feedback.",
    "See our paper on company acquisition and funding.",
])
def test_plans_references_and_routine_prose_are_not_actual_facts(text):
    assert material_fact(action="addition", item={"category": "content", "text": text}, source_kind="homepage") is None


def test_no_link_degree_bracket_change_is_independently_recognized():
    result = material_fact(action="modification", item={
        "category": "education", "before": "PhD in Computer Science",
        "after": "PhD in Computer Science (successfully defended)",
        "before_attributes": {}, "after_attributes": {},
    }, source_kind="homepage")
    assert result is not None
    assert result["family"] == "education" and result["status"] == "defended"
    assert result["subject"] == "PhD in Computer Science"
    assert result["before_evidence"] == "PhD in Computer Science"
    assert "date" not in result and "degree_awarded" not in result.values()


@pytest.mark.parametrize("category,before,after,family,status", [
    ("project", "Project Lumen (Private beta)", "Project Lumen (Public release at CVPR 2027)", "release", "released"),
    ("content", "U.S. Patent 12345678 (application pending)", "U.S. Patent 12345678 (granted)", "patent", "granted"),
    ("award", "Received the ACM Research Fellowship.", "Won the ACM Research Fellowship.", "award", "winner"),
    ("education", "PhD in Computer Science (successfully defended)", "PhD in Computer Science (graduated)", "education", "graduated"),
])
def test_exact_before_after_status_transition(category, before, after, family, status):
    result = material_fact(action="modification", item={"category": category, "before": before, "after": after}, source_kind="homepage")
    assert result is not None
    assert (result["family"], result["status"]) == (family, status)
    assert result["before_evidence"] == before


def test_structured_release_status_does_not_require_different_display_text():
    item = {"category": "project", "before": "Atlas model", "after": "Atlas model",
            "before_attributes": {"title": "Atlas", "status": "private beta"},
            "after_attributes": {"title": "Atlas", "status": "released"}}
    result = material_fact(action="modification", item=item, source_kind="github")
    assert result is not None and result["status"] == "released"
    assert result["subject"] == "Atlas"


def test_description_fact_is_preserved_but_ordinary_description_edit_is_not():
    item = {"category": "project", "before": "Atlas model", "after": "Atlas model",
            "changed_fields": ["description"],
            "before_attributes": {"title": "Atlas", "description": "A reasoning model."},
            "after_attributes": {"title": "Atlas", "description": "We released the Atlas model."}}
    assert material_fact(action="modification", item=item, source_kind="homepage")["status"] == "released"
    item["after_attributes"]["description"] = "A fast and useful reasoning model."
    assert material_fact(action="modification", item=item, source_kind="homepage") is None


@pytest.mark.parametrize("before,after", [
    ("Outstanding Paper Award", "Best Paper Award"),
    ("Received the Outstanding Research Award.", "Received the Distinguished Research Award."),
])
def test_honor_title_correction_is_not_claimed_as_a_second_new_award(before, after):
    result = material_fact(action="modification", item={"category": "award", "before": before, "after": after}, source_kind="homepage")
    assert result is not None
    assert result["family"] == "award" and result["change_kind"] == "title_correction"
    assert result["before_evidence"] == before


def test_same_fact_punctuation_and_extra_explanation_do_not_change_signature():
    item = {"category": "project", "before": "We released Atlas model.",
            "after": "We released Atlas model. We improved the explanation of evaluation."}
    assert material_fact(action="modification", item=item, source_kind="homepage") is None
    item["after"] = "We released Atlas model!"
    assert material_fact(action="modification", item=item, source_kind="homepage") is None


def test_funding_amount_correction_is_kept_and_input_is_not_mutated():
    item = {"category": "content", "before": "Acme raised $10 million in Series A funding.",
            "after": "Acme raised $20 million in Series A funding."}
    original = copy.deepcopy(item)
    result = material_fact(action="modification", item=item, source_kind="homepage")
    assert result is not None
    assert result["signature"]["details"]["amounts"] == ["20 million"]
    assert item == original


def test_removals_empty_and_malformed_attributes_never_create_facts():
    for action, item in [("removal", {"text": "Acme raised $20 million in funding."}),
                         ("addition", {}),
                         ("addition", {"text": "We released Atlas model.", "attributes": "invalid"})]:
        assert material_fact(action=action, item=item, source_kind="homepage") is None
