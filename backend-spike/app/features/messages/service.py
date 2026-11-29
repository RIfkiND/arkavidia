from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import WebSocket
from fastapi.websockets import WebSocketDisconnect

from app.config import Database, Settings, elevate
from app.errors import AppError, BadRequest, Unauthorized
from app.features.auth.jwt import Principal
from app.features.common import decode_cursor, encode_cursor, enqueue
from app.features.messages.repository import MessageRepository

Room = Literal["team", "private"]


@dataclass(frozen=True, slots=True)
class SocketPeer:
    websocket: WebSocket
    user_id: UUID
    room: Room


class MessageHub:
    def __init__(self) -> None:
        self._peers: dict[UUID, set[SocketPeer]] = {}

    async def connect(self, team_id: UUID, peer: SocketPeer) -> None:
        self._peers.setdefault(team_id, set()).add(peer)

    async def disconnect(self, team_id: UUID, peer: SocketPeer) -> None:
        peers = self._peers.get(team_id)
        if peers is None:
            return
        peers.discard(peer)
        if not peers:
            self._peers.pop(team_id, None)

    async def broadcast(self, team_id: UUID, message: dict) -> None:
        peers = tuple(self._peers.get(team_id, ()))
        failed: list[SocketPeer] = []
        for peer in peers:
            if message["room"] == "team":
                should_send = peer.room == "team"
            else:
                should_send = peer.room == "private" and peer.user_id == message["author_id"]
            if not should_send:
                continue
            try:
                await peer.websocket.send_json({"type": "message", "message": message})
            except (RuntimeError, WebSocketDisconnect):
                failed.append(peer)
        for peer in failed:
            await self.disconnect(team_id, peer)


class MessageService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        hub: MessageHub,
        repository: MessageRepository | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.hub = hub
        self.repository = repository or MessageRepository()

    async def send(
        self,
        *,
        team_id: UUID,
        user: Principal,
        room: Room,
        body: str,
        client_msg_id: str,
    ) -> tuple[dict, bool]:
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_member(conn, team_id)
            message, duplicate = await self.repository.insert(
                conn,
                team_id=team_id,
                user_id=user.user_id,
                room=room,
                body=body,
                client_msg_id=client_msg_id,
            )
            if not duplicate and room == "team":
                await elevate(conn)
                pending = await self.repository.pending_team_messages(conn, team_id)
                delay = (
                    0
                    if pending >= self.settings.extract_batch_size
                    else self.settings.extract_idle_seconds
                )
                await enqueue(
                    conn,
                    "extract_batch",
                    {"team_id": str(team_id)},
                    key=f"extract:{team_id}",
                    run_after=datetime.now(UTC) + timedelta(seconds=delay),
                    debounce=True,
                )
        return message, duplicate

    async def list_messages(
        self,
        *,
        team_id: UUID,
        user: Principal,
        room: Room,
        cursor: str | None,
        limit: int,
    ) -> dict:
        parsed_cursor = decode_cursor(cursor)
        async with self.database.user_tx(user.claims) as conn:
            await self.repository.require_member(conn, team_id)
            rows = await self.repository.list(
                conn,
                team_id=team_id,
                room=room,
                cursor=parsed_cursor,
                limit=limit,
            )
        items = rows[:limit]
        next_cursor = None
        if len(rows) > limit:
            last = items[-1]
            next_cursor = encode_cursor(last["created_at"], last["id"])
        return {"items": items, "next_cursor": next_cursor}

    async def authenticate_socket(self, websocket: WebSocket) -> Principal:
        authorization = websocket.headers.get("authorization")
        if not authorization:
            token = websocket.query_params.get("access_token")
            authorization = f"Bearer {token}" if token else None
        if not authorization or not authorization.lower().startswith("bearer "):
            raise Unauthorized("WebSocket membutuhkan Authorization: Bearer <token>")
        try:
            claims = websocket.app.state.verifier.verify(authorization.split(" ", 1)[1].strip())
            return Principal(UUID(claims["sub"]), claims)
        except (KeyError, ValueError) as exc:
            raise Unauthorized("Token WebSocket tidak valid") from exc

    async def run_socket(self, websocket: WebSocket, team_id: UUID, room: Room) -> None:
        await websocket.accept()
        peer: SocketPeer | None = None
        try:
            try:
                user = await self.authenticate_socket(websocket)
                async with self.database.user_tx(user.claims) as conn:
                    await self.repository.require_member(conn, team_id)
            except AppError as exc:
                await websocket.send_json({"type": "error", "detail": exc.detail})
                await websocket.close(code=1008)
                return
            except Exception:
                await websocket.send_json({"type": "error", "detail": "Koneksi tidak dapat diautentikasi"})
                await websocket.close(code=1011)
                return

            peer = SocketPeer(websocket, user.user_id, room)
            await self.hub.connect(team_id, peer)
            await websocket.send_json({"type": "ready", "team_id": str(team_id), "room": room})

            while True:
                payload = await websocket.receive_json()
                if not isinstance(payload, dict):
                    raise BadRequest("Payload pesan harus berupa object JSON")
                body = payload.get("body")
                client_msg_id = payload.get("client_msg_id")
                if not isinstance(body, str) or not 1 <= len(body) <= 8000:
                    raise BadRequest("body harus berisi 1 sampai 8000 karakter")
                if not isinstance(client_msg_id, str) or not 1 <= len(client_msg_id) <= 100:
                    raise BadRequest("client_msg_id harus berisi 1 sampai 100 karakter")
                message, duplicate = await self.send(
                    team_id=team_id,
                    user=user,
                    room=room,
                    body=body,
                    client_msg_id=client_msg_id,
                )
                if duplicate:
                    await websocket.send_json({"type": "ack", "message": message, "duplicate": True})
                else:
                    await self.hub.broadcast(team_id, message)
        except WebSocketDisconnect:
            return
        except AppError as exc:
            await websocket.send_json({"type": "error", "detail": exc.detail})
        except Exception:
            await websocket.send_json({"type": "error", "detail": "Pesan tidak dapat diproses"})
        finally:
            if peer is not None:
                await self.hub.disconnect(team_id, peer)
