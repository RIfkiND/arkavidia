from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import asyncpg

from app.config import Database, Settings, elevate
from app.errors import BadRequest, Conflict, NotFound, PolicyDenied
from app.features.auth.jwt import Principal
from app.features.common import audit
from app.features.teams.repository import TeamRepository
from app.features.teams.schemas import InviteIn, RoleIn, RoleUpdateIn, TeamUpdateIn

MAX_MEMBERS = 6
BUILTIN_SLUGS = {"leader", "member"}


class TeamService:
    def __init__(
        self, database: Database, settings: Settings, repository: TeamRepository | None = None
    ) -> None:
        self.database = database
        self.settings = settings
        self.repository = repository or TeamRepository()

    async def create(self, user: Principal, name: str) -> dict[str, Any]:
        normalized = " ".join(name.split())
        if not normalized:
            raise BadRequest("Team name is required")
        async with self.database.user_tx(user.claims) as conn:
            if not await self.repository.profile_exists(conn, user.user_id):
                raise NotFound("User profile does not exist")
            await elevate(conn)
            team = await self.repository.create_team(conn, normalized)
            roles = await self.repository.ensure_default_roles(conn, team["id"])
            await self.repository.add_membership(conn, team["id"], user.user_id, "lead")
            await self.repository.assign_role(conn, user.user_id, roles["leader"], user.user_id)
            await audit(
                conn,
                team_id=team["id"],
                actor=user.user_id,
                agent="user",
                action="team.create",
                object_type="team",
                object_id=team["id"],
                allowed=True,
            )
        return {
            "team": {"id": team["id"], "name": team["name"], "tier": team["tier"], "role": "lead"},
            "roles": ["leader", "member"],
        }

    async def list_teams(self, user: Principal) -> dict[str, Any]:
        async with self.database.user_tx(user.claims) as conn:
            return {"items": await self.repository.list_teams(conn, user.user_id)}

    async def members(self, user: Principal, team_id: UUID) -> dict[str, Any]:
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_member(conn, team_id, user.user_id)
            return {"items": await self.repository.list_members(conn, team_id)}

    async def create_invite(self, user: Principal, team_id: UUID, body: InviteIn) -> dict[str, Any]:
        token = secrets.token_urlsafe(24)
        expires = datetime.now(UTC) + timedelta(hours=body.expires_in_hours)
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_leader(conn, team_id, user.user_id)
            await elevate(conn)
            await conn.execute(
                """insert into public.invites (team_id, token_hash, created_by, expires_at)
                   values ($1, $2, $3, $4)""",
                team_id,
                hashlib.sha256(token.encode()).hexdigest(),
                user.user_id,
                expires,
            )
        return {"invite_token": token, "expires_at": expires}

    async def accept_invite(self, user: Principal, token: str) -> dict[str, Any]:
        digest = hashlib.sha256(token.encode()).hexdigest()
        async with self.database.service_tx() as conn:
            invite = cast(
                asyncpg.Record | None,
                await conn.fetchrow(
                    "select * from public.invites where token_hash = $1 for update",
                    digest,
                ),
            )
            if invite is None or invite["used_at"] is not None or invite["expires_at"] < datetime.now(UTC):
                raise NotFound("Invitation is invalid or expired")
            await conn.execute("select 1 from public.teams where id = $1 for update", invite["team_id"])
            count = cast(
                int,
                await conn.fetchval(
                    "select count(*) from public.memberships where team_id = $1",
                    invite["team_id"],
                ),
            )
            if count >= MAX_MEMBERS:
                raise Conflict(f"Team already has {MAX_MEMBERS} members")
            roles = await self.repository.ensure_default_roles(conn, invite["team_id"])
            row = await conn.fetchrow(
                """insert into public.memberships (team_id, user_id, role)
                   values ($1, $2, 'member') on conflict (team_id, user_id) do nothing returning id""",
                invite["team_id"],
                user.user_id,
            )
            if row is None:
                raise Conflict("Already a team member")
            await self.repository.assign_role(conn, user.user_id, roles["member"], user.user_id)
            await conn.execute(
                "update public.invites set used_by = $1, used_at = now() where id = $2",
                user.user_id,
                invite["id"],
            )
            await audit(
                conn,
                team_id=invite["team_id"],
                actor=user.user_id,
                agent="user",
                action="team.join",
                object_type="team",
                object_id=invite["team_id"],
                allowed=True,
            )
        return {"membership": {"team_id": invite["team_id"], "role": "member"}}

    async def update(self, user: Principal, team_id: UUID, body: TeamUpdateIn) -> dict[str, Any]:
        if body.name is None:
            raise BadRequest("No team changes provided")
        name = " ".join(body.name.split())
        if not name:
            raise BadRequest("Team name is required")
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_leader(conn, team_id, user.user_id)
            await elevate(conn)
            row = await conn.fetchrow(
                "update public.teams set name = $2 where id = $1 returning id, name, tier", team_id, name
            )
            if row is None:
                raise NotFound("Team not found")
        return {"team": dict(row)}

    async def remove_member(self, user: Principal, team_id: UUID, target_id: UUID) -> None:
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_leader(conn, team_id, user.user_id)
            target_role = await conn.fetchval(
                "select role from public.memberships where team_id = $1 and user_id = $2", team_id, target_id
            )
            if target_role is None:
                raise NotFound("Member not found")
            if target_role == "lead":
                leaders = cast(
                    int,
                    await conn.fetchval(
                        "select count(*) from public.memberships where team_id = $1 and role = 'lead'",
                        team_id,
                    ),
                )
                if leaders <= 1:
                    raise Conflict("Cannot remove the last team leader")
            await elevate(conn)
            await conn.execute(
                """delete from public.user_roles ur using public.roles r
                   where ur.role_id = r.id and ur.user_id = $1 and r.team_id = $2""",
                target_id,
                team_id,
            )
            await conn.execute(
                "delete from public.memberships where team_id = $1 and user_id = $2", team_id, target_id
            )

    async def assign_role(
        self, user: Principal, team_id: UUID, target_id: UUID, role_id: int
    ) -> dict[str, Any]:
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_leader(conn, team_id, user.user_id)
            target = await conn.fetchval(
                "select role from public.memberships where team_id = $1 and user_id = $2", team_id, target_id
            )
            if target is None:
                raise NotFound("Member not found")
            role = await conn.fetchrow(
                "select id, slug, name, is_system from public.roles where id = $1 and team_id = $2",
                role_id,
                team_id,
            )
            if role is None:
                raise NotFound("Role not found in this team")
            role = cast(asyncpg.Record, role)
            await elevate(conn)
            await conn.execute(
                """delete from public.user_roles ur using public.roles r
                   where ur.role_id = r.id and ur.user_id = $1 and r.team_id = $2""",
                target_id,
                team_id,
            )
            await self.repository.assign_role(conn, target_id, role_id, user.user_id)
            if role["slug"] == "leader":
                await conn.execute(
                    "update public.memberships set role = 'lead' where team_id = $1 and user_id = $2",
                    team_id,
                    target_id,
                )
            elif role["slug"] == "member":
                await conn.execute(
                    "update public.memberships set role = 'member' where team_id = $1 and user_id = $2",
                    team_id,
                    target_id,
                )
            return {"user_id": target_id, "role": dict(role)}

    async def list_roles(self, user: Principal, team_id: UUID) -> dict[str, Any]:
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_member(conn, team_id, user.user_id)
            await elevate(conn)
            rows = await conn.fetch(
                """select r.id, r.name, r.slug, r.description, r.is_system,
                coalesce(array_agg(p.slug order by p.slug) filter (where p.id is not null), '{}') permissions
                from public.roles r left join public.role_permissions rp on rp.role_id = r.id
                left join public.permissions p on p.id = rp.permission_id where r.team_id = $1
                group by r.id order by r.is_system desc, r.name""",
                team_id,
            )
        return {"items": [dict(row) for row in rows]}

    async def create_role(self, user: Principal, team_id: UUID, body: RoleIn) -> dict[str, Any]:
        await self._require_permission(user, team_id, "role.manage")
        permission_slugs = await self._validate_permissions(user, team_id, body.permission_slugs)
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_leader(conn, team_id, user.user_id)
            await elevate(conn)
            try:
                row = await conn.fetchrow(
                    """insert into public.roles (team_id, name, slug, description)
                    values ($1,$2,$3,$4) returning id, name, slug, description, is_system""",
                    team_id,
                    body.name.strip(),
                    body.slug,
                    body.description,
                )
            except asyncpg.UniqueViolationError as exc:
                raise Conflict("Role name or slug is already used in this team") from exc
            if row is None:
                raise RuntimeError("Role creation returned no row")
            await self._replace_permissions(conn, row["id"], permission_slugs)
        return {"role": {**dict(row), "permissions": permission_slugs}}

    async def update_role(
        self, user: Principal, team_id: UUID, role_id: int, body: RoleUpdateIn
    ) -> dict[str, Any]:
        await self._require_permission(user, team_id, "role.manage")
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_leader(conn, team_id, user.user_id)
            role = cast(
                asyncpg.Record | None,
                await conn.fetchrow(
                    "select * from public.roles where id = $1 and team_id = $2",
                    role_id,
                    team_id,
                ),
            )
            if role is None:
                raise NotFound("Role not found in this team")
            if role["is_system"]:
                raise Conflict("Built-in roles cannot be changed")
            permission_slugs = body.permission_slugs
            if permission_slugs is not None:
                permission_slugs = await self._validate_permissions(user, team_id, permission_slugs)
            await elevate(conn)
            updated = await conn.fetchrow(
                """update public.roles set name = coalesce($3,name), description = coalesce($4,description)
                where id = $1 and team_id = $2 returning id, name, slug, description, is_system""",
                role_id,
                team_id,
                body.name.strip() if body.name else None,
                body.description,
            )
            if updated is None:
                raise RuntimeError("Role update returned no row")
            if permission_slugs is not None:
                await self._replace_permissions(conn, role_id, permission_slugs)
        return {"role": {**dict(updated), "permissions": permission_slugs}}

    async def delete_role(self, user: Principal, team_id: UUID, role_id: int) -> None:
        await self._require_permission(user, team_id, "role.manage")
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_leader(conn, team_id, user.user_id)
            role = cast(
                asyncpg.Record | None,
                await conn.fetchrow(
                    "select is_system from public.roles where id = $1 and team_id = $2",
                    role_id,
                    team_id,
                ),
            )
            if role is None:
                raise NotFound("Role not found in this team")
            if role["is_system"]:
                raise Conflict("Built-in roles cannot be deleted")
            assigned = await conn.fetchval(
                "select exists(select 1 from public.user_roles where role_id = $1)", role_id
            )
            if assigned:
                raise Conflict("Role masih dipakai members")
            await elevate(conn)
            await conn.execute("delete from public.roles where id = $1 and team_id = $2", role_id, team_id)

    async def _require_permission(self, user: Principal, team_id: UUID, permission: str) -> None:
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_member(conn, team_id, user.user_id)
            await elevate(conn)
            if not await self.repository.has_permission(conn, team_id, user.user_id, permission):
                raise PolicyDenied("You do not have permission for this operation")

    async def _validate_permissions(self, user: Principal, team_id: UUID, slugs: list[str]) -> list[str]:
        requested = sorted(set(slugs))
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_member(conn, team_id, user.user_id)
            await elevate(conn)
            rows = await conn.fetch(
                "select slug from public.permissions where slug = any($1::text[])", requested
            )
            valid = {row["slug"] for row in rows}
            if valid != set(requested):
                raise BadRequest("Unknown permission")
            allowed = await conn.fetch(
                """select distinct p.slug
                   from public.user_roles ur
                   join public.roles r on r.id = ur.role_id and r.team_id = $1
                   join public.role_permissions rp on rp.role_id = r.id
                   join public.permissions p on p.id = rp.permission_id
                   where ur.user_id = $2""",
                team_id,
                user.user_id,
            )
            if not set(requested).issubset({row["slug"] for row in allowed}):
                raise PolicyDenied("You cannot delegate permissions you do not have")
        return requested

    async def _replace_permissions(self, conn: asyncpg.Connection, role_id: int, slugs: list[str]) -> None:
        await conn.execute("delete from public.role_permissions where role_id = $1", role_id)
        await conn.execute(
            """insert into public.role_permissions (role_id, permission_id)
            select $1, id from public.permissions where slug = any($2::text[])""",
            role_id,
            slugs,
        )
