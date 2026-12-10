"""RP engine: one turn = build prompt → stream reply → check beat → maybe queue a scene image → maybe summarize."""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from sqlmodel import Session, col, select

from . import db as dbmod
from .cards import LANGUAGES, apply_macros, localize
from .config import config
from .images import ImageService, new_seed, resolve_style
from .llm import LLM, LLMError, parse_json_object
from .models import GameSession, Image, Message, Scenario, now
from .prompt import build_messages, clean_reply, format_transcript, stop_strings
from .settings_store import get_settings

log = logging.getLogger(__name__)

MIN_TURNS_BETWEEN_AUTO_IMAGES = 5
SUMMARY_EVERY = 20  # summarize once this many messages sit outside the recent window
KEEP_RECENT = 12  # messages never folded into the summary
MAX_FACTS = 40

Event = tuple[str, dict[str, Any]]


def message_view(m: Message) -> dict[str, Any]:
    return {"id": m.id, "role": m.role, "content": m.content, "beat_index": m.beat_index, "created_at": m.created_at.isoformat()}


def image_view(img: Image) -> dict[str, Any]:
    return {
        "id": img.id, "kind": img.kind, "status": img.status, "error": img.error, "prompt": img.prompt,
        "negative": img.negative, "blurred": img.blurred, "after_message_id": img.after_message_id,
        "session_id": img.session_id, "url": f"/api/images/{img.id}/file" if img.status == "done" else None,
    }


def create_image(
    db: Session, scenario: Scenario, game: GameSession | None, *, kind: str, hint: str = "",
    after_message_id: int | None = None, prompt: str = "", negative: str = "", seed: int | None = None,
) -> Image:
    settings = get_settings(db)
    style = resolve_style(settings["style"], (scenario.card["data"]["extensions"]["rp_companion"].get("appearance") or {}).get("style"))
    img = Image(
        scenario_id=scenario.id, session_id=game.id if game else None, after_message_id=after_message_id,
        kind=kind, hint=hint, prompt=prompt, negative=negative, seed=seed or new_seed(), style=style,
    )
    db.add(img)
    db.commit()
    db.refresh(img)
    return img


def portrait_pending(db: Session, scenario_id: str) -> bool:
    q = select(Image).where(Image.scenario_id == scenario_id, Image.kind == "portrait", col(Image.status).in_(["queued", "running"]))
    return db.exec(q).first() is not None


class Engine:
    def __init__(self, llm: LLM, images: ImageService):
        self.llm = llm
        self.images = images
        self._locks: dict[int, asyncio.Lock] = {}
        self._bg: set[asyncio.Task[None]] = set()

    def lock(self, session_id: int) -> asyncio.Lock:
        return self._locks.setdefault(session_id, asyncio.Lock())

    # ----- session start -----

    def start_session(self, db: Session, scenario: Scenario, player_name: str, language: str) -> GameSession:
        settings = get_settings(db)
        view = localize(scenario.card, language)
        game = GameSession(scenario_id=scenario.id, player_name=player_name, language=language)
        db.add(game)
        db.commit()
        db.refresh(game)
        first = Message(session_id=game.id, role="assistant", content=apply_macros(view["first_mes"], view["name"], player_name))  # type: ignore[arg-type]
        if first.content.strip():
            db.add(first)
            db.commit()
            db.refresh(first)
        if settings["auto_images"]:
            self.queue_start_images(db, scenario, game, view, first.id)
        return game

    def queue_start_images(self, db: Session, scenario: Scenario, game: GameSession | None, view: dict[str, Any], after_id: int | None) -> None:
        if scenario.reference_image_id is None and not portrait_pending(db, scenario.id):
            self.images.enqueue(create_image(db, scenario, None, kind="portrait").id)  # type: ignore[arg-type]
        if game is not None:
            beats = view["beats"]
            hint = beats[0]["image"] if beats and beats[0].get("image") else view["scenario"][:300]
            self.images.enqueue(create_image(db, scenario, game, kind="scene", hint=hint, after_message_id=after_id).id)  # type: ignore[arg-type]

    # ----- turns -----

    async def run_turn(self, session_id: int, user_text: str | None, *, regenerate: bool = False) -> AsyncIterator[Event]:
        async with self.lock(session_id):
            async for event in self._run_turn(session_id, user_text, regenerate):
                yield event

    async def _run_turn(self, session_id: int, user_text: str | None, regenerate: bool) -> AsyncIterator[Event]:
        with dbmod.new_session() as db:
            game = db.get(GameSession, session_id)
            if game is None:
                yield "error", {"detail": "Session not found."}
                return
            scenario = db.get(Scenario, game.scenario_id)
            assert scenario is not None
            settings = get_settings(db)
            view = localize(scenario.card, game.language)

            if regenerate:
                last = db.exec(select(Message).where(Message.session_id == session_id).order_by(col(Message.id).desc())).first()
                if last is None or last.role != "assistant":
                    yield "error", {"detail": "Nothing to regenerate."}
                    return
                for img in db.exec(select(Image).where(Image.after_message_id == last.id)).all():
                    db.delete(img)
                db.delete(last)
                db.commit()
            if user_text:
                um = Message(session_id=session_id, role="user", content=user_text.strip(), beat_index=game.beat_index)
                db.add(um)
                db.commit()
                db.refresh(um)
                yield "user", message_view(um)

            history = [(m.role, m.content) for m in db.exec(
                select(Message).where(Message.session_id == session_id).order_by(col(Message.id))
            ).all()]
            messages = build_messages(
                view, player=game.player_name, language=game.language, nsfw=settings["nsfw"],
                beat_index=game.beat_index, beat_turns=game.beat_turns, summary=game.summary, facts=game.facts,
                history=history, context_tokens=int(settings["context_tokens"]), max_reply_tokens=config.max_reply_tokens,
            )

        parts: list[str] = []
        try:
            async for tok in self.llm.stream_chat(
                settings["llm_model"], messages, stop=stop_strings(game.player_name),
                max_tokens=config.max_reply_tokens, temperature=0.85,
            ):
                parts.append(tok)
                yield "token", {"text": tok}
        except LLMError as e:
            yield "error", {"detail": str(e)}
            return

        reply = clean_reply("".join(parts), view["name"], game.player_name)
        if not reply:
            yield "error", {"detail": "The model returned an empty reply. Try regenerating."}
            return

        with dbmod.new_session() as db:
            game = db.get(GameSession, session_id)
            assert game is not None
            am = Message(session_id=session_id, role="assistant", content=reply, beat_index=game.beat_index)
            db.add(am)
            game.updated_at = now()
            db.add(game)
            db.commit()
            db.refresh(am)
        yield "done", message_view(am)

        if regenerate:
            return

        history.append(("assistant", reply))
        beat_event, image_hint = await self._advance_beat(session_id, view, history, game.player_name)
        if beat_event:
            yield "beat", beat_event

        with dbmod.new_session() as db:
            game = db.get(GameSession, session_id)
            scenario = db.get(Scenario, game.scenario_id) if game else None
            if game is None or scenario is None:
                return
            game.turns_since_image += 1
            if beat_event and beat_event["advanced"]:
                am_row = db.get(Message, am.id)
                if am_row:
                    am_row.beat_index = game.beat_index
                    db.add(am_row)
                if settings["auto_images"] and game.turns_since_image >= MIN_TURNS_BETWEEN_AUTO_IMAGES:
                    img = create_image(db, scenario, game, kind="scene", hint=image_hint, after_message_id=am.id)
                    game.turns_since_image = 0
                    self.images.enqueue(img.id)  # type: ignore[arg-type]
                    yield "image", image_view(img)
            db.add(game)
            db.commit()
            needs_summary = self._needs_summary(db, game)

        if needs_summary:
            task = asyncio.create_task(self.summarize(session_id))
            self._bg.add(task)
            task.add_done_callback(self._bg.discard)

    async def _advance_beat(
        self, session_id: int, view: dict[str, Any], history: list[tuple[str, str]], player: str
    ) -> tuple[dict[str, Any] | None, str]:
        beats = view["beats"]
        with dbmod.new_session() as db:
            game = db.get(GameSession, session_id)
            assert game is not None
            game.beat_turns += 1
            db.add(game)
            db.commit()
            beat_index = game.beat_index
        if not beats or beat_index >= len(beats):
            return None, ""

        beat = beats[beat_index]
        transcript = format_transcript(history[-6:], view["name"], player)
        messages = [
            {"role": "system", "content": "You are a story analyst. Reply with a single JSON object only."},
            {"role": "user", "content": (
                f"Story beat goal: {beat['goal']}\n"
                f"The beat is complete when: {beat['exit'] or beat['goal']}\n\n"
                f"Recent roleplay:\n{transcript}\n\n"
                'Return {"beat_done": true or false, "scene": "<one English sentence describing what '
                f"{view['name']} looks like and does right now: place, lighting, clothing, pose, emotion>\"}}"
            )},
        ]
        with dbmod.new_session() as db:
            settings_model = get_settings(db)["llm_model"]
        try:
            result = parse_json_object(await self.llm.complete(settings_model, messages, max_tokens=200, json_mode=True))
        except LLMError as e:
            log.warning("Beat check failed: %s", e)
            return None, ""

        done = result.get("beat_done") is True or str(result.get("beat_done")).lower() == "true"
        scene = str(result.get("scene") or "")
        with dbmod.new_session() as db:
            game = db.get(GameSession, session_id)
            assert game is not None
            if done:
                game.beat_index = beat_index + 1
                game.beat_turns = 0
                db.add(game)
                db.commit()
            new_index = game.beat_index
        next_hint = beats[new_index]["image"] if new_index < len(beats) else ""
        hint = ", ".join(h for h in (next_hint, scene) if h)
        return {"advanced": done, "beat_index": new_index, "total": len(beats)}, hint

    # ----- memory -----

    def _unsummarized(self, db: Session, game: GameSession) -> list[Message]:
        q = select(Message).where(Message.session_id == game.id, Message.id > game.summarized_upto).order_by(col(Message.id))  # type: ignore[operator]
        return list(db.exec(q).all())

    def _needs_summary(self, db: Session, game: GameSession) -> bool:
        return len(self._unsummarized(db, game)) - KEEP_RECENT >= SUMMARY_EVERY

    async def summarize(self, session_id: int, *, force: bool = False) -> bool:
        with dbmod.new_session() as db:
            game = db.get(GameSession, session_id)
            if game is None:
                return False
            msgs = self._unsummarized(db, game)
            chunk = msgs if force else msgs[:-KEEP_RECENT]
            if not chunk or (not force and len(chunk) < SUMMARY_EVERY):
                return False
            scenario = db.get(Scenario, game.scenario_id)
            assert scenario is not None
            view = localize(scenario.card, game.language)
            model = get_settings(db)["llm_model"]
            upto = chunk[-1].id
            prev_summary, facts, player, lang = game.summary, list(game.facts), game.player_name, game.language

        transcript = format_transcript([(m.role, m.content) for m in chunk], view["name"], player)
        messages = [
            {"role": "system", "content": "You maintain the memory of an ongoing roleplay. Reply with a single JSON object only."},
            {"role": "user", "content": (
                f"Current summary:\n{prev_summary or '(empty)'}\n\n"
                f"Known facts:\n" + ("\n".join(f"- {f}" for f in facts) or "(none)") + "\n\n"
                f"New events:\n{transcript}\n\n"
                f"Write an updated summary of the whole story so far (max 200 words) in {LANGUAGES.get(lang, 'English')}, "
                "and list new important facts (names, promises, relationships, key events) not already known. "
                'Return {"summary": "...", "new_facts": ["..."]}'
            )},
        ]
        try:
            result = parse_json_object(await self.llm.complete(model, messages, max_tokens=600, json_mode=True))
        except LLMError as e:
            log.warning("Summary failed: %s", e)
            return False
        summary = str(result.get("summary") or "").strip()
        new_facts = [str(f).strip() for f in result.get("new_facts") or [] if str(f).strip()]
        if not summary:
            return False

        async with self.lock(session_id):
            with dbmod.new_session() as db:
                game = db.get(GameSession, session_id)
                if game is None or game.summarized_upto > (upto or 0):
                    return False
                merged = list(game.facts)
                for f in new_facts:
                    if f.lower() not in {x.lower() for x in merged}:
                        merged.append(f)
                game.summary, game.facts, game.summarized_upto = summary, merged[-MAX_FACTS:], upto or 0
                db.add(game)
                db.commit()
        return True

    # ----- editing -----

    def truncate_from(self, db: Session, message: Message) -> None:
        """Delete a message and everything after it; roll beat state back to the last remaining message."""
        game = db.get(GameSession, message.session_id)
        assert game is not None and message.id is not None
        later = db.exec(select(Message).where(Message.session_id == game.id, Message.id >= message.id)).all()  # type: ignore[operator]
        ids = [m.id for m in later]
        for img in db.exec(select(Image).where(col(Image.after_message_id).in_(ids))).all():
            db.delete(img)
        for m in later:
            db.delete(m)
        prev = db.exec(
            select(Message).where(Message.session_id == game.id, Message.id < message.id).order_by(col(Message.id).desc())  # type: ignore[operator]
        ).first()
        game.beat_index = prev.beat_index if prev else 0
        game.beat_turns = 0
        if game.summarized_upto >= message.id:
            game.summary, game.summarized_upto = "", 0
        game.updated_at = now()
        db.add(game)
        db.commit()
