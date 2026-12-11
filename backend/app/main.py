import json
import logging
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlmodel import Session

from . import db as dbmod
from .api import router
from .cards import CardError, normalize_card, validate_card
from .config import config
from .engine import Engine
from .images import ComfyClient, ImageService, NsfwChecker
from .llm import OpenAICompatLLM
from .models import Image, Scenario
from .safety import SafetyError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # ComfyUI history polling would log every second
log = logging.getLogger("rp_companion")


PORTRAIT_EXTS = (".webp", ".png", ".jpg")


def _import_bundled_portrait(db: Session, sc: Scenario, png: Path) -> None:
    """Use scenarios/<id>.png as the portrait (and IP-Adapter reference) until the user generates a new one."""
    current = db.get(Image, sc.reference_image_id) if sc.reference_image_id else None
    if current and current.filename and (config.images_dir / current.filename).exists():
        return
    db.flush()  # the scenario row must exist before the image's foreign key points at it
    style = (sc.card["data"]["extensions"]["rp_companion"].get("appearance") or {}).get("style") or "anime"
    img = Image(scenario_id=sc.id, kind="portrait", status="done", style=style, prompt="bundled portrait")
    db.add(img)
    db.flush()
    img.filename = f"{img.id}{png.suffix.lower()}"
    shutil.copyfile(png, config.images_dir / img.filename)
    sc.reference_image_id = img.id
    db.add_all([img, sc])


def load_bundled_scenarios() -> int:
    """Upsert scenarios/*.json and scenarios-local/*.json. Cards go through the same validation as imports."""
    count = 0
    config.images_dir.mkdir(parents=True, exist_ok=True)
    paths = [p for d in (config.scenarios_dir, config.local_scenarios_dir) if d.is_dir() for p in sorted(d.glob("*.json"))]
    with dbmod.new_session() as db:
        for path in paths:
            try:
                card = validate_card(normalize_card(json.loads(path.read_text(encoding="utf-8"))))
            except (CardError, SafetyError, ValueError) as e:
                log.error("Skipping bundled scenario %s: %s", path.name, e)
                continue
            sc = db.get(Scenario, path.stem)
            if sc is None:
                sc = Scenario(id=path.stem, card=card, bundled=True)
            elif sc.edited:
                sc.bundled = True  # the player's rewrite wins until they restore the original
            else:
                sc.card, sc.bundled = card, True
            db.add(sc)
            portrait = next((p for ext in PORTRAIT_EXTS if (p := path.with_suffix(ext)).is_file()), None)
            if portrait:
                _import_bundled_portrait(db, sc, portrait)
            count += 1
        db.commit()
    return count


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    if dbmod.engine is None:
        dbmod.init_engine()
    log.info("Loaded %d bundled scenarios", load_bundled_scenarios())

    if not hasattr(app.state, "llm"):
        app.state.llm = OpenAICompatLLM(
            config.llm_base_url, config.llm_api_key, reasoning_effort=config.llm_reasoning_effort
        )
    if not hasattr(app.state, "images"):
        app.state.images = ImageService(
            ComfyClient(config.comfyui_url), app.state.llm, NsfwChecker(config.nsfw_classifier, config.nsfw_classifier_model)
        )
    app.state.engine = Engine(app.state.llm, app.state.images)
    app.state.images.start()
    try:
        yield
    finally:
        await app.state.images.stop()
        if hasattr(app.state.llm, "aclose"):
            await app.state.llm.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title="AI RP Companion", version="0.1.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=config.cors_origins, allow_methods=["*"], allow_headers=["*"])
    app.include_router(router)
    return app


app = create_app()
