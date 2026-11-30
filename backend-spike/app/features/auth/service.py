from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
import jwt

from app.config import Database, Settings
from app.errors import BadRequest, NotFound, Unauthorized
from app.features.auth.jwt import TokenVerifier
from app.features.auth.repository import AuthRepository
from app.features.auth.schemas import OAuthCallbackResponse, SupabaseTokenResponse, UserProfile


def _pkce_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class AuthService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        repository: AuthRepository | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.repository = repository or AuthRepository()

    def authorization_url(self, provider: str) -> tuple[str, str, str]:
        if not self.settings.supabase_url or not self.settings.supabase_anon_key.get_secret_value():
            raise BadRequest("SUPABASE_URL and SUPABASE_ANON_KEY must be configured")
        provider = provider.strip().lower()
        if provider not in self.settings.supabase_oauth_providers_list:
            raise BadRequest("OAuth provider is not allowed")
        state_secret = self.settings.supabase_oauth_state_secret
        redirect_url = self.settings.supabase_oauth_redirect_url
        if state_secret is None or not state_secret.get_secret_value() or not redirect_url:
            raise BadRequest(
                "OAuth is not configured: SUPABASE_OAUTH_STATE_SECRET and "
                "SUPABASE_OAUTH_REDIRECT_URL are required"
            )
        code_verifier = secrets.token_urlsafe(64)
        code_challenge = _pkce_challenge(code_verifier)
        now = int(time.time())
        state = jwt.encode(
            {
                "provider": provider,
                "redirect_uri": redirect_url,
                "code_challenge": code_challenge,
                "iat": now,
                "exp": now + 600,
            },
            state_secret.get_secret_value(),
            algorithm="HS256",
        )
        # Supabase owns the OAuth state parameter and returns its own flow ID.
        # Our signed state is kept in an HttpOnly cookie and checked on callback.
        query = urlencode(
            {
                "provider": provider,
                "redirect_to": redirect_url,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        authorization_url = f"{self.settings.supabase_url.rstrip('/')}/auth/v1/authorize?{query}"
        return authorization_url, state, code_verifier

    async def exchange_code(
        self, code: str, state: str | None, code_verifier: str
    ) -> OAuthCallbackResponse:
        if not code.strip():
            raise BadRequest("OAuth code is required")
        self._verify_state(state, code_verifier)
        payload = await self._post_token(code, code_verifier)
        try:
            claims = TokenVerifier(self.settings).verify(payload.access_token)
            user_id = UUID(claims["sub"])
        except (Unauthorized, KeyError, ValueError) as exc:
            raise Unauthorized("Supabase access token is invalid") from exc
        if user_id != payload.user.id:
            raise Unauthorized("OAuth token identity does not match")

        async with self.database.service_tx() as conn:
            profile = await self.repository.upsert_profile(
                conn,
                user_id=user_id,
                email=payload.user.email,
                metadata=payload.user.metadata,
            )
        return OAuthCallbackResponse(
            access_token=payload.access_token,
            refresh_token=payload.refresh_token,
            token_type=payload.token_type,
            expires_in=payload.expires_in,
            user=profile,
        )

    async def current_profile(self, user_id: UUID, claims: dict[str, Any]) -> UserProfile:
        async with self.database.user_tx(claims) as conn:
            profile = await self.repository.get_profile(conn, user_id)
        if profile is None:
            raise NotFound("User profile does not exist")
        if not profile.is_active:
            raise Unauthorized("User is inactive")
        return profile

    def _verify_state(self, state: str | None, code_verifier: str) -> None:
        secret = self.settings.supabase_oauth_state_secret
        if secret is None or not secret.get_secret_value() or not state:
            raise BadRequest("OAuth state is required")
        try:
            claims = jwt.decode(state, secret.get_secret_value(), algorithms=["HS256"])
        except jwt.PyJWTError as exc:
            raise BadRequest("OAuth state is invalid or expired") from exc
        if claims.get("redirect_uri") != self.settings.supabase_oauth_redirect_url:
            raise BadRequest("OAuth state does not match")
        if (
            not code_verifier.isascii()
            or not 43 <= len(code_verifier) <= 128
            or not all(char.isalnum() or char in "-._~" for char in code_verifier)
        ):
            raise BadRequest("OAuth PKCE verifier is invalid")
        expected_challenge = claims.get("code_challenge")
        if not isinstance(expected_challenge, str) or not hmac.compare_digest(
            expected_challenge, _pkce_challenge(code_verifier)
        ):
            raise BadRequest("OAuth PKCE verifier does not match")

    async def _post_token(
        self, code: str, code_verifier: str
    ) -> SupabaseTokenResponse:
        url = f"{self.settings.supabase_url.rstrip('/')}/auth/v1/token"
        headers = {"apikey": self.settings.supabase_anon_key.get_secret_value()}
        try:
            async with httpx.AsyncClient(timeout=self.settings.supabase_auth_timeout_seconds) as client:
                response = await client.post(
                    url,
                    params={"grant_type": "pkce"},
                    json={"auth_code": code, "code_verifier": code_verifier},
                    headers=headers,
                )
        except httpx.HTTPError as exc:
            raise Unauthorized("Supabase Auth service is unavailable") from exc
        if response.is_error:
            raise Unauthorized("OAuth code could not be exchanged")
        try:
            return SupabaseTokenResponse.model_validate(response.json())
        except (ValueError, TypeError) as exc:
            raise Unauthorized("Supabase Auth response is invalid") from exc
