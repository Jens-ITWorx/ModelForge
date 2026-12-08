from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Annotated

import redis
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from modelforge_api.services.operator_password import (
    SESSION_SECONDS,
    issue_session,
    verify_password,
)
from modelforge_api.settings import Settings, get_settings

router = APIRouter(prefix="/api/v1/operator", tags=["operator"])
# One atomic operation across all API processes; keys expire even for failed attempts.
_RATE_SCRIPT = """
local global = redis.call('INCR', KEYS[1])
if global == 1 then redis.call('EXPIRE', KEYS[1], 60) end
if global > 30 then return 0 end
local peer = redis.call('INCR', KEYS[2])
if peer == 1 then redis.call('EXPIRE', KEYS[2], 60) end
if peer > 5 then return 0 end
return 1
"""


def limit_login(request: Request, settings: Settings) -> None:
    # Use only the direct socket peer. Forwarded headers do not identify trusted clients.
    peer = request.client.host if request.client else "unknown"
    peer_digest = hashlib.sha256(peer.encode()).hexdigest()
    try:
        with redis.Redis.from_url(
            settings.redis_url, socket_connect_timeout=2, socket_timeout=2
        ) as client:
            accepted = client.eval(
                _RATE_SCRIPT, 2, "modelforge:login:global", f"modelforge:login:peer:{peer_digest}"
            )
    except (redis.RedisError, OSError, ValueError):
        raise HTTPException(503, "Password login is temporarily unavailable") from None
    if accepted != 1:
        raise HTTPException(429, "Too many login attempts; try again later")


class PasswordLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(min_length=1, max_length=1024)


class PasswordSession(BaseModel):
    access_token: str
    expires_at: datetime
    expires_in: int = SESSION_SECONDS
    token_type: str = "bearer"  # noqa: S105 - protocol token type, not a secret


@router.post("/login", response_model=PasswordSession)
def login(
    payload: PasswordLogin,
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
) -> PasswordSession:
    # The pre-body middleware applies the shared limiter, including malformed requests.
    configured = settings.operator_password_hash
    bootstrap = settings.operator_api_key
    if configured is None or bootstrap is None or len(bootstrap.get_secret_value()) < 32:
        raise HTTPException(503, "Password login is not configured")
    try:
        valid = verify_password(payload.password.get_secret_value(), configured.get_secret_value())
    except (ValueError, UnicodeError):
        raise HTTPException(503, "Password login is not configured") from None
    if not valid:
        raise HTTPException(401, "Invalid password")
    token, expires = issue_session(bootstrap.get_secret_value(), configured.get_secret_value())
    response.headers["Cache-Control"] = "no-store"
    return PasswordSession(access_token=token, expires_at=datetime.fromtimestamp(expires, UTC))
