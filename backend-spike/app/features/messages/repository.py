from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from app.errors import NotFound


class MessageRepository:
    async def require_member(self, conn: asyncpg.Connection, team_id: UUID) -> None:
        if not await conn.fetchval("select public.is_member($1)", team_id):
            raise NotFound("Tim tidak ditemukan")

    async def insert(
        self,
        conn: asyncpg.Connection,
        *,
        team_id: UUID,
        user_id: UUID,
        room: str,
        body: str,
        client_msg_id: str,
    ) -> tuple[dict[str, Any], bool]:
        row = await conn.fetchrow(
            """insert into public.messages (team_id, room, author_id, body, client_msg_id)
               values ($1, $2, $3, $4, $5)
               on conflict (author_id, client_msg_id) do nothing returning *""",
            team_id,
            room,
            user_id,
            body,
            client_msg_id,
        )
        if row is not None:
            return self.to_message(row), False

        duplicate = await conn.fetchrow(
            "select * from public.messages where author_id = $1 and client_msg_id = $2",
            user_id,
            client_msg_id,
        )
        if duplicate is None:
            raise RuntimeError("Pesan tidak dapat dibaca setelah konflik idempotensi")
        return self.to_message(duplicate), True

    async def pending_team_messages(self, conn: asyncpg.Connection, team_id: UUID) -> int:
        pending: int | None = await conn.fetchval(
            """select count(*) from public.messages m
               left join public.extraction_cursors c on c.team_id = m.team_id
               where m.team_id = $1 and m.room = 'team'
                 and (c.team_id is null
                      or (m.created_at, m.id) > (c.last_created_at, c.last_message_id))""",
            team_id,
        )
        return pending or 0

    async def list(
        self,
        conn: asyncpg.Connection,
        *,
        team_id: UUID,
        room: str,
        cursor: tuple[datetime, UUID] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """select * from public.messages where team_id = $1 and room = $2
               and ($3::timestamptz is null or (created_at, id) < ($3, $4::uuid))
               order by created_at desc, id desc limit $5""",
            team_id,
            room,
            cursor[0] if cursor else None,
            cursor[1] if cursor else None,
            limit + 1,
        )
        return [self.to_message(row) for row in rows]

    @staticmethod
    def to_message(row: asyncpg.Record | dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["id"],
            "team_id": row["team_id"],
            "room": row["room"],
            "author_id": row["author_id"],
            "body": row["body"],
            "client_msg_id": row["client_msg_id"],
            "created_at": row["created_at"],
        }
