from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from app.errors import BadRequest
from app.features.auth import CurrentUser
from app.features.auth.schemas import OAuthCallbackResponse, OAuthStartResponse, UserProfile
from app.features.auth.service import AuthService

router = APIRouter(prefix="/v1/auth", tags=["auth"])
PKCE_COOKIE = "oauth_pkce_verifier"
STATE_COOKIE = "oauth_pkce_state"


class OAuthCallbackQuery(BaseModel):
    code: str | None = Field(default=None, min_length=1)
    state: str | None = None
    error: str | None = None


def _service(request: Request) -> AuthService:
    return AuthService(request.app.state.db, request.app.state.settings)


AuthServiceDep = Annotated[AuthService, Depends(_service)]


@router.get("/oauth/{provider}", response_model=OAuthStartResponse)
async def start_oauth(
    provider: str, service: AuthServiceDep, response: Response
) -> OAuthStartResponse:
    authorization_url, state, code_verifier = service.authorization_url(provider)
    redirect_url = service.settings.supabase_oauth_redirect_url
    cookie_options = {
        "httponly": True,
        "secure": redirect_url.startswith("https://"),
        "samesite": "lax",
        "max_age": 600,
        "path": "/v1/auth/callback",
    }
    response.set_cookie(key=PKCE_COOKIE, value=code_verifier, **cookie_options)
    response.set_cookie(key=STATE_COOKIE, value=state, **cookie_options)
    return OAuthStartResponse(authorization_url=authorization_url, state=state)


@router.get("/callback", response_model=OAuthCallbackResponse)
async def oauth_callback(
    query: Annotated[OAuthCallbackQuery, Query()],
    service: AuthServiceDep,
    request: Request,
    response: Response,
) -> OAuthCallbackResponse:
    if query.error:
        raise BadRequest(f"OAuth provider rejected the request: {query.error}")
    if query.code is None:
        raise BadRequest("OAuth code was not provided")
    code_verifier = request.cookies.get(PKCE_COOKIE)
    state = request.cookies.get(STATE_COOKIE)
    if not code_verifier or not state:
        raise BadRequest("OAuth PKCE cookies are missing; restart sign-in")
    result = await service.exchange_code(query.code, state, code_verifier)
    response.delete_cookie(PKCE_COOKIE, path="/v1/auth/callback")
    response.delete_cookie(STATE_COOKIE, path="/v1/auth/callback")
    return result


@router.get("/me", response_model=UserProfile)
async def auth_me(user: CurrentUser, service: AuthServiceDep) -> UserProfile:
    return await service.current_profile(user.user_id, user.claims)
