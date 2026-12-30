"""Prompts: an agent's instructions, stored in ``saa.prompt``, never in the repository
(the owner's choice while it is public). A change is a new version, approved by a
named person; every call records the version it used."""
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from saa.models import Prompt


class PromptError(ValueError):
    pass


def add(db: Session, name: str, text: str, approved_by: str, note: Optional[str] = None) -> int:
    if not approved_by.strip():
        raise PromptError("A prompt needs the name of the person who approved it")
    if not text.strip():
        raise PromptError("A prompt cannot be empty")
    latest = latest_version(db, name)
    if latest is not None and db.get(Prompt, (name, latest)).text == text:
        raise PromptError(f"Version {latest} of {name} already has this text")
    version = (latest or 0) + 1
    db.add(Prompt(name=name, version=version, text=text, approved_by=approved_by.strip(), note=note))
    db.flush()
    return version


def latest_version(db: Session, name: str) -> Optional[int]:
    return db.query(func.max(Prompt.version)).filter(Prompt.name == name).scalar()


def get(db: Session, name: str, version: Optional[int] = None) -> Prompt:
    version = version or latest_version(db, name)
    found = db.get(Prompt, (name, version)) if version else None
    if found is None:
        raise PromptError(f"No prompt {name!r}" + (f" version {version}" if version else "") + "; add one with `python -m saa prompt add`")
    return found
