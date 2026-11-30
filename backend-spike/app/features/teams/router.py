from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.config import Database, Settings
from app.deps import db, settings
from app.features.auth import CurrentUser
from app.features.teams.schemas import (
    ConsentIn,
    InviteIn,
    RoleAssignmentIn,
    RoleIn,
    RoleUpdateIn,
    TeamIn,
    TeamUpdateIn,
)
from app.features.teams.service import TeamService

router = APIRouter(prefix="/v1", tags=["teams"])
DB = Annotated[Database, Depends(db)]
CFG = Annotated[Settings, Depends(settings)]


def _service(database: DB, cfg: CFG) -> TeamService:
    return TeamService(database, cfg)


ServiceDep = Annotated[TeamService, Depends(_service)]


@router.post("/teams", status_code=status.HTTP_201_CREATED)
async def create_team(body: TeamIn, user: CurrentUser, service: ServiceDep) -> dict:
    return await service.create(user, body.name)


@router.get("/teams")
async def list_teams(user: CurrentUser, service: ServiceDep) -> dict:
    return await service.list_teams(user)


@router.patch("/teams/{team_id}")
async def update_team(team_id: UUID, body: TeamUpdateIn, user: CurrentUser, service: ServiceDep) -> dict:
    return await service.update(user, team_id, body)


@router.get("/teams/{team_id}/members")
async def list_members(team_id: UUID, user: CurrentUser, service: ServiceDep) -> dict:
    return await service.members(user, team_id)


@router.post("/teams/{team_id}/invites", status_code=status.HTTP_201_CREATED)
async def create_invite(team_id: UUID, body: InviteIn, user: CurrentUser, service: ServiceDep) -> dict:
    return await service.create_invite(user, team_id, body)


@router.post("/invites/{token}/accept")
async def accept_invite(token: str, user: CurrentUser, service: ServiceDep) -> dict:
    return await service.accept_invite(user, token)


@router.get("/teams/{team_id}/roles")
async def list_roles(team_id: UUID, user: CurrentUser, service: ServiceDep) -> dict:
    return await service.list_roles(user, team_id)


@router.post("/teams/{team_id}/roles", status_code=status.HTTP_201_CREATED)
async def create_role(team_id: UUID, body: RoleIn, user: CurrentUser, service: ServiceDep) -> dict:
    return await service.create_role(user, team_id, body)


@router.patch("/teams/{team_id}/roles/{role_id}")
async def update_role(
    team_id: UUID,
    role_id: int,
    body: RoleUpdateIn,
    user: CurrentUser,
    service: ServiceDep,
) -> dict:
    return await service.update_role(user, team_id, role_id, body)


@router.delete("/teams/{team_id}/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_role(team_id: UUID, role_id: int, user: CurrentUser, service: ServiceDep) -> None:
    await service.delete_role(user, team_id, role_id)


@router.patch("/teams/{team_id}/members/{target_id}/role")
async def assign_role(
    team_id: UUID,
    target_id: UUID,
    body: RoleAssignmentIn,
    user: CurrentUser,
    service: ServiceDep,
) -> dict:
    return await service.assign_role(user, team_id, target_id, body.role_id)


@router.delete("/teams/{team_id}/members/{target_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(team_id: UUID, target_id: UUID, user: CurrentUser, service: ServiceDep) -> None:
    await service.remove_member(user, team_id, target_id)


@router.get("/me")
async def me(user: CurrentUser, database: DB) -> dict:
    async with database.user_tx(user.claims) as conn:
        row = await conn.fetchrow("select * from public.users where id = $1", user.user_id)
    return {"user": dict(row)} if row else {"user": None}


@router.patch("/me")
async def update_me(body: ConsentIn, user: CurrentUser, database: DB) -> dict:
    async with database.user_tx(user.claims) as conn:
        row = await conn.fetchrow(
            """update public.users set consent_explainback = coalesce($2, consent_explainback),
                 consent_voice = coalesce($3, consent_voice), display_name = coalesce($4, display_name),
                 consent_at = case when $2::bool is not null or $3::bool is not null
                                   then now() else consent_at end
               where id = $1 returning *""",
            user.user_id,
            body.consent_explainback,
            body.consent_voice,
            body.display_name,
        )
    return {"user": dict(row)} if row else {"user": None}
