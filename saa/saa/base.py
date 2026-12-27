"""The engine's tables: all in the ``saa`` schema, in metadata of their own."""
from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

SCHEMA = "saa"


class SaaModel(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)
