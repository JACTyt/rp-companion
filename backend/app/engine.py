"""RP engine: one turn = build prompt → stream reply → analyze scene and mood → maybe queue a scene image → maybe summarize."""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from sqlmodel import Session, col, select

from . import db as dbmod
from .cards import LANGUAGES, apply_macros, localize
from .config import config
from .images import SHOTS, ImageService, new_seed, resolve_style, split_negative
from .llm import LLM, LLMError, ToolsUnsupported, parse_json_object
from .models import GameSession, Image, Message, Scenario, now
from .prompt import build_messages, clean_reply, format_transcript, stop_strings
from .settings_store import get_settings

log = logging.getLogger(__name__)

MIN_TURNS_BETWEEN_AUTO_IMAGES = 3  # without tool support: a new scene gets a picture once this many turns passed
MIN_TURNS_BETWEEN_ASKED_IMAGES = 2  # the model may ask for a picture (show_picture tool) this often at most
MAX_TURNS_WITHOUT_IMAGE = 8  # long scenes still get a picture this often

# The tool the model calls when the latest moment deserves an illustration.
PICTURE_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "show_picture",
        "description": "Illustrate the current moment of the story with a picture.",
        "parameters": {
            "type": "object",
            "properties": {
                "moment": {"type": "string", "description": "What the picture shows, one English sentence."},
                "shot": {"type": "string", "enum": list(SHOTS), "description": "Suggested camera shot."},
            },
            "required": ["moment"],
        },
    },
}
SUMMARY_EVERY = 20  # summarize once this many messages sit outside the recent window
KEEP_RECENT = 12  # messages never folded into the summary
MAX_FACTS = 40

# Music moods. The frontend has a generated track for each and plays music/<mood>/* when present.
MOODS = ("calm", "romantic", "cheerful", "tense", "action", "sad", "mysterious", "eerie", "epic")
_TAG_MOODS = (
    ("horror", "eerie"), ("supernatural", "mysterious"), ("mystery", "mysterious"), ("thriller", "tense"),
    ("cyberpunk", "tense"), ("action", "action"), ("mecha", "epic"), ("xianxia", "epic"), ("dark fantasy", "mysterious"),
    ("romance", "romantic"), ("comedy", "cheerful"), ("romcom", "cheerful"), ("slice-of-life", "calm"),
)

Event = tuple[str, dict[str, Any]]


SETUP_FIELDS = ("scenario", "description", "personality")


def game_view(db: Session, scenario: Scenario, game: GameSession) -> dict[str, Any]:
    """The card in the app's active language, with this chat's own setup rewrites laid over it.

    There is one language for the whole app (Settings). A chat follows it from the next reply on;
    messages already written keep the language they were written in.
    """
    game.language = get_settings(db)["language"]
    view = localize(scenario.card, game.language)
    for field in SETUP_FIELDS:
        if custom := getattr(game, f"setup_{field}"):
            view[field] = custom
    return view


def initial_mood(tags: list[str]) -> str:
    """Opening music before the first analysis, guessed from the card's genres."""
    lowered = {t.lower() for t in tags}
    return next((mood for tag, mood in _TAG_MOODS if tag in lowered), "calm")


def message_view(m: Message) -> dict[str, Any]:
    return {"id": m.id, "role": m.role, "content": m.content, "created_at": m.created_at.isoformat()}


def image_view(img: Image) -> dict[str, Any]:
    return {
        "id": img.id, "kind": img.kind, "status": img.status, "error": img.error, "prompt": img.prompt,
        "negative": img.negative, "shot": img.shot, "checkpoint": img.checkpoint, "blurred": img.blurred, "after_message_id": img.after_message_id,
        "session_id": img.session_id, "url": f"/api/images/{img.id}/file" if img.status == "done" else None,
        "created_at": img.created_at.isoformat(),
        **dict(zip(("negative_editable", "negative_locked"), split_negative(img.negative), strict=True)),
    }


def create_image(
    db: Session, scenario: Scenario, game: GameSession | None, *, kind: str, hint: str = "",
    after_message_id: int | None = None, prompt: str = "", negative: str = "", seed: int | None = None, shot: str = "",
    checkpoint: str = "",
) -> Image:
    settings = get_settings(db)
    style = resolve_style(settings["style"], (scenario.card["data"]["extensions"]["rp_companion"].get("appearance") or {}).get("style"))
    img = Image(
        scenario_id=scenario.id, session_id=game.id if game else None, after_message_id=after_message_id,
        kind=kind, hint=hint, prompt=prompt, negative=negative, seed=seed or new_seed(), style=style, shot=shot, checkpoint=checkpoint,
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
        game = GameSession(scenario_id=scenario.id, player_name=player_name, language=language, mood=initial_mood(view["tags"]))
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
            hint = apply_macros(view["scenario"], view["name"], game.player_name)[:400]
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
            view = game_view(db, scenario, game)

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
                um = Message(session_id=session_id, role="user", content=user_text.strip())
                db.add(um)
                db.commit()
                db.refresh(um)
                yield "user", message_view(um)

            history = [(m.role, m.content) for m in db.exec(
                select(Message).where(Message.session_id == session_id).order_by(col(Message.id))
            ).all()]
            messages = build_messages(
                view, player=game.player_name, language=game.language, nsfw=settings["nsfw"],
                scene_turns=game.scene_turns, summary=game.summary, facts=game.facts,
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
            am = Message(session_id=session_id, role="assistant", content=reply)
            db.add(am)
            game.updated_at = now()
            db.add(game)
            db.commit()
            db.refresh(am)
        yield "done", message_view(am)

        if regenerate:
            return

        history.append(("assistant", reply))
        analysis = await self._analyze_scene(settings["llm_model"], view, history, game.player_name, game.mood)
        direction: tuple[str, dict[str, str]] = ("skip", {})
        turns_since = game.turns_since_image + 1
        if settings["auto_images"] and turns_since >= MIN_TURNS_BETWEEN_ASKED_IMAGES:
            direction = await self._direct_picture(settings["llm_model"], view, history, game.player_name, turns_since)

        with dbmod.new_session() as db:
            game = db.get(GameSession, session_id)
            scenario = db.get(Scenario, game.scenario_id) if game else None
            if game is None or scenario is None:
                return
            game.turns_since_image += 1
            game.scene_turns = 0 if analysis["new_scene"] else game.scene_turns + 1
            if analysis["mood"] != game.mood:
                game.mood = analysis["mood"]
                yield "mood", {"mood": game.mood}
            asked = direction[0] == "call"
            due = asked or game.turns_since_image >= MAX_TURNS_WITHOUT_IMAGE or (
                # Models without tools fall back to "a new scene after a few turns".
                direction[0] == "unsupported" and analysis["new_scene"] and game.turns_since_image >= MIN_TURNS_BETWEEN_AUTO_IMAGES
            )
            if settings["auto_images"] and due:
                moment = direction[1].get("moment") if asked else ""
                suggested = direction[1].get("shot") if asked else ""
                hint = " ".join(filter(None, [moment or analysis["scene"], f"Suggested shot: {suggested}." if suggested else ""]))
                img = create_image(db, scenario, game, kind="scene", hint=hint, after_message_id=am.id)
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

    async def _direct_picture(
        self, model: str, view: dict[str, Any], history: list[tuple[str, str]], player: str, turns_since_image: int
    ) -> tuple[str, dict[str, str]]:
        """Let the model decide, through the show_picture tool, whether the latest moment gets a picture.

        Returns ("call", {"moment", "shot"}), ("skip", {}) or ("unsupported", {}) when tools are not available.
        """
        transcript = format_transcript(history[-6:], view["name"], player)
        # Framed as an excerpt to judge: shown as plain chat, the model tends to continue the story instead.
        messages = [
            {"role": "system", "content": (
                "You are the picture director of an illustrated roleplay. You never write story text. You read an excerpt and "
                "decide whether its LAST reply gets an illustration. Illustrate when the reader would want to see it: a photo or "
                "selfie taken or sent, arriving at a new or striking place, something shown to the player, a new outfit, dramatic "
                "action, a strong emotional moment. Do not illustrate plain conversation or a refusal. To illustrate, call "
                "show_picture. Otherwise reply with exactly: none"
            )},
            {"role": "user", "content": (
                f"Excerpt:\n<<<\n{transcript}\n>>>\nTurns since the last picture: {turns_since_image}.\n"
                "Decide for the LAST reply: call show_picture, or reply none. Do not continue the story."
            )},
        ]
        try:
            _, calls = await self.llm.complete_tools(model, messages, [PICTURE_TOOL], max_tokens=200)
        except ToolsUnsupported as e:
            log.info("Picture tool unavailable, using scene changes instead: %s", e)
            return "unsupported", {}
        except LLMError as e:
            log.warning("Picture direction failed: %s", e)
            return "unsupported", {}
        call = next((c for c in calls if c.name == "show_picture"), None)
        if call is None:
            return "skip", {}
        shot = str(call.arguments.get("shot") or "").strip().lower()
        return "call", {"moment": str(call.arguments.get("moment") or "").strip(), "shot": shot if shot in SHOTS else ""}

    async def _analyze_scene(
        self, model: str, view: dict[str, Any], history: list[tuple[str, str]], player: str, current_mood: str
    ) -> dict[str, Any]:
        """One small JSON call per turn: did the scene change (new place, time skip, turning point), and what music fits now."""
        transcript = format_transcript(history[-6:], view["name"], player)
        messages = [
            {"role": "system", "content": "You are a story analyst. Reply with a single JSON object only."},
            {"role": "user", "content": (
                f"Recent roleplay:\n{transcript}\n\n"
                f"Current background music mood: {current_mood}.\n"
                "Return {"
                '"new_scene": true if the LAST reply moved to a new place or time, or reached a dramatic turning point, otherwise false, '
                f'"mood": one of {", ".join(MOODS)} (the music that fits the last reply; keep the current mood unless the atmosphere clearly changed), '
                f'"scene": "<one English sentence describing what {view["name"]} looks like and does right now: place, lighting, clothing, pose, emotion>"'
                "}"
            )},
        ]
        fallback = {"new_scene": False, "mood": current_mood, "scene": ""}
        try:
            result = parse_json_object(await self.llm.complete(model, messages, max_tokens=200, json_mode=True))
        except LLMError as e:
            log.warning("Scene analysis failed: %s", e)
            return fallback
        mood = str(result.get("mood") or "").strip().lower()
        return {
            "new_scene": result.get("new_scene") is True or str(result.get("new_scene")).lower() == "true",
            "mood": mood if mood in MOODS else current_mood,
            "scene": str(result.get("scene") or ""),
        }

    async def improve_text(self, session_id: int, text: str) -> str:
        """Polish the player's draft: same meaning and voice, better prose, actions in *asterisks*, story language."""
        with dbmod.new_session() as db:
            game = db.get(GameSession, session_id)
            if game is None:
                raise LLMError("Session not found.")
            scenario = db.get(Scenario, game.scenario_id)
            assert scenario is not None
            model = get_settings(db)["llm_model"]
            view = game_view(db, scenario, game)
            last = db.exec(
                select(Message).where(Message.session_id == session_id, Message.role == "assistant").order_by(col(Message.id).desc())
            ).first()
        lang = LANGUAGES.get(game.language, "English")
        player = game.player_name
        context = f'{view["name"]} just said or did:\n{last.content}\n\n' if last else ""
        messages = [
            {"role": "system", "content": (
                f"You are an editor for a roleplay. You rewrite the next message of the player, {player}, who is talking "
                f"with {view['name']}. Keep the same meaning, intent and point of view, and keep it as {player}'s own words. "
                "Keep the grammatical person of the draft: if it says 'I', the rewrite says 'I' too; never switch to "
                f"'{player} does…' or 'you'. "
                "Fix spelling and grammar, make it more vivid and natural, put actions and descriptions between asterisks "
                "like *smiles*, and keep speech as plain text. At most twice as long as the original. "
                f"Never add {view['name']}'s reaction, never continue the story past the player's message. "
                f"Write in {lang}. Reply with the rewritten message only, no quotes or comments."
            )},
            {"role": "user", "content": f"{context}{player}'s draft:\n{text}"},
        ]
        out = await self.llm.complete(model, messages, max_tokens=300, temperature=0.6)
        out = clean_reply(out, player, view["name"]).strip().strip('"«»“”').strip()
        return out or text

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
            view = game_view(db, scenario, game)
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
        """Delete a message and everything after it."""
        game = db.get(GameSession, message.session_id)
        assert game is not None and message.id is not None
        later = db.exec(select(Message).where(Message.session_id == game.id, Message.id >= message.id)).all()  # type: ignore[operator]
        ids = [m.id for m in later]
        for img in db.exec(select(Image).where(col(Image.after_message_id).in_(ids))).all():
            db.delete(img)
        for m in later:
            db.delete(m)
        game.scene_turns = 0
        if game.summarized_upto >= message.id:
            game.summary, game.summarized_upto = "", 0
        game.updated_at = now()
        db.add(game)
        db.commit()
