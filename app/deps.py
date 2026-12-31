"""FastAPI dependencies: session, admin auth, station auth."""

import uuid

from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.database import get_session
from app.core.config import settings
from app.models.base import utcnow
from app.models.team import Station

__all__ = ["get_session", "require_admin", "require_station"]


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Not authenticated")
    return authorization[len("Bearer ") :]


async def require_admin(
    authorization: str | None = Header(default=None),
) -> None:
    token = _bearer(authorization)
    if not security.read_admin_token(token):
        raise HTTPException(status_code=401, detail="Admin authentication required")


async def require_station(
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> Station:
    token = _bearer(authorization)
    payload = security.read_station_token(token)
    if payload is None:
        raise HTTPException(status_code=401, detail="Station authentication required")
    try:
        station_id = uuid.UUID(payload["station_id"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid station token") from None
    station = await session.get(Station, station_id)
    if station is None or station.session_epoch != payload.get("epoch"):
        # Epoch mismatch = signed out at changeover (PRD §3.3).
        raise HTTPException(status_code=401, detail="Station session expired; sign in again")
    station.last_seen_at = utcnow()
    await session.commit()
    return station
