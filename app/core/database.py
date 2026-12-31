"""Async SQLAlchemy engine/session handling.

PostgreSQL (Render) is the production database per the final PRD.
SQLite is supported for local development and tests via ``DATABASE_URL``.
A ``postgres://`` URL is normalised to the asyncpg dialect.
"""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings


def _normalise(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    return url


connect_args: dict = {}
if _normalise(settings.database_url).startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_async_engine(
    _normalise(settings.database_url), connect_args=connect_args, pool_pre_ping=True
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_db(target_engine=None) -> None:
    """Create tables if they do not exist.

    NOTE (long-term): this is the event-build bootstrap. Before any
    post-freeze schema change, introduce Alembic migrations and stop
    relying on create_all.
    """
    from app.models import Base  # local import: models register on Base

    async with (target_engine or engine).begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_session():
    async with SessionLocal() as session:
        yield session
