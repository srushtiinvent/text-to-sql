"""The per-visitor rate limit must key on the address the host saw, not one the client sent."""
import os
from pathlib import Path

import pytest
from fastapi import HTTPException
from starlette.requests import Request

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("T2S_CONFIG", str(ROOT / "config.deploy.toml"))  # committed, unlike config.toml
os.environ.setdefault("T2S_UPLOAD_DIR", str(ROOT / ".pytest_cache" / "t2s-uploads"))

from api import main  # noqa: E402


def _request(forwarded: str | None = None, peer: str = "10.0.0.1") -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


def test_uses_last_forwarded_entry():
    # The client sent "1.2.3.4"; the host appended the real address.
    assert main._client_ip(_request("1.2.3.4, 203.0.113.7")) == "203.0.113.7"


def test_single_forwarded_entry():
    assert main._client_ip(_request("203.0.113.7")) == "203.0.113.7"


def test_no_forwarded_header_uses_peer():
    assert main._client_ip(_request(None, peer="198.51.100.2")) == "198.51.100.2"


def test_blank_forwarded_header_uses_peer():
    assert main._client_ip(_request(" , ", peer="198.51.100.2")) == "198.51.100.2"


def test_faked_entries_do_not_reset_the_limit(monkeypatch):
    monkeypatch.setattr(main.cfg, "rate_limit_per_minute", 2)
    main._hits.clear()
    real = "203.0.113.9"
    main.rate_limit(_request(f"9.9.9.1, {real}"))
    main.rate_limit(_request(f"9.9.9.2, {real}"))
    with pytest.raises(HTTPException) as e:
        main.rate_limit(_request(f"9.9.9.3, {real}"))   # new fake address, same visitor
    assert e.value.status_code == 429
    main._hits.clear()
