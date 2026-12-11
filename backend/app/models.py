from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel


def now() -> datetime:
    return datetime.now(UTC)


class Scenario(SQLModel, table=True):
    id: str = Field(primary_key=True)
    card: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    bundled: bool = False
    edited: bool = False  # the player rewrote this story; startup no longer overwrites a bundled card
    reference_image_id: int | None = None
    created_at: datetime = Field(default_factory=now)


class GameSession(SQLModel, table=True):
    __tablename__ = "game_session"

    id: int | None = Field(default=None, primary_key=True)
    scenario_id: str = Field(foreign_key="scenario.id", index=True, ondelete="CASCADE")
    player_name: str
    language: str = "en"
    beat_index: int = 0  # unused since stories became free play; kept so old databases still load
    beat_turns: int = 0  # unused, see beat_index
    scene_turns: int = 0  # turns since the analyst last reported a new scene
    mood: str = "calm"  # current music mood, see engine.MOODS
    turns_since_image: int = 0
    summary: str = ""
    facts: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    summarized_upto: int = 0  # id of the last message folded into the summary
    # Per-chat rewrites of the story setup. Empty means "use the story card".
    setup_scenario: str = ""
    setup_description: str = ""
    setup_personality: str = ""
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class Message(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    session_id: int = Field(foreign_key="game_session.id", index=True, ondelete="CASCADE")
    role: str  # "user" | "assistant"
    content: str
    beat_index: int = 0  # beat state right after this message, used to roll back on truncate
    created_at: datetime = Field(default_factory=now)


class Image(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    scenario_id: str = Field(foreign_key="scenario.id", index=True, ondelete="CASCADE")
    session_id: int | None = Field(default=None, foreign_key="game_session.id", index=True, ondelete="CASCADE")
    after_message_id: int | None = None
    kind: str = "scene"  # "portrait" | "scene"
    hint: str = ""  # scene description used to build the prompt when prompt is empty
    checkpoint: str = ""  # image model picked for this picture; empty uses the one from Settings
    shot: str = ""  # camera shot of a scene picture (images.SHOTS); empty lets the storyboard step choose
    prompt: str = ""
    negative: str = ""
    seed: int = 0
    style: str = "anime"
    status: str = "queued"  # queued | running | done | failed
    error: str | None = None
    filename: str | None = None
    blurred: bool = False
    created_at: datetime = Field(default_factory=now)


class Setting(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: Any = Field(sa_column=Column(JSON))
