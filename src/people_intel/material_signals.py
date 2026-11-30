"""Pure, conservative recognition of material non-paper assertions.

These are evidence candidates for an Agent, never verified real-world events.
The caller owns identity/completeness gates, first-read policy and persistence.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any


_RELEASE_CATEGORIES = {"project", "repository", "product", "model", "dataset", "software", "tool"}
_AWARD_CATEGORIES = {"award", "honor", "honour", "fellowship", "competition"}
_MONEY = re.compile(r"(?:[$€£¥￥]\s*\d[\d,.]*(?:\s*(?:billion|million|thousand|[bmk]|亿|万))?|\d[\d,.]*\s*(?:million|billion|亿元|万元|万美元|亿美元|万欧元|亿美元|美元|人民币|euros?|USD|CNY|RMB))", re.I)
_HONOR = re.compile(r"\b(?:awards?|prize|medal|fellowship|scholarship|competition|contest|championship|challenge)\b|奖|荣誉|会士|院士|竞赛|比赛", re.I)
_RELEASE_NOUN = re.compile(r"\b(?:model|dataset|product|software|tool|platform|framework|library|benchmark|project|code|API)\b|模型|数据集|产品|软件|工具|平台|框架|代码|项目", re.I)
_PATENT = re.compile(r"\bpatent\b|专利", re.I)
_DEGREE = re.compile(r"\b(?:Ph\.?D\.?|doctorate|doctoral|master'?s?|bachelor'?s?|M\.?Sc\.?|B\.?Sc\.?|M\.?S\.?|B\.?S\.?)\b|博士|硕士|学士", re.I)
_ACADEMIC_SERVICE_ROLE = (
    r"\b(?:(?:program(?:me)?|general|area) (?:co[- ]?)?chair|editor[- ]in[- ]chief)\b"
    r"|程序委员会(?:联合)?主席|大会主席|领域主席|期刊主编"
)
_SERVICE_APPOINTMENT_CLAIM = re.compile(
    rf"^(?:appointed\s+(?:(?:to\s+serve\s+as|as|the|a)\s+)*|担任\s*|现任\s*)"
    rf"(?:{_ACADEMIC_SERVICE_ROLE})", re.I,
)
_UNASSERTED = re.compile(
    r"\b(?:rumou?red?|allegedly|reportedly|speculat(?:ed|ion))\b|"
    r"\b(?:will|may|might|plans? to|planning to|hopes? to|expected to|aims? to|intends? to)\s+(?:be\s+)?"
    r"(?:releas\w*|launch\w*|rais\w*|acquir\w*|receiv\w*|win|defend\w*|graduat\w*|open[-\s]?sourc\w*|grant\w*)|"
    r"\b(?:not yet|has not|have not|was not|were not|did not|never)\b.{0,35}"
    r"\b(?:released|launched|raised|acquired|received|won|defended|graduated|granted|awarded)\b|"
    r"\bacquisition plans\b|传闻|据传|尚未|未获|未曾|并未|收购计划|收购意向|融资目标|筹资目标|没有.{0,8}(?:获得|完成|发布|收购)|"
    r"(?:计划|拟|预计|有望|可能|即将|将会|将于).{0,25}(?:发布|开源|融资|收购|获得|获奖|答辩|毕业|授权)",
    re.I,
)
_BOILERPLATE = re.compile(
    r"^(?:copyright\b|all rights reserved\b|powered by\b|built with\b|privacy policy\b|"
    r"cookie settings\b|last updated\b|version history\b|release notes\b|changelog\b|"
    r"references?\s*:|updated?\s+(?:the\s+)?dependenc|bumped?\s+(?:the\s+)?dependenc|"
    r"版权所有|隐私政策|本站由|页面更新时间|版本历史|更新依赖|升级依赖)", re.I,
)


def is_academic_service_appointment(claim: str) -> bool:
    return bool(_SERVICE_APPOINTMENT_CLAIM.match(claim))


def _text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"<[^>]{0,500}>", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:2_000]


def _key(value: Any) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", " ", _text(value).casefold()).strip()


def _attribute_subject(attributes: dict[str, Any], family: str) -> str:
    fields = {
        "finance": ("company", "organization", "project_name", "title", "name"),
        "release": ("product_name", "model_name", "dataset_name", "project_name", "title", "name"),
        "award": ("award_name", "award", "fellowship", "title", "name"),
        "education": ("degree", "title", "name"),
        "patent": ("patent_title", "patent_number", "title", "name"),
        "service": ("conference", "event", "title", "name"),
    }[family]
    return next((_text(attributes[field]) for field in fields if _text(attributes.get(field))), "")


def _subject(text: str, attributes: dict[str, Any], family: str) -> str:
    explicit = _attribute_subject(attributes, family)
    if explicit:
        return explicit[:240]
    # A bracketed status changes the assertion, not the entity's identity.
    without_status = re.sub(r"\([^)]{0,160}\)|（[^）]{0,160}）", " ", text)
    without_status = re.sub(r"^\s*(?:\[?20\d{2}[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?\]?\s*[:：-]?\s*)", "", without_status)
    if family == "release":
        match = re.search(r"\b(?:open[-\s]?sourced|released|launched|unveiled)\s+(?:our\s+|the\s+|a\s+)?(.{2,150})", without_status, re.I)
        if match:
            without_status = re.split(r"\s+(?:as|with|at|on|for|under)\s+|\.\s+(?=[A-Z])|[,;。；]", match[1], maxsplit=1)[0]
    elif family == "award":
        match = re.search(r"\b(?:received|won|awarded|recipient of|winner of|selected for)\s+(?:the\s+|a\s+)?(.{2,160})", without_status, re.I)
        if match:
            without_status = re.split(r"[,;。；]", match[1], maxsplit=1)[0]
    elif family == "finance":
        match = re.search(r"^(.{1,100}?)\s+(?:has\s+|have\s+|was\s+)?(?:raised|secured|closed|acquired|announced)\b", without_status, re.I)
        if match:
            without_status = match[1]
    return re.sub(r"\s+", " ", without_status).strip(" .,:;：；")[:240]


def _make(family: str, status: str, text: str, attributes: dict[str, Any]) -> dict[str, Any]:
    subject = _subject(text, attributes, family)
    details: dict[str, Any] = {}
    if family == "finance":
        amounts = sorted({_key(match[0]) for match in _MONEY.finditer(text)})
        if amounts:
            details["amounts"] = amounts
        rounds = re.findall(r"\b(?:series\s+[A-H]|pre[-\s]?seed|seed(?: round)?|IPO)\b|[A-H]轮|种子轮|天使轮", text, re.I)
        if rounds:
            details["rounds"] = sorted({_key(value) for value in rounds})
    if family == "release":
        versions = re.findall(r"\bv\d+(?:\.\d+){0,3}\b", text, re.I)
        if versions:
            details["versions"] = sorted({_key(value) for value in versions})
    if family == "patent":
        identifiers = re.findall(r"\b(?:US|CN|EP|WO)\s*\d[\d,\s]{4,25}(?:[A-Z]\d?)?\b", text, re.I)
        if identifiers:
            details["patents"] = sorted({_key(value) for value in identifiers})
    return {
        "family": family, "status": status, "subject": subject,
        "evidence_text": text,
        "signature": {"family": family, "status": status, "subject_key": _key(subject), "details": details},
    }


def _release_status(text: str) -> str | None:
    if re.search(r"private\s+(?:beta|preview)|closed\s+beta|内测|封闭测试", text, re.I):
        return "private_beta"
    if re.search(r"\bbeta\b|public preview|公测|公开测试|预览版", text, re.I):
        return "beta_available"
    if re.search(r"open[-\s]?sourced|\bopen source\b|已开源|正式开源|公开源代码", text, re.I):
        return "open_sourced"
    if re.search(r"\breleased\b|public release|\blaunched\b|general availability|正式发布|正式上线|公开发布|已发布|已上线|发布了|上线了|推出了", text, re.I):
        return "released"
    return None


def _infer(text: str, attributes: dict[str, Any], category: str) -> dict[str, Any] | None:
    if not text or _BOILERPLATE.search(text) or _UNASSERTED.search(text):
        return None
    structured_status = _text(attributes.get("status") or attributes.get("release_status") or attributes.get("patent_status") or attributes.get("degree_status"))
    if _UNASSERTED.search(structured_status) or _key(structured_status) in {"planned", "pending", "rumor", "rumour", "预计", "计划"}:
        return None

    # Signed/announced acquisitions are not completed acquisitions.
    acquisition = re.search(r"\b(?:announced (?:the )?acquisition|signed (?:an? )?(?:definitive )?agreement to acquire)\b|宣布收购|签署.{0,12}收购协议", text, re.I)
    acquired = re.search(r"\b(?:was acquired by|has been acquired by|completed (?:the )?acquisition|acquisition (?:has )?closed)\b|(?:已|完成|正式).{0,4}收购|完成(?:了)?(?:对.{1,50}的)?收购|被.{1,35}收购|收购了.{1,30}(?:公司|业务)", text, re.I)
    named_acquisition = re.search(r"\b[A-Z][\w&.-]{1,40}(?:\s+[A-Z][\w&.-]{1,40})?\s+(?:has\s+)?acquired\s+[A-Z][\w&.-]{1,40}", text)
    if acquisition or acquired or named_acquisition:
        return _make("finance", "acquired" if acquired or named_acquisition else "acquisition_announced", text, attributes)
    if re.search(r"\b(?:raised|secured|closed)\b.{0,100}\b(?:funding|financing|series [A-H]|seed round)\b|\b(?:raised|closed)\b.{0,35}[$€£¥￥]|完成.{0,20}(?:融资|轮投资)|获得.{0,25}融资", text, re.I):
        return _make("finance", "funding_raised", text, attributes)
    if re.search(r"\b(?:received|awarded|secured|won)\b.{0,90}\b(?:grant|research funding)\b|获(?:得|批).{0,35}(?:项目资助|科研资助|基金资助)|获得.{0,15}基金|获批.{0,25}基金.{0,12}项目", text, re.I):
        return _make("finance", "grant_awarded", text, attributes)

    release_context = category in _RELEASE_CATEGORIES or bool(_RELEASE_NOUN.search(text))
    release_status = _release_status(text + " " + structured_status)
    explicit_release = re.search(r"\b(?:released|launched|unveiled|open[-\s]?sourced|made.{1,65}publicly available)\b|(?:已|正式|公开)?发布|(?:已|正式)?开源|上线|开放公测|开放内测", text, re.I)
    bracketed_release = re.search(r"\([^)]*(?:public release|private beta|beta|released|open source)[^)]*\)", text, re.I)
    if release_context and release_status and (explicit_release or bracketed_release or structured_status):
        if not (re.search(r"\b(?:paper|manuscript|preprint)\b|论文", text, re.I) and not _RELEASE_NOUN.search(text)):
            return _make("release", release_status, text, attributes)
    if re.search(r"\bopen[-\s]?sourced\s+[A-Z][\w.-]+", text):
        return _make("release", "open_sourced", text, attributes)

    if _PATENT.search(text) and re.search(r"\b(?:granted|issued|authorized)\b|(?:获|已|被|得到).{0,6}授权|授权公告", text + " " + structured_status, re.I):
        return _make("patent", "granted", text, attributes)

    if _HONOR.search(text) and not re.search(r"\b(?:feedback|applications?|eligibility|apply for|apply to)\b|申请条件|接受申请|申请材料", text, re.I):
        status = None
        if re.search(r"\b(?:finalist|runner[- ]up|honou?rable mention)\b|入围决赛|决赛选手|亚军|季军|荣誉提名", text, re.I):
            status = "finalist"
        elif re.search(r"\b(?:won|winner|first place|ranked (?:1st|first))\b|夺冠|冠军|一等奖|获得.{0,20}(?:金奖|银奖|铜奖)", text, re.I):
            status = "winner"
        elif re.search(r"\b(?:received|awarded|recipient of|selected for)\b|荣获|获颁|获得.{0,30}(?:奖|荣誉)|入选.{0,30}(?:会士|院士)", text, re.I):
            status = "fellowship_received" if re.search(r"fellowship|scholarship|奖学金", text, re.I) else "received"
        elif category in _AWARD_CATEGORIES and _key(structured_status) in {"received", "awarded", "winner", "finalist", "获奖", "获得"}:
            status = "winner" if _key(structured_status) == "winner" else "finalist" if _key(structured_status) == "finalist" else "received"
        if status:
            return _make("award", status, text, attributes)
    if re.search(r"\b(?:elected|named|selected)\b.{0,50}\b(?:IEEE|ACM|AAAI|AAAS)?\s*fellow\b|当选.{0,25}(?:会士|院士)", text, re.I):
        return _make("award", "fellow_elected", text, attributes)

    if _DEGREE.search(text):
        if re.search(r"\b(?:successfully\s+)?defended\s+(?:(?:my|his|her|their|the|a)\s+)?(?:(?:Ph\.?D\.?|doctoral|master'?s?|M\.?Sc\.?)\s+)?(?:thesis|dissertation|Ph\.?D\.?)\b|\(\s*(?:successfully\s+)?defended\s*\)|\bpassed\b.{0,30}\b(?:Ph\.?D\.?|doctoral)\b.{0,15}\b(?:defen[cs]e|viva)\b|(?:通过|完成).{0,10}(?:博士|硕士|学位|论文).{0,5}答辩", text, re.I):
            return _make("education", "defended", text, attributes)
        if re.search(r"\b(?:earned|received|awarded|completed)\s+(?:(?:my|his|her|their|the|a|an)\s+)?(?:Ph\.?D\.?|doctorate|doctoral degree|master'?s?(?: degree)?|bachelor'?s?(?: degree)?|M\.?Sc\.?|B\.?Sc\.?)\b|(?:获得|获颁|取得).{0,8}(?:博士|硕士|学士)学位", text, re.I) and not re.search(r"\b(?:offer|admission|scholarship|feedback)\b|录取|奖学金", text, re.I):
            return _make("education", "degree_awarded", text, attributes)
        if re.search(r"\bgraduated\b|(?:博士|硕士|学士).{0,5}毕业", text, re.I):
            return _make("education", "graduated", text, attributes)
        if category == "education" and _key(structured_status) in {"graduated", "defended", "degree awarded", "学位授予", "毕业"}:
            status = "defended" if _key(structured_status) == "defended" else "graduated" if _key(structured_status) in {"graduated", "毕业"} else "degree_awarded"
            return _make("education", status, text, attributes)

    keynote = re.search(r"\b(?:keynote|plenary)\b|大会主旨报告|大会特邀报告|全体大会报告", text, re.I)
    if keynote and re.search(r"\b(?:invited|invitation)\b|受邀|应邀", text, re.I):
        return _make("service", "keynote_invited", text, attributes)
    if keynote and re.search(r"\b(?:gave|delivered|presented)\b|作了|做了|发表了|完成.{0,8}报告", text, re.I):
        return _make("service", "keynote_delivered", text, attributes)
    major_role = re.search(_ACADEMIC_SERVICE_ROLE, text, re.I)
    if major_role and re.search(r"\b(?:appointed|elected|named|serving as|serve as)\b|担任|当选|获任|出任|现任", text, re.I):
        return _make("service", "chair_appointed", text, attributes)
    return None


def material_fact(*, action: str, item: dict[str, Any], source_kind: str) -> dict[str, Any] | None:
    """Return an explicit non-paper assertion, preserving its literal status.

    ``signature`` is a JSON-serializable dict for the caller's per-source episode
    key. Formatting and unrelated prose do not create another assertion. The
    helper never infers dates, completed acquisitions, or degree conferral.
    """
    if action not in {"addition", "modification"} or not isinstance(item, dict):
        return None
    category = _key(item.get("category") or "content")
    after_attributes = item.get("after_attributes") or item.get("attributes") or {}
    before_attributes = item.get("before_attributes") or {}
    if not isinstance(after_attributes, dict) or not isinstance(before_attributes, dict):
        return None
    after = _text(item.get("after") or item.get("text"))
    before = _text(item.get("before"))
    if not after:
        return None

    def infer(value: str, attributes: dict[str, Any]) -> dict[str, Any] | None:
        probe = " ".join(dict.fromkeys(part for part in (
            value, _text(attributes.get("description")), _text(attributes.get("summary")),
        ) if part))
        return _infer(probe, attributes, category)

    fact = infer(after, after_attributes)
    previous = infer(before, before_attributes) if before else None
    if action == "modification":
        if previous and fact and previous["signature"] == fact["signature"]:
            return None
        # A stored honor title correction is material, without claiming that a
        # second award was newly won. Do not drop the new title's only evidence.
        honor_correction = (
            category in _AWARD_CATEGORIES and bool(before)
            and _key(before) != _key(after)
            and bool(_HONOR.search(before) and _HONOR.search(after))
            and not _BOILERPLATE.search(after) and not _UNASSERTED.search(after)
            and (not fact or previous and fact["family"] == previous["family"] == "award" and fact["status"] == previous["status"])
        )
        if honor_correction:
            fact = fact or _make("award", "title_corrected", after, after_attributes)
            fact["change_kind"] = "title_correction"
        elif fact:
            fact["change_kind"] = "status_change" if previous else "new_assertion"
        if fact:
            fact["before_evidence"] = before
    elif fact:
        fact["change_kind"] = "addition"
    return fact
