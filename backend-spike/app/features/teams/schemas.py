from __future__ import annotations

from pydantic import BaseModel, Field


class TeamIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class InviteIn(BaseModel):
    expires_in_hours: int = Field(default=72, ge=1, le=24 * 14)


class ConsentIn(BaseModel):
    consent_explainback: bool | None = None
    consent_voice: bool | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=120)


class TeamUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)


class RoleIn(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    slug: str = Field(min_length=1, max_length=50, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    description: str | None = Field(default=None, max_length=500)
    permission_slugs: list[str] = Field(default_factory=list, max_length=30)


class RoleAssignmentIn(BaseModel):
    role_id: int = Field(gt=0)


class RoleUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=50)
    description: str | None = Field(default=None, max_length=500)
    permission_slugs: list[str] | None = Field(default=None, max_length=30)
