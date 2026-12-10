"""Validate the Grokbot host's public search and source-reading receipts."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections.abc import Callable
from typing import Any

from people_intel.light_cli import _http_fetch, _looks_like_html, _safe_registered_url
from people_intel.light_tracker import _SemanticHTMLParser, health_status


_SEARCH_FAILURES = ("unavailable", "timeout", "rate_limited", "access_denied", "error")
_READ_FAILURES = (*_SEARCH_FAILURES, "html_shell", "authwall", "incomplete", "not_found")
_SEARCH_OK = {"searched", "no_result"}
_HTTP_PROVIDER = "people-tracking.public-http"


def public_provider_contract() -> dict[str, Any]:
    """Advertise capability order without assuming any particular host SDK."""
    return {
        "result_field": "provider_receipt",
        "search": {
            "field": "search_attempts",
            "max_attempts": 3,
            "order": ["actual authorized host search", "different authorized public search"],
            "fields": ["provider", "status"],
            "statuses": [*sorted(_SEARCH_OK), *_SEARCH_FAILURES],
        },
        "read": {
            "field": "read_attempts",
            "max_attempts": 20,
            "order": ["actual authorized public page reader", "different authorized public page reader"],
            "fields": ["provider", "status", "source_url"],
            "statuses": ["read", *_READ_FAILURES],
            "portable_reader": "python -m people_tracking_feishu.host_providers URL",
        },
        "partial_status": "search_partial",
    }


def validate_provider_receipt(
    receipt: Any,
    *,
    status: str,
    findings: list[dict[str, Any]],
    normalize_url: Callable[[Any], str],
) -> dict[str, Any]:
    """Validate route evidence before a result may advance search coverage.

    Providers are actual tool identifiers chosen by the host. These are its
    attestations and the contract does not imply independent fetch verification.
    """
    if not isinstance(receipt, dict) or set(receipt) != {"search_attempts", "read_attempts"}:
        raise ValueError("career search provider_receipt fields mismatch")
    search = _attempts(receipt["search_attempts"], "search", normalize_url)
    read = _attempts(receipt["read_attempts"], "read", normalize_url)
    search_found = any(attempt["status"] == "searched" for attempt in search)
    search_completed = any(attempt["status"] in _SEARCH_OK for attempt in search)
    pages_read = {attempt["source_url"] for attempt in read if attempt["status"] == "read"}
    unresolved = {attempt["source_url"] for attempt in read} - pages_read
    if findings and (not search_found or any(item["source_url"] not in pages_read for item in findings)):
        raise ValueError("career findings require an executed search and a successful original-source read")
    if status in {"searched", "no_result"} and (not search_completed or unresolved):
        raise ValueError("career search coverage requires a completed search and no unresolved source reads")
    if status == "search_partial" and not unresolved:
        raise ValueError("partial career search requires an unresolved original-source read")
    if status == "search_unavailable" and search_completed and not unresolved:
        raise ValueError("completed career search without unresolved reads must report its results")
    return {"search_attempts": search, "read_attempts": read}


def _attempts(
    attempts: Any, kind: str, normalize_url: Callable[[Any], str],
) -> list[dict[str, Any]]:
    contract = public_provider_contract()[kind]
    if not isinstance(attempts, list) or len(attempts) > contract["max_attempts"]:
        raise ValueError(f"too many or invalid career {kind} provider attempts")
    normalized = []
    seen = set()
    for attempt in attempts:
        if not isinstance(attempt, dict) or set(attempt) != set(contract["fields"]):
            raise ValueError(f"career {kind} provider attempt fields mismatch")
        provider, status = attempt["provider"], attempt["status"]
        if not isinstance(provider, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", provider):
            raise ValueError("career provider must be an actual tool identifier")
        if status not in contract["statuses"]:
            raise ValueError(f"unsupported career {kind} provider status")
        entry = {"provider": provider, "status": status}
        if kind == "read":
            entry["source_url"] = normalize_url(attempt["source_url"])
        key = (provider.casefold(), entry.get("source_url"))
        if key in seen:
            raise ValueError("duplicate career provider attempt")
        seen.add(key)
        normalized.append(entry)
    return normalized


def read_public_source(url: str) -> dict[str, Any]:
    """Read a bounded public source for review, independently of the search tool.

    The tracker transport validates public addressing at each redirect and uses
    verified TLS. This reader never writes observations or supplies a model's
    evidence claim automatically.
    """
    requested = _safe_registered_url(url)
    if not requested:
        return {"provider": _HTTP_PROVIDER, "status": "access_denied", "http_status": None}
    observation = _http_fetch(
        requested,
        headers={
            "User-Agent": "people-tracking-feishu (+public evidence reader)",
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8",
        },
        timeout=15,
    )
    receipt = {
        "provider": _HTTP_PROVIDER,
        "source_url": requested,
        "http_status": observation.status_code,
    }
    health, _ = health_status(observation, "homepage")
    if health != "healthy" or observation.body is None:
        if observation.status_code == 429:
            status = "rate_limited"
        elif observation.status_code == 404:
            status = "not_found"
        elif health in {"captcha", "authwall", "blocked"}:
            status = "authwall"
        elif observation.status_code in {401, 403}:
            status = "access_denied"
        else:
            status = "unavailable"
        return {**receipt, "status": status}
    final_url = _safe_registered_url(observation.final_url or requested)
    if not final_url:
        return {**receipt, "status": "access_denied"}
    body = observation.body
    if not isinstance(body, bytes):
        return {**receipt, "status": "incomplete"}
    content_type = observation.content_type.casefold()
    text = body.decode("utf-8", errors="replace")
    if "html" in content_type or _looks_like_html(body):
        parser = _SemanticHTMLParser(recover_profile_blocks=True)
        parser.feed(text)
        parser.close()
        blocks = [value for tag, value, _ in parser.blocks if tag != "title"]
        text = "\n".join(blocks)
        missing_status = "html_shell"
    elif "text/plain" in content_type:
        missing_status = "incomplete"
    else:
        return {**receipt, "status": "incomplete"}
    if len(text.strip()) < 24 or text.count("\ufffd") > 8:
        return {**receipt, "status": missing_status}
    return {
        **receipt,
        "status": "read",
        "final_url": final_url,
        "read_at": observation.observed_at,
        "body_sha256": hashlib.sha256(body).hexdigest(),
        "text": text[:16_000],
        "text_truncated": len(text) > 16_000,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Read a bounded public source for fact review.")
    parser.add_argument("url")
    args = parser.parse_args()
    print(json.dumps(read_public_source(args.url), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
