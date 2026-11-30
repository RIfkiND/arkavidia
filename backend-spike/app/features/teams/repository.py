from __future__ import annotations

from typing import Any, cast
from uuid import UUID

import asyncpg


class TeamRepository:
    async def profile_exists(self, conn: asyncpg.Connection, user_id: UUID) -> bool:
        return bool(await conn.fetchval("select exists(select 1 from public.users where id = $1)", user_id))

    async def create_team(self, conn: asyncpg.Connection, name: str) -> asyncpg.Record:
        row = await conn.fetchrow("insert into public.teams (name) values ($1) returning *", name)
        if row is None:
            raise RuntimeError("Team creation returned no row")
        return row

    async def ensure_default_roles(self, conn: asyncpg.Connection, team_id: UUID) -> dict[str, int]:
        rows: dict[str, int] = {}
        for name, slug, description in (
            ("Leader", "leader", "Team leader with full team permissions"),
            ("Member", "member", "Standard team member"),
        ):
            role_id = cast(
                int,
                await conn.fetchval(
                    """insert into public.roles (team_id, name, slug, description, is_system)
                   values ($1, $2, $3, $4, true)
                   on conflict (team_id, slug) do update set name = excluded.name
                   returning id""",
                    team_id,
                    name,
                    slug,
                    description,
                ),
            )
            rows[slug] = role_id

        permissions = await conn.fetch("select id, slug from public.permissions")
        permission_ids = {row["slug"]: row["id"] for row in permissions}
        leader_slugs = set(permission_ids)
        member_slugs = {"team.read", "member.read"}
        for slug, role_id in rows.items():
            allowed = leader_slugs if slug == "leader" else member_slugs
            for permission_slug in allowed:
                permission_id = permission_ids.get(permission_slug)
                if permission_id is not None:
                    await conn.execute(
                        """insert into public.role_permissions (role_id, permission_id)
                           values ($1, $2) on conflict do nothing""",
                        role_id,
                        permission_id,
                    )
        return rows

    async def add_membership(self, conn: asyncpg.Connection, team_id: UUID, user_id: UUID, role: str) -> None:
        await conn.execute(
            """insert into public.memberships (team_id, user_id, role)
               values ($1, $2, $3) on conflict (team_id, user_id) do nothing""",
            team_id,
            user_id,
            role,
        )

    async def assign_role(
        self, conn: asyncpg.Connection, user_id: UUID, role_id: int, assigned_by: UUID
    ) -> None:
        await conn.execute(
            """insert into public.user_roles (user_id, role_id, assigned_by)
               values ($1, $2, $3)
               on conflict (user_id, role_id) do update set assigned_by = excluded.assigned_by,
                                                            assigned_at = now()""",
            user_id,
            role_id,
            assigned_by,
        )

    async def list_teams(self, conn: asyncpg.Connection, user_id: UUID) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """select t.id, t.name, t.tier, m.role
               from public.teams t join public.memberships m
                 on m.team_id = t.id and m.user_id = $1
               order by t.created_at""",
            user_id,
        )
        return [dict(row) for row in rows]

    async def require_member(self, conn: asyncpg.Connection, team_id: UUID, user_id: UUID) -> None:
        exists = await conn.fetchval(
            "select exists(select 1 from public.memberships where team_id = $1 and user_id = $2)",
            team_id,
            user_id,
        )
        if not exists:
            from app.errors import NotFound

            raise NotFound("Team not found")

    async def require_leader(self, conn: asyncpg.Connection, team_id: UUID, user_id: UUID) -> None:
        role = await conn.fetchval(
            "select role from public.memberships where team_id = $1 and user_id = $2",
            team_id,
            user_id,
        )
        if role is None:
            from app.errors import NotFound

            raise NotFound("Team not found")
        if role != "lead":
            from app.errors import PolicyDenied

            raise PolicyDenied("Only the team leader can perform this action")

    async def has_permission(
        self, conn: asyncpg.Connection, team_id: UUID, user_id: UUID, permission: str
    ) -> bool:
        return bool(
            await conn.fetchval(
                """select exists(
                     select 1 from public.user_roles ur
                     join public.roles r on r.id = ur.role_id and r.team_id = $1
                     join public.role_permissions rp on rp.role_id = r.id
                     join public.permissions p on p.id = rp.permission_id and p.slug = $3
                     where ur.user_id = $2 and (ur.expires_at is null or ur.expires_at > now())""",
                team_id,
                user_id,
                permission,
            )
        )

    async def list_members(self, conn: asyncpg.Connection, team_id: UUID) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """select u.id, u.display_name, m.role, m.joined_at,
                      coalesce(
                        array_agg(r.slug order by r.slug) filter (where r.id is not null), '{}'
                      ) as roles
               from public.memberships m join public.users u on u.id = m.user_id
               left join public.user_roles ur on ur.user_id = m.user_id
               left join public.roles r on r.id = ur.role_id and r.team_id = m.team_id
               where m.team_id = $1
               group by u.id, u.display_name, m.role, m.joined_at
               order by m.joined_at""",
            team_id,
        )
        return [dict(row) for row in rows]
