import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from fastapi import APIRouter, Depends, Form, Response
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_session
from app.jwt import mint_mcp_token
from app.models import McpToken

router = APIRouter(tags=["sessions"])

ACCESS_TOKEN_TTL = 3600
REFRESH_TOKEN_TTL = timedelta(days=60)
ROTATION_GRACE = timedelta(seconds=60)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _oauth_error(error: str, description: str | None = None) -> JSONResponse:
    content = {"error": error}
    if description:
        content["error_description"] = description
    return JSONResponse(status_code=400, content=content, headers={"Cache-Control": "no-store"})


def _token_response(access_token: str, refresh_token: str | None) -> JSONResponse:
    content = {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_TTL,
    }
    if refresh_token:
        content["refresh_token"] = refresh_token
    return JSONResponse(content=content, headers={"Cache-Control": "no-store"})


async def issue_session(
    session: AsyncSession, clerk_user_id: str, label: str, client_id: str | None = None
) -> JSONResponse:
    now = datetime.now(timezone.utc)
    jti = str(uuid.uuid4())
    refresh_token = secrets.token_urlsafe(32)
    session.add(
        McpToken(
            clerkUserId=clerk_user_id,
            label=label,
            jti=jti,
            clientId=client_id,
            refreshTokenHash=_hash(refresh_token),
            refreshRotatedAt=now,
            refreshExpiresAt=now + REFRESH_TOKEN_TTL,
        )
    )
    await session.commit()
    return _token_response(mint_mcp_token(clerk_user_id, jti, ACCESS_TOKEN_TTL), refresh_token)


async def refresh_token_grant(
    session: AsyncSession, refresh_token: str | None, client_id: str | None = None
) -> JSONResponse:
    if not refresh_token:
        return _oauth_error("invalid_request", "refresh_token required")
    presented = _hash(refresh_token)
    now = datetime.now(timezone.utc)

    token = await session.scalar(
        select(McpToken).where(McpToken.refreshTokenHash == presented).with_for_update()
    )
    if token and client_id and token.clientId and token.clientId != client_id:
        return _oauth_error("invalid_grant", "Refresh token was issued to another client")
    if token:
        if token.revokedAt or not token.refreshExpiresAt or _utc(token.refreshExpiresAt) < now:
            return _oauth_error("invalid_grant", "Session expired or revoked")
        new_refresh = secrets.token_urlsafe(32)
        token.prevRefreshTokenHash = presented
        token.refreshTokenHash = _hash(new_refresh)
        token.refreshRotatedAt = now
        token.refreshExpiresAt = now + REFRESH_TOKEN_TTL
        await session.commit()
        return _token_response(mint_mcp_token(token.clerkUserId, token.jti, ACCESS_TOKEN_TTL), new_refresh)

    token = await session.scalar(
        select(McpToken).where(McpToken.prevRefreshTokenHash == presented).with_for_update()
    )
    if not token or token.revokedAt:
        return _oauth_error("invalid_grant", "Unknown refresh token")
    if token.refreshRotatedAt and now - _utc(token.refreshRotatedAt) <= ROTATION_GRACE:
        return _token_response(mint_mcp_token(token.clerkUserId, token.jti, ACCESS_TOKEN_TTL), None)

    token.revokedAt = now
    await session.commit()
    return _oauth_error("invalid_grant", "Refresh token reuse detected — session revoked")


def _jti_of(access_token: str) -> str | None:
    try:
        public_key = load_pem_private_key(
            settings.CONTINUUM_BACKEND_JWT_PRIVATE_KEY.encode(), password=None
        ).public_key()
        claims = jwt.decode(
            access_token,
            public_key,
            algorithms=[settings.CONTINUUM_BACKEND_JWT_ALGORITHM],
            audience="continuum-core",
            options={"verify_exp": False},
        )
    except (jwt.PyJWTError, ValueError, TypeError):
        return None
    return claims.get("jti")


@router.post("/oauth/revoke")
async def revoke(token: str = Form(), session: AsyncSession = Depends(get_session)):
    presented = _hash(token)
    conditions = [McpToken.refreshTokenHash == presented, McpToken.prevRefreshTokenHash == presented]
    jti = _jti_of(token)
    if jti:
        conditions.append(McpToken.jti == jti)
    for row in (await session.scalars(select(McpToken).where(or_(*conditions)))).all():
        row.revokedAt = row.revokedAt or datetime.now(timezone.utc)
    await session.commit()
    return Response(status_code=200, headers={"Cache-Control": "no-store"})
