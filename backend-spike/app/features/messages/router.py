from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, WebSocket, status
from pydantic import BaseModel, Field

from app.features.auth import CurrentUser
from app.features.messages.service import MessageService

router = APIRouter(prefix="/v1/teams/{team_id}/messages", tags=["rooms"])

class MessageIn(BaseModel):
    room: Literal["team", "private"]
    body: str = Field(min_length=1, max_length=8000)
    client_msg_id: str = Field(min_length=1, max_length=100)


def _service(request: Request) -> MessageService:
    return MessageService(request.app.state.db, request.app.state.settings, request.app.state.message_hub)


ServiceDep = Annotated[MessageService, Depends(_service)]


@router.post("", status_code=status.HTTP_201_CREATED)
async def send_message(
    team_id: UUID,
    body: MessageIn,
    user: CurrentUser,
    service: ServiceDep,
    response: Response,
) -> dict:
    message, duplicate = await service.send(
        team_id=team_id,
        user=user,
        room=body.room,
        body=body.body,
        client_msg_id=body.client_msg_id,
    )
    if duplicate:
        response.status_code = status.HTTP_200_OK
    if not duplicate:
        await service.hub.broadcast(team_id, message)
    return {"message": message, "duplicate": duplicate}


@router.get("")
async def list_messages(
    team_id: UUID,
    user: CurrentUser,
    service: ServiceDep,
    room: Literal["team", "private"] = "team",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> dict:
    return await service.list_messages(team_id=team_id, user=user, room=room, cursor=cursor, limit=limit)


@router.websocket("/ws")
async def messages_socket(
    websocket: WebSocket,
    team_id: UUID,
    room: Literal["team", "private"] = "team",
) -> None:
    service = MessageService(
        websocket.app.state.db,
        websocket.app.state.settings,
        websocket.app.state.message_hub,
    )
    await service.run_socket(websocket, team_id, room)
