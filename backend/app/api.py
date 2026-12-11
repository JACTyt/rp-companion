import json
import logging
from collections.abc import AsyncIterator
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlmodel import Session, col, func, select

from .cards import EDITABLE_FIELDS, LANGUAGES, CardError, apply_edits, localize, normalize_card, parse_card_bytes, slugify, validate_card
from .config import config
from .db import get_db
from .engine import MOODS, SETUP_FIELDS, Engine, create_image, game_view, image_view, message_view, portrait_pending
from .images import DEFAULT_SHOT, SHOTS, ImageService, compose_prompts, resolve_style, split_negative, with_locked_negative
from .llm import LLM, LLMError
from .models import GameSession, Image, Message, Scenario
from .safety import SafetyError, check_user_image_prompt
from .settings_store import get_settings, update_settings

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

MAX_CARD_BYTES = 8 * 1024 * 1024


def engine(request: Request) -> Engine:
    return request.app.state.engine


def images(request: Request) -> ImageService:
    return request.app.state.images


def llm(request: Request) -> LLM:
    return request.app.state.llm


def _lang(db: Session, lang: str | None) -> str:
    return lang if lang in LANGUAGES else get_settings(db)["language"]


def _get_or_404(db: Session, model: type, key: Any) -> Any:
    obj = db.get(model, key)
    if obj is None:
        raise HTTPException(404, f"{model.__name__} not found")
    return obj


# ---------- scenarios ----------

def scenario_summary(db: Session, sc: Scenario, lang: str) -> dict[str, Any]:
    v = localize(sc.card, lang)
    sessions = db.exec(select(GameSession).where(GameSession.scenario_id == sc.id).order_by(col(GameSession.updated_at).desc())).all()
    portrait = f"/api/images/{sc.reference_image_id}/file" if sc.reference_image_id else None
    return {
        "id": sc.id, "name": v["name"], "tagline": v["tagline"], "tags": v["tags"], "content_rating": v["content_rating"],
        "age": v["age"], "bundled": sc.bundled, "edited": sc.edited, "portrait_url": portrait,
        "portrait_pending": portrait_pending(db, sc.id), "style": v["appearance"].get("style"),
        "saves": len(sessions), "last_session_id": sessions[0].id if sessions else None,
        "images": db.exec(select(func.count()).select_from(Image).where(Image.scenario_id == sc.id, Image.status == "done")).one(),
    }


def scenario_detail(db: Session, sc: Scenario, lang: str) -> dict[str, Any]:
    v = localize(sc.card, lang)
    out = scenario_summary(db, sc, lang)
    out.update({
        "description": v["description"], "personality": v["personality"], "scenario": v["scenario"],
        "player_role": v["player_role"], "first_mes": v["first_mes"],
        "sessions": [session_summary(db, s) for s in db.exec(
            select(GameSession).where(GameSession.scenario_id == sc.id).order_by(col(GameSession.updated_at).desc())
        ).all()],
    })
    return out


@router.get("/scenarios")
def list_scenarios(lang: str | None = None, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    lang = _lang(db, lang)
    rows = db.exec(select(Scenario).order_by(col(Scenario.bundled).desc(), col(Scenario.created_at))).all()
    return [scenario_summary(db, s, lang) for s in rows]


@router.get("/scenarios/{scenario_id}")
def get_scenario(scenario_id: str, lang: str | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    return scenario_detail(db, _get_or_404(db, Scenario, scenario_id), _lang(db, lang))


@router.post("/scenarios/import")
async def import_scenario(
    file: UploadFile = File(...),
    age: int | None = Form(None),
    content_rating: Literal["sfw", "nsfw"] | None = Form(None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    data = await file.read(MAX_CARD_BYTES + 1)
    if len(data) > MAX_CARD_BYTES:
        raise HTTPException(413, "File is too large.")
    try:
        card = validate_card(normalize_card(parse_card_bytes(data, file.filename or "")), age=age, content_rating=content_rating)
    except CardError as e:
        raise HTTPException(422, {"code": e.code, "detail": e.detail, **e.extra}) from e
    except SafetyError as e:
        raise HTTPException(422, {"code": e.code, "detail": e.detail, "matches": e.matches}) from e
    base = slugify(card["data"]["name"])
    sid, n = base, 2
    while db.get(Scenario, sid) is not None:
        sid, n = f"{base}-{n}", n + 1
    sc = Scenario(id=sid, card=card, bundled=False)
    db.add(sc)
    db.commit()
    return scenario_summary(db, sc, get_settings(db)["language"])


@router.delete("/scenarios/{scenario_id}", status_code=204)
def delete_scenario(scenario_id: str, db: Session = Depends(get_db)) -> None:
    sc = _get_or_404(db, Scenario, scenario_id)
    if sc.bundled:
        raise HTTPException(400, "Bundled scenarios cannot be deleted.")
    db.delete(sc)
    db.commit()


def _validated(card: dict[str, Any]) -> dict[str, Any]:
    """Run edited text through the same safety rules as imported cards."""
    try:
        return validate_card(card)
    except CardError as e:
        raise HTTPException(422, {"code": e.code, "detail": e.detail, **e.extra}) from e
    except SafetyError as e:
        raise HTTPException(422, {"code": e.code, "detail": e.detail, "matches": e.matches}) from e


class StoryEdit(BaseModel):
    lang: str = "en"
    fields: dict[str, str] = Field(default_factory=dict)


@router.put("/scenarios/{scenario_id}")
def edit_scenario(scenario_id: str, body: StoryEdit, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Rewrite a story for everyone who plays it. Text is stored for the language it was edited in."""
    sc = _get_or_404(db, Scenario, scenario_id)
    lang = _lang(db, body.lang)
    edits = {k: v[:12000] for k, v in body.fields.items() if k in EDITABLE_FIELDS}
    sc.card = _validated(apply_edits(sc.card, lang, edits))
    sc.edited = True
    db.add(sc)
    db.commit()
    return scenario_detail(db, sc, lang)


@router.post("/scenarios/{scenario_id}/restore")
def restore_scenario(scenario_id: str, lang: str | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Throw away the player's rewrite of a bundled story and reload the shipped card."""
    sc = _get_or_404(db, Scenario, scenario_id)
    source = next((p for d in (config.scenarios_dir, config.local_scenarios_dir) if (p := d / f"{sc.id}.json").is_file()), None)
    if not sc.bundled or source is None:
        raise HTTPException(400, "Only bundled stories have an original to restore.")
    sc.card = _validated(normalize_card(json.loads(source.read_text(encoding="utf-8"))))
    sc.edited = False
    db.add(sc)
    db.commit()
    return scenario_detail(db, sc, _lang(db, lang))


@router.post("/scenarios/{scenario_id}/portrait")
def regenerate_portrait(scenario_id: str, db: Session = Depends(get_db), svc: ImageService = Depends(images)) -> dict[str, Any]:
    sc = _get_or_404(db, Scenario, scenario_id)
    if portrait_pending(db, sc.id):
        raise HTTPException(409, "A portrait is already being generated.")
    img = create_image(db, sc, None, kind="portrait")
    svc.enqueue(img.id)  # type: ignore[arg-type]
    return image_view(img)


@router.get("/scenarios/{scenario_id}/gallery")
def scenario_gallery(scenario_id: str, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Every finished image of a story: portraits and scenes from all saves, newest first."""
    sc = _get_or_404(db, Scenario, scenario_id)
    rows = db.exec(
        select(Image).where(Image.scenario_id == sc.id, Image.status == "done").order_by(col(Image.id).desc())
    ).all()
    return [image_view(i) | {"is_reference": i.id == sc.reference_image_id} for i in rows]


@router.post("/scenarios/{scenario_id}/reference/{image_id}")
def set_reference(scenario_id: str, image_id: int, lang: str | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Make any finished image of this story its portrait and IP-Adapter face reference."""
    sc = _get_or_404(db, Scenario, scenario_id)
    img = _get_or_404(db, Image, image_id)
    if img.scenario_id != sc.id or img.status != "done" or img.blurred:
        raise HTTPException(400, "This image cannot be used as the portrait.")
    sc.reference_image_id = img.id
    db.add(sc)
    db.commit()
    return scenario_summary(db, sc, _lang(db, lang))


# ---------- sessions ----------

@router.get("/sessions")
def recent_sessions(limit: int = 50, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Recent saves across all stories, for the chat list."""
    out = []
    games = db.exec(select(GameSession).order_by(col(GameSession.updated_at).desc()).limit(min(limit, 200))).all()
    for g in games:
        sc = db.get(Scenario, g.scenario_id)
        if sc is None:
            continue
        view = localize(sc.card, get_settings(db)["language"])
        last = db.exec(select(Message).where(Message.session_id == g.id).order_by(col(Message.id).desc())).first()
        out.append(session_summary(db, g) | {
            "scenario_id": sc.id, "character_name": view["name"],
            "portrait_url": f"/api/images/{sc.reference_image_id}/file" if sc.reference_image_id else None,
            "last_message": (last.content[:140] if last else ""), "last_role": last.role if last else None,
        })
    return out


def session_summary(db: Session, s: GameSession) -> dict[str, Any]:
    count = db.exec(select(func.count()).select_from(Message).where(Message.session_id == s.id)).one()
    return {"id": s.id, "player_name": s.player_name, "language": s.language, "mood": s.mood,
            "messages": count, "updated_at": s.updated_at.isoformat()}


class StartSession(BaseModel):
    scenario_id: str
    player_name: str = Field(default="", max_length=40)
    language: str | None = None


@router.post("/sessions")
def start_session(body: StartSession, db: Session = Depends(get_db), eng: Engine = Depends(engine)) -> dict[str, Any]:
    sc = _get_or_404(db, Scenario, body.scenario_id)
    settings = get_settings(db)
    view = localize(sc.card, _lang(db, None))  # chats always use the app's language
    if view["content_rating"] == "nsfw" and not settings["nsfw"]:
        raise HTTPException(403, {"code": "nsfw_disabled", "detail": "Enable NSFW mode in settings to play this scenario."})
    name = body.player_name.strip() or view["player_role"].get("default_name") or "Traveler"
    game = eng.start_session(db, sc, name, _lang(db, None))
    return get_session(game.id, db)  # type: ignore[arg-type]


@router.get("/sessions/{session_id}")
def get_session(session_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    game = _get_or_404(db, GameSession, session_id)
    sc = _get_or_404(db, Scenario, game.scenario_id)
    view = game_view(db, sc, game)
    msgs = db.exec(select(Message).where(Message.session_id == session_id).order_by(col(Message.id))).all()
    imgs = db.exec(select(Image).where(Image.session_id == session_id).order_by(col(Image.id))).all()
    return {
        "id": game.id, "scenario_id": sc.id, "player_name": game.player_name, "language": game.language,
        "character": {"name": view["name"], "portrait_url": f"/api/images/{sc.reference_image_id}/file" if sc.reference_image_id else None},
        "mood": game.mood,
        "messages": [message_view(m) for m in msgs], "images": [image_view(i) for i in imgs],
        "memory": {"summary": game.summary, "facts": game.facts},
        "setup": setup_view(game, view),
    }


def setup_view(game: GameSession, view: dict[str, Any]) -> dict[str, Any]:
    return {**{f: view[f] for f in SETUP_FIELDS}, "custom": [f for f in SETUP_FIELDS if getattr(game, f"setup_{f}")]}


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: int, db: Session = Depends(get_db)) -> None:
    db.delete(_get_or_404(db, GameSession, session_id))
    db.commit()


def _sse(events: AsyncIterator[tuple[str, dict[str, Any]]]) -> StreamingResponse:
    async def gen() -> AsyncIterator[str]:
        try:
            async for name, data in events:
                yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        except Exception as e:  # noqa: BLE001  report instead of dropping the stream
            log.exception("Turn failed")
            yield f"event: error\ndata: {json.dumps({'detail': str(e)})}\n\n"
        yield "event: end\ndata: {}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class PlayerMessage(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


@router.post("/sessions/{session_id}/messages")
def post_message(session_id: int, body: PlayerMessage, db: Session = Depends(get_db), eng: Engine = Depends(engine)) -> StreamingResponse:
    _get_or_404(db, GameSession, session_id)
    return _sse(eng.run_turn(session_id, body.content))


@router.post("/sessions/{session_id}/regenerate")
def regenerate(session_id: int, db: Session = Depends(get_db), eng: Engine = Depends(engine)) -> StreamingResponse:
    _get_or_404(db, GameSession, session_id)
    return _sse(eng.run_turn(session_id, None, regenerate=True))


@router.post("/sessions/{session_id}/continue")
def continue_story(session_id: int, db: Session = Depends(get_db), eng: Engine = Depends(engine)) -> StreamingResponse:
    """Generate a reply without a new player message (used after deleting or editing the last reply)."""
    _get_or_404(db, GameSession, session_id)
    return _sse(eng.run_turn(session_id, None))


class ImproveText(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/sessions/{session_id}/improve")
async def improve_text(session_id: int, body: ImproveText, db: Session = Depends(get_db), eng: Engine = Depends(engine)) -> dict[str, str]:
    """Rewrite the player's draft before sending it. Nothing is saved."""
    _get_or_404(db, GameSession, session_id)
    try:
        return {"text": await eng.improve_text(session_id, body.text)}
    except LLMError as e:
        raise HTTPException(502, str(e)) from e


# ---------- music ----------

MUSIC_EXTS = {".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".flac": "audio/flac"}


@router.get("/music")
def music_library() -> dict[str, Any]:
    """Moods plus any tracks the user put in music/<mood>/. Moods without tracks use the built-in generated music."""
    tracks: dict[str, list[str]] = {}
    for mood in MOODS:
        folder = config.music_dir / mood
        files = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in MUSIC_EXTS) if folder.is_dir() else []
        tracks[mood] = [f"/api/music/{mood}/{name}" for name in files]
    return {"moods": list(MOODS), "tracks": tracks}


@router.get("/music/{mood}/{name}")
def music_file(mood: str, name: str) -> FileResponse:
    if mood not in MOODS:
        raise HTTPException(404, "Unknown mood.")
    path = (config.music_dir / mood / name).resolve()
    if path.parent != (config.music_dir / mood).resolve() or path.suffix.lower() not in MUSIC_EXTS or not path.is_file():
        raise HTTPException(404, "Track not found.")
    return FileResponse(path, media_type=MUSIC_EXTS[path.suffix.lower()])


class EditMessage(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


@router.patch("/messages/{message_id}")
def edit_message(message_id: int, body: EditMessage, db: Session = Depends(get_db)) -> dict[str, Any]:
    m = _get_or_404(db, Message, message_id)
    m.content = body.content
    db.add(m)
    db.commit()
    return message_view(m)


@router.delete("/messages/{message_id}", status_code=204)
async def delete_from(message_id: int, db: Session = Depends(get_db), eng: Engine = Depends(engine)) -> None:
    m = _get_or_404(db, Message, message_id)
    async with eng.lock(m.session_id):
        eng.truncate_from(db, m)


class Memory(BaseModel):
    summary: str = Field(default="", max_length=6000)
    facts: list[str] = Field(default_factory=list, max_length=100)


@router.get("/sessions/{session_id}/memory")
def get_memory(session_id: int, db: Session = Depends(get_db)) -> Memory:
    game = _get_or_404(db, GameSession, session_id)
    return Memory(summary=game.summary, facts=game.facts)


@router.put("/sessions/{session_id}/memory")
async def put_memory(session_id: int, body: Memory, db: Session = Depends(get_db), eng: Engine = Depends(engine)) -> Memory:
    async with eng.lock(session_id):
        game = _get_or_404(db, GameSession, session_id)
        game.summary = body.summary.strip()
        game.facts = [f.strip() for f in body.facts if f.strip()]
        db.add(game)
        db.commit()
    return Memory(summary=game.summary, facts=game.facts)


@router.post("/sessions/{session_id}/memory/summarize")
async def summarize_now(session_id: int, db: Session = Depends(get_db), eng: Engine = Depends(engine)) -> Memory:
    _get_or_404(db, GameSession, session_id)
    await eng.summarize(session_id, force=True)
    db.expire_all()
    game = _get_or_404(db, GameSession, session_id)
    return Memory(summary=game.summary, facts=game.facts)


# ---------- images ----------

class SceneRequest(BaseModel):
    prompt: str | None = Field(default=None, max_length=2000)
    shot: str | None = None  # one of images.SHOTS; empty lets the storyboard step choose


@router.post("/sessions/{session_id}/images")
def request_scene(session_id: int, body: SceneRequest, db: Session = Depends(get_db), svc: ImageService = Depends(images)) -> dict[str, Any]:
    game = _get_or_404(db, GameSession, session_id)
    sc = _get_or_404(db, Scenario, game.scenario_id)
    last = db.exec(select(Message).where(Message.session_id == session_id).order_by(col(Message.id).desc())).first()
    shot = body.shot if body.shot in SHOTS else ""
    prompt = negative = ""
    if body.prompt:
        shot = shot or DEFAULT_SHOT  # a typed prompt skips the storyboard step, so it needs a framing
        prompt, negative = _checked_prompt(db, sc, body.prompt, shot)
    if sc.reference_image_id is None and not portrait_pending(db, sc.id):
        svc.enqueue(create_image(db, sc, None, kind="portrait").id)  # type: ignore[arg-type]
    img = create_image(db, sc, game, kind="scene", after_message_id=last.id if last else None, prompt=prompt, negative=negative, shot=shot)
    game.turns_since_image = 0
    db.add(game)
    db.commit()
    svc.enqueue(img.id)  # type: ignore[arg-type]
    return image_view(img)


def _checked_prompt(db: Session, sc: Scenario, prompt: str, shot: str | None) -> tuple[str, str]:
    try:
        check_user_image_prompt(prompt)
    except SafetyError as e:
        raise HTTPException(422, {"code": e.code, "detail": e.detail, "matches": e.matches}) from e
    settings = get_settings(db)
    style = resolve_style(settings["style"], sc.card["data"]["extensions"]["rp_companion"]["appearance"].get("style"))
    # The user edits only the scene part; safety and style tags are re-applied, the negative prompt is fixed.
    return compose_prompts("", prompt, style, settings["nsfw"], shot=shot)


@router.get("/images/checkpoints")
async def list_checkpoints(svc: ImageService = Depends(images)) -> list[str]:
    try:
        return await svc.comfy.list_checkpoints()
    except (httpx.HTTPError, KeyError, ValueError, IndexError) as e:
        log.warning("Cannot list checkpoints: %s", e)
        return []


@router.get("/images/{image_id}")
def get_image(image_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    return image_view(_get_or_404(db, Image, image_id))


@router.get("/images/{image_id}/file")
def get_image_file(image_id: int, db: Session = Depends(get_db)) -> FileResponse:
    img = _get_or_404(db, Image, image_id)
    if img.status != "done" or not img.filename:
        raise HTTPException(404, "Image is not ready.")
    path = config.images_dir / img.filename
    if not path.exists():
        raise HTTPException(404, "Image file is missing.")
    media = {".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(path.suffix.lower(), "image/png")
    return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=31536000, immutable"})


class RegenerateImage(BaseModel):
    prompt: str | None = Field(default=None, max_length=2000)
    checkpoint: str | None = Field(default=None, max_length=300)  # None keeps the picture's model, "" goes back to Settings
    negative: str | None = Field(default=None, max_length=3000)  # the editable part; safety tags are always added back



@router.post("/images/{image_id}/regenerate")
def regenerate_image(image_id: int, body: RegenerateImage, db: Session = Depends(get_db), svc: ImageService = Depends(images)) -> dict[str, Any]:
    old = _get_or_404(db, Image, image_id)
    sc = _get_or_404(db, Scenario, old.scenario_id)
    if body.prompt:
        prompt, negative = _checked_prompt(db, sc, body.prompt, (old.shot or DEFAULT_SHOT) if old.kind == "scene" else None)
        negative = with_locked_negative(split_negative(old.negative or negative)[0])  # keep the player's own negative
    else:
        prompt, negative = old.prompt, old.negative
    if body.negative is not None and prompt:
        negative = with_locked_negative(body.negative)
    game = db.get(GameSession, old.session_id) if old.session_id else None
    checkpoint = old.checkpoint if body.checkpoint is None else body.checkpoint.strip()
    img = create_image(
        db, sc, game, kind=old.kind, hint=old.hint, after_message_id=old.after_message_id, prompt=prompt, negative=negative,
        shot=old.shot, checkpoint=checkpoint,
    )
    if old.status in ("done", "failed"):
        if old.filename:
            (config.images_dir / old.filename).unlink(missing_ok=True)
        db.delete(old)
        db.commit()
    svc.enqueue(img.id)  # type: ignore[arg-type]
    return image_view(img)


# ---------- settings & health ----------

class SettingsPatch(BaseModel):
    language: Literal["en", "uk", "ru"] | None = None
    llm_model: str | None = Field(default=None, max_length=200)
    style: Literal["auto", "realistic", "anime"] | None = None
    checkpoint_realistic: str | None = Field(default=None, max_length=200)
    checkpoint_anime: str | None = Field(default=None, max_length=200)
    auto_images: bool | None = None
    nsfw: bool | None = None
    confirm_adult: bool = False
    unload_llm_for_images: bool | None = None
    context_tokens: int | None = Field(default=None, ge=2048, le=131072)


@router.get("/settings")
def read_settings(db: Session = Depends(get_db)) -> dict[str, Any]:
    return get_settings(db)


@router.put("/settings")
def write_settings(body: SettingsPatch, db: Session = Depends(get_db)) -> dict[str, Any]:
    changes = body.model_dump(exclude_none=True, exclude={"confirm_adult"})
    if changes.get("nsfw") and not get_settings(db)["nsfw"] and not body.confirm_adult:
        raise HTTPException(400, {"code": "adult_confirmation_required", "detail": "Confirm you are 18 or older to enable NSFW."})
    return update_settings(db, changes)


@router.get("/llm/models")
async def llm_models(client: LLM = Depends(llm)) -> list[str]:
    try:
        return await client.list_models()
    except LLMError as e:
        raise HTTPException(502, str(e)) from e


@router.get("/health")
async def health(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    model = get_settings(db)["llm_model"]
    llm_status: dict[str, Any] = {"ok": False, "model": model, "model_available": False}
    try:
        models = await request.app.state.llm.list_models()
        llm_status.update(ok=True, model_available=any(m == model or m.startswith(model + ":") for m in models))
    except LLMError as e:
        llm_status["error"] = str(e)
    return {"llm": llm_status, "comfyui": {"ok": await request.app.state.images.comfy.ping()}}


class Setup(BaseModel):
    scenario: str = Field(default="", max_length=12000)
    description: str = Field(default="", max_length=12000)
    personality: str = Field(default="", max_length=6000)


@router.put("/sessions/{session_id}/setup")
async def put_setup(session_id: int, body: Setup, db: Session = Depends(get_db), eng: Engine = Depends(engine)) -> dict[str, Any]:
    """Rewrite the story setup for this chat only. Text equal to the story card (or empty) follows the card again."""
    async with eng.lock(session_id):
        game = _get_or_404(db, GameSession, session_id)
        sc = _get_or_404(db, Scenario, game.scenario_id)
        game_view(db, sc, game)  # syncs the chat to the app's language
        base = localize(sc.card, game.language)
        wanted = {f: getattr(body, f).strip() for f in SETUP_FIELDS}
        custom = {f: t for f, t in wanted.items() if t and t != base[f].strip()}
        if custom:
            _validated(apply_edits(sc.card, game.language, custom))
        for f in SETUP_FIELDS:
            setattr(game, f"setup_{f}", custom.get(f, ""))
        db.add(game)
        db.commit()
        return setup_view(game, game_view(db, sc, game))
