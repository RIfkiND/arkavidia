"""Error domain + respons RFC 9457 (application/problem+json)."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    status: int = 500
    title: str = "Internal server error"
    type_: str = "about:blank"

    def __init__(self, detail: str | None = None, **extra: Any) -> None:
        super().__init__(detail or self.title)
        self.detail = detail or self.title
        self.extra = extra


class BadRequest(AppError):
    status, title, type_ = 400, "Invalid request", "/problems/bad-request"


class Unauthorized(AppError):
    status, title, type_ = 401, "Unauthenticated", "/problems/unauthorized"


class InsufficientCredit(AppError):
    status, title, type_ = 402, "Insufficient credit balance", "/problems/insufficient-credit"


class PolicyDenied(AppError):
    status, title, type_ = 403, "Policy denied", "/problems/policy-denied"


class NotFound(AppError):
    status, title, type_ = 404, "Not found", "/problems/not-found"


class Conflict(AppError):
    status, title, type_ = 409, "State conflict", "/problems/conflict"


class InvalidAIOutput(AppError):
    status, title, type_ = 422, "Invalid AI output", "/problems/invalid-ai-output"


class QuotaExceeded(AppError):
    status, title, type_ = 429, "Team quota exceeded", "/problems/quota-exceeded"


class AIUnavailable(AppError):
    status, title, type_ = 503, "AI service unavailable", "/problems/ai-unavailable"


def problem(status: int, title: str, detail: str, type_: str, request_id: str | None,
            **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"type": type_, "title": title, "status": status, "detail": detail}
    if request_id:
        body["request_id"] = request_id
    body.update(extra)
    return body
