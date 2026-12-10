from __future__ import annotations

import hashlib

import pytest

from people_intel.light_tracker import FetchObservation
from people_tracking_feishu import host_providers


def test_portable_public_reader_returns_bounded_original_text_and_receipt(monkeypatch):
    url = "https://research.example.org/announcement"
    body = (
        b"<html><head><title>Announcement</title></head><body>"
        b"<article><p>Alice Zhang joined the Research Lab as a Research Engineer.</p>"
        b"<script>untrusted hidden script</script></article></body></html>"
    )

    def fetch(target, *, headers, timeout):
        assert target == url
        assert timeout == 15
        assert "Authorization" not in headers and "Cookie" not in headers
        return FetchObservation(body=body, final_url=target)

    monkeypatch.setattr(host_providers, "_http_fetch", fetch)
    receipt = host_providers.read_public_source(url)
    assert receipt["status"] == "read"
    assert receipt["text"] == "Alice Zhang joined the Research Lab as a Research Engineer."
    assert receipt["source_url"] == receipt["final_url"] == url
    assert receipt["body_sha256"] == hashlib.sha256(body).hexdigest()


@pytest.mark.parametrize(
    "observation,expected",
    [
        (FetchObservation(body=b"<html><head><title>App</title></head><body><div id='root'></div></body></html>"), "html_shell"),
        (FetchObservation(body=None, status_code=429), "rate_limited"),
        (FetchObservation(body=None, status_code=403), "authwall"),
    ],
)
def test_portable_reader_does_not_claim_empty_or_restricted_pages_as_read(
    monkeypatch, observation, expected,
):
    monkeypatch.setattr(host_providers, "_http_fetch", lambda *args, **kwargs: observation)
    reply = host_providers.read_public_source("https://research.example.org/announcement")
    assert reply["status"] == expected
    assert not {"text", "body_sha256"} & reply.keys()


def test_portable_reader_refuses_unapproved_network_coordinates(monkeypatch):
    def fetch(*args, **kwargs):
        raise AssertionError("invalid original-source URL triggered network access")

    monkeypatch.setattr(host_providers, "_http_fetch", fetch)
    for url in (
        "http://127.0.0.1/secret",
        "https://research.example.org/announcement?token=private",
        "https://name:pass@research.example.org/announcement",
    ):
        receipt = host_providers.read_public_source(url)
        assert receipt["status"] == "access_denied" and "source_url" not in receipt
