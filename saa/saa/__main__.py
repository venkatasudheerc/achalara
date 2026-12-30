"""The engine's commands: ``python -m saa <command>``.

  status   what the engine's login can and cannot do (fails if it can read client data)
  migrate  bring the saa schema to the latest migration
"""
import argparse
import sys
from pathlib import Path

from saa import db
from saa.status import check

_HERE = Path(__file__).resolve().parents[1]


def _status() -> int:
    with db.engine().connect() as conn:
        status = check(conn)
    print("\n".join(status.lines()))
    return 0 if status.ok else 1


def _migrate() -> int:
    from alembic import command
    from alembic.config import Config

    config = Config(str(_HERE / "alembic.ini"))
    config.set_main_option("script_location", str(_HERE / "migrations"))
    command.upgrade(config, "head")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m saa", description="The portfolio engine.")
    parser.add_argument("command", choices=["status", "migrate"])
    args = parser.parse_args(argv)
    return {"status": _status, "migrate": _migrate}[args.command]()


if __name__ == "__main__":
    sys.exit(main())
