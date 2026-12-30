"""Connections to the database, always as the engine's own login."""
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from saa.config import settings


def engine(url: str | None = None) -> Engine:
    return create_engine(url or settings.url, pool_pre_ping=True)


def session(url: str | None = None):
    """A session as the engine's own login."""
    from sqlalchemy.orm import Session

    return Session(engine(url))
