"""Runtime settings editable from the UI, stored in the settings table."""

from typing import Any

from sqlmodel import Session, select

from .config import config
from .models import Setting


def defaults() -> dict[str, Any]:
    return {
        "language": "en",  # UI + story language: en | uk | ru
        "llm_model": config.llm_model,
        "style": "auto",  # auto (scenario's own) | realistic | anime
        "checkpoint_realistic": config.checkpoint_realistic,
        "checkpoint_anime": config.checkpoint_anime,
        "auto_images": True,
        "nsfw": False,
        "unload_llm_for_images": True,
        "context_tokens": config.context_tokens,
    }


EDITABLE = set(defaults())


def get_settings(db: Session) -> dict[str, Any]:
    values = defaults()
    for row in db.exec(select(Setting)).all():
        if row.key in values:
            values[row.key] = row.value
    return values


def update_settings(db: Session, changes: dict[str, Any]) -> dict[str, Any]:
    for key, value in changes.items():
        if key not in EDITABLE:
            continue
        row = db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=value))
        else:
            row.value = value
            db.add(row)
    db.commit()
    return get_settings(db)
