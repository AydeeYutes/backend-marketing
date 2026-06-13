"""WebSocket endpoint — one connection per user.

Phase 1 scope: authenticate the handshake (JWT) and hold the connection open,
fanning out messages published to the user's Redis channel. Workers don't publish
events until Phase 2 — but the transport + auth are real now so the frontend can
connect.
"""

from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from src.core.auth import verify_token
from src.core.errors import UnauthorizedError
from src.core.logging import get_logger
from src.core.redis import redis_client

router = APIRouter(tags=["ws"])

logger = get_logger(__name__)


def _user_channel(clerk_user_id: str) -> str:
    return f"ws:user:{clerk_user_id}"


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    # JWT passed in the handshake as ?token=... (browsers can't set headers on WS).
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4401)
        return
    try:
        claims = await verify_token(token)
    except UnauthorizedError:
        await websocket.close(code=4401)
        return

    await websocket.accept()
    channel = _user_channel(claims.sub)
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(channel)
    logger.info("ws_connected", user=claims.sub)

    try:
        async for message in pubsub.listen():
            if message.get("type") == "message":
                await websocket.send_text(message["data"])
    except WebSocketDisconnect:
        logger.info("ws_disconnected", user=claims.sub)
    finally:
        await pubsub.unsubscribe(channel)
        await pubsub.close()
