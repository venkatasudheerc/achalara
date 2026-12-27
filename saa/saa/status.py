"""What the engine's login can and cannot do, said plainly.

The one check that matters most: the login can read nothing in ``public`` or
``perf``, where client data lives. ``python -m saa status`` fails when it can.
"""
from dataclasses import dataclass, field
from typing import List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection

from saa.base import SCHEMA

# Where client data lives. The engine must never read a table here.
CLIENT_SCHEMAS = ("public", "perf")
# The start of the comment on every md view made for the engine (md's migration
# d4a7c2e9f1b3). Anything else in md, such as its list of securities, which
# holds symbols clients own, must stay out of reach.
ENGINE_MARK = "For the portfolio engine"


@dataclass
class Status:
    login: str
    owns_saa: bool
    can_create_in_saa: bool
    migration: Optional[str]
    readable_client_tables: List[str] = field(default_factory=list)
    engine_views: List[str] = field(default_factory=list)
    readable_md_other: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (
            self.owns_saa
            and self.can_create_in_saa
            and not self.readable_client_tables
            and not self.readable_md_other
        )

    def lines(self) -> List[str]:
        out = [f"Signed in as {self.login}."]
        if not self.owns_saa:
            out.append("The saa schema is missing or not owned by this login: run create-saa-login.")
        elif not self.can_create_in_saa:
            out.append("This login cannot create tables in saa.")
        else:
            out.append("Owns the saa schema.")
        out.append(
            f"Migrations at {self.migration}." if self.migration else "No migrations applied yet."
        )
        if self.readable_client_tables:
            out.append(
                f"REFUSED: it can read {len(self.readable_client_tables)} client table(s): "
                + ", ".join(self.readable_client_tables[:5])
            )
        else:
            out.append("Reads nothing in public or perf.")
        if self.readable_md_other:
            out.append(
                f"REFUSED: it can read {len(self.readable_md_other)} market data table(s) not made "
                "for it: " + ", ".join(self.readable_md_other[:5])
            )
        if self.engine_views:
            out.append("Market data: reads " + ", ".join(self.engine_views) + ".")
        else:
            out.append("Market data: no views readable yet.")
        return out


def check(conn: Connection) -> Status:
    login = conn.execute(text("select current_user")).scalar_one()
    owner = conn.execute(
        text("select pg_get_userbyid(nspowner) from pg_namespace where nspname = :s"),
        {"s": SCHEMA},
    ).scalar()
    can_create = bool(owner) and conn.execute(
        text("select has_schema_privilege(:s, 'CREATE')"), {"s": SCHEMA}
    ).scalar_one()
    readable = conn.execute(
        text(
            """
            select n.nspname || '.' || c.relname
            from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = any(:schemas) and c.relkind in ('r', 'v', 'm', 'p')
              and has_schema_privilege(n.oid, 'USAGE')
              and has_table_privilege(c.oid, 'SELECT')
            order by 1
            """
        ),
        {"schemas": list(CLIENT_SCHEMAS)},
    ).scalars().all()
    md = conn.execute(
        text(
            """
            select n.nspname || '.' || c.relname,
                   coalesce(obj_description(c.oid, 'pg_class'), '') like :mark || '%'
            from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'md' and c.relkind in ('r', 'v', 'm', 'p')
              and has_schema_privilege(n.oid, 'USAGE')
              and has_table_privilege(c.oid, 'SELECT')
            order by 1
            """
        ),
        {"mark": ENGINE_MARK},
    ).all()
    migration = None
    if owner:
        exists = conn.execute(text("select to_regclass('saa.alembic_version')")).scalar()
        if exists:
            migration = conn.execute(text("select version_num from saa.alembic_version")).scalar()
    return Status(
        login=login,
        owns_saa=owner == login,
        can_create_in_saa=bool(can_create),
        migration=migration,
        readable_client_tables=list(readable),
        engine_views=[name for name, marked in md if marked],
        readable_md_other=[name for name, marked in md if not marked],
    )
