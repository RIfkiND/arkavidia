from __future__ import annotations

import base64
import hashlib
from typing import cast
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from fastapi import Response
from pydantic import SecretStr

from app.config import Database, Settings
from app.errors import BadRequest, Unauthorized
from app.features.auth.router import PKCE_COOKIE, STATE_COOKIE, start_oauth
from app.features.auth.service import AuthService

STATE_SECRET = "test-oauth-state-secret-with-sufficient-entropy"


def build_service() -> AuthService:
    settings = Settings(
        supabase_url="https://project-ref.supabase.co",
        supabase_anon_key=SecretStr("test-anon-key"),
        supabase_oauth_redirect_url="http://localhost:8000/v1/auth/callback",
        supabase_oauth_state_secret=SecretStr(STATE_SECRET),
        supabase_oauth_providers="google",
    )
    return AuthService(cast(Database, object()), settings)


def test_authorization_url_uses_s256_pkce_and_signed_state() -> None:
    service = build_service()

    authorization_url, state, code_verifier = service.authorization_url("google")

    query = parse_qs(urlparse(authorization_url).query)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    claims = jwt.decode(state, STATE_SECRET, algorithms=["HS256"])

    assert query["code_challenge"] == [challenge]
    assert query["code_challenge_method"] == ["S256"]
    assert "state" not in query
    assert query["redirect_to"] == ["http://localhost:8000/v1/auth/callback"]
    assert claims["code_challenge"] == challenge
    assert "code_verifier" not in claims
    service._verify_state(state, code_verifier)


def test_state_verification_rejects_a_different_pkce_verifier() -> None:
    service = build_service()
    _, state, _ = service.authorization_url("google")

    with pytest.raises(BadRequest, match="PKCE verifier does not match"):
        service._verify_state(state, "x" * 43)


async def test_start_oauth_sets_http_only_state_and_verifier_cookies() -> None:
    service = build_service()
    response = Response()

    result = await start_oauth("google", service, response)

    cookie_headers = response.headers.getlist("set-cookie")
    assert len(cookie_headers) == 2
    assert any(header.startswith(f"{PKCE_COOKIE}=") for header in cookie_headers)
    assert any(
        header.startswith(f"{STATE_COOKIE}={result.state}") and "httponly" in header.lower()
        for header in cookie_headers
    )
    assert all("max-age=600" in header.lower() for header in cookie_headers)


async def test_token_exchange_sends_pkce_code_and_verifier(monkeypatch) -> None:
    service = build_service()
    captured: dict[str, object] = {}

    class FakeResponse:
        is_error = True

    class FakeClient:
        def __init__(self, timeout: float) -> None:
            captured["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback) -> None:
            return None

        async def post(self, url: str, **kwargs):
            captured["url"] = url
            captured.update(kwargs)
            return FakeResponse()

    monkeypatch.setattr("app.features.auth.service.httpx.AsyncClient", FakeClient)

    with pytest.raises(Unauthorized, match="OAuth code could not be exchanged"):
        await service._post_token("single-use-code", "v" * 43)

    assert captured["params"] == {"grant_type": "pkce"}
    assert captured["json"] == {
        "auth_code": "single-use-code",
        "code_verifier": "v" * 43,
    }
