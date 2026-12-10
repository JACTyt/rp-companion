"""Scene images via ComfyUI: prompt building, workflow templating, and a single-worker GPU queue."""

import asyncio
import copy
import json
import logging
import random
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from PIL import Image as PILImage
from PIL import ImageFilter
from sqlmodel import select

from . import db as dbmod
from .cards import localize
from .config import config
from .llm import LLM, LLMError, unload_ollama_model
from .models import GameSession, Image, Message, Scenario
from .prompt import format_transcript
from .safety import NSFW_NEGATIVE, SAFETY_NEGATIVE, SAFETY_POSITIVE, sanitize_image_prompt
from .settings_store import get_settings

log = logging.getLogger(__name__)

STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "realistic": {
        "positive": "photo, realistic, high detail, natural skin texture, 35mm, depth of field",
        "negative": "cartoon, anime, illustration, painting, 3d render, deformed, bad anatomy, bad hands, "
        "extra fingers, missing fingers, blurry, lowres, watermark, text, signature",
        "steps": 28, "cfg": 5.0, "sampler": "dpmpp_2m", "scheduler": "karras",
    },
    "anime": {
        "positive": "masterpiece, best quality, anime style, detailed eyes",
        "negative": "worst quality, low quality, bad anatomy, bad hands, extra fingers, missing fingers, "
        "watermark, text, signature, realistic, photo, 3d",
        "steps": 28, "cfg": 6.0, "sampler": "euler_ancestral", "scheduler": "normal",
    },
}
PORTRAIT_SIZE = (832, 1216)
SCENE_SIZE = (1216, 832)
PORTRAIT_HINT = "portrait, upper body, looking at viewer, soft lighting, simple background, neutral expression"


def resolve_style(setting_style: str, scenario_style: str | None) -> str:
    if setting_style in STYLE_PRESETS:
        return setting_style
    return scenario_style if scenario_style in STYLE_PRESETS else "anime"


def compose_prompts(appearance_tags: str, scene_tags: str, style: str, nsfw: bool) -> tuple[str, str]:
    preset = STYLE_PRESETS[style]
    parts = [SAFETY_POSITIVE, preset["positive"], appearance_tags, sanitize_image_prompt(scene_tags)]
    seen: set[str] = set()
    tags: list[str] = []
    for tag in ",".join(parts).split(","):
        tag = " ".join(tag.replace("_", " ").split())  # Danbooru "short_hair" == "short hair"
        if tag and tag.lower() not in seen:  # dedupe so re-applying presets to an edited prompt is idempotent
            seen.add(tag.lower())
            tags.append(tag)
    positive = ", ".join(tags)
    negative = ", ".join([preset["negative"], SAFETY_NEGATIVE, *([] if nsfw else [NSFW_NEGATIVE])])
    return positive, negative


# ---------- workflow templates ----------

@lru_cache
def _load_workflow(name: str) -> dict[str, Any]:
    path = config.workflows_dir / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def load_workflow(name: str) -> dict[str, Any]:
    return copy.deepcopy(_load_workflow(name))


def fill_workflow(node: Any, values: dict[str, Any]) -> Any:
    """Replace "{{KEY}}" placeholders. An exact match keeps the value's type (ints for seed/steps)."""
    if isinstance(node, dict):
        return {k: fill_workflow(v, values) for k, v in node.items()}
    if isinstance(node, list):
        return [fill_workflow(v, values) for v in node]
    if isinstance(node, str) and "{{" in node:
        key = node.strip()[2:-2] if node.strip().startswith("{{") and node.strip().endswith("}}") else None
        if key in values:
            return values[key]
        for k, v in values.items():
            node = node.replace("{{" + k + "}}", str(v))
    return node


def add_lora(wf: dict[str, Any], lora_name: str, strength: float = 0.8) -> dict[str, Any]:
    """Insert a LoraLoader after the checkpoint loader and rewire everything that used it."""
    ckpt_id = next((nid for nid, n in wf.items() if n.get("class_type") == "CheckpointLoaderSimple"), None)
    if ckpt_id is None:
        return wf
    lora_id = "rpc_lora"
    for nid, n in wf.items():
        for key, val in n.get("inputs", {}).items():
            if isinstance(val, list) and len(val) == 2 and val[0] == ckpt_id and val[1] in (0, 1):
                n["inputs"][key] = [lora_id, val[1]]
    wf[lora_id] = {
        "class_type": "LoraLoader",
        "inputs": {
            "lora_name": lora_name, "strength_model": strength, "strength_clip": strength,
            "model": [ckpt_id, 0], "clip": [ckpt_id, 1],
        },
    }
    return wf


# ---------- ComfyUI client ----------

class ComfyError(RuntimeError):
    pass


class ComfyClient:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.client_id = uuid.uuid4().hex

    async def ping(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0) as c:
                return (await c.get(f"{self.base_url}/system_stats")).status_code == 200
        except httpx.HTTPError:
            return False

    async def upload_image(self, path: Path, name: str) -> str:
        async with httpx.AsyncClient(timeout=60.0) as c:
            with path.open("rb") as f:
                resp = await c.post(
                    f"{self.base_url}/upload/image",
                    files={"image": (name, f, "image/png")},
                    data={"overwrite": "true"},
                )
        if resp.status_code >= 400:
            raise ComfyError(f"Upload failed: {resp.text[:300]}")
        body = resp.json()
        return f"{body['subfolder']}/{body['name']}" if body.get("subfolder") else body["name"]

    async def run(self, workflow: dict[str, Any], timeout_s: int) -> bytes:
        try:
            async with httpx.AsyncClient(timeout=30.0) as c:
                resp = await c.post(f"{self.base_url}/prompt", json={"prompt": workflow, "client_id": self.client_id})
                if resp.status_code >= 400:
                    raise ComfyError(f"ComfyUI rejected workflow: {resp.text[:500]}")
                prompt_id = resp.json()["prompt_id"]
                deadline = time.monotonic() + timeout_s
                while time.monotonic() < deadline:
                    await asyncio.sleep(1.0)
                    hist = (await c.get(f"{self.base_url}/history/{prompt_id}")).json()
                    entry = hist.get(prompt_id)
                    if not entry:
                        continue
                    status = entry.get("status") or {}
                    if status.get("status_str") == "error":
                        raise ComfyError(f"ComfyUI error: {json.dumps(status.get('messages'))[:500]}")
                    for out in (entry.get("outputs") or {}).values():
                        for img in out.get("images") or []:
                            if img.get("type") == "output":
                                view = await c.get(f"{self.base_url}/view", params=img)
                                view.raise_for_status()
                                return view.content
                    if status.get("completed"):
                        raise ComfyError("Workflow finished without an output image.")
                raise ComfyError("Image generation timed out.")
        except httpx.HTTPError as e:
            raise ComfyError(f"Cannot reach ComfyUI at {self.base_url}: {e}") from e

    async def free(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as c:
                await c.post(f"{self.base_url}/free", json={"unload_models": True, "free_memory": True})
        except httpx.HTTPError:
            pass


# ---------- optional NSFW classifier ----------

class NsfwChecker:
    def __init__(self, enabled: bool, model: str):
        self.enabled = enabled
        self.model = model
        self._pipe: Any = None

    def _load(self) -> Any:
        if self._pipe is None:
            from transformers import pipeline  # type: ignore[import-not-found]

            self._pipe = pipeline("image-classification", model=self.model, device=-1)
        return self._pipe

    def is_nsfw(self, path: Path) -> bool:
        if not self.enabled:
            return False
        try:
            results = self._load()(str(path))
        except Exception as e:  # noqa: BLE001  classifier is best effort
            log.warning("NSFW classifier unavailable: %s", e)
            self.enabled = False
            return False
        return any(r["label"].lower() in ("nsfw", "porn", "hentai", "sexy") and r["score"] > 0.5 for r in results)


def blur_file(path: Path) -> None:
    with PILImage.open(path) as im:
        im.convert("RGB").filter(ImageFilter.GaussianBlur(48)).save(path, format="PNG")


# ---------- service ----------

class ImageService:
    def __init__(self, comfy: ComfyClient, llm: LLM, nsfw: NsfwChecker):
        self.comfy = comfy
        self.llm = llm
        self.nsfw = nsfw
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        with dbmod.new_session() as db:
            stale = db.exec(select(Image).where(Image.status.in_(["queued", "running"]))).all()  # type: ignore[attr-defined]
            for img in sorted(stale, key=lambda i: i.id or 0):
                img.status = "queued"
                db.add(img)
                self.queue.put_nowait(img.id)  # type: ignore[arg-type]
            db.commit()
        self._task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    def enqueue(self, image_id: int) -> None:
        self.queue.put_nowait(image_id)

    async def _worker(self) -> None:
        while True:
            image_id = await self.queue.get()
            try:
                await self.process(image_id)
            except Exception as e:  # noqa: BLE001  keep the worker alive
                log.exception("Image %s failed", image_id)
                with dbmod.new_session() as db:
                    img = db.get(Image, image_id)
                    if img:
                        img.status, img.error = "failed", str(e)[:500]
                        db.add(img)
                        db.commit()
            finally:
                self.queue.task_done()

    async def _scene_tags(self, img: Image, view: dict[str, Any], settings: dict[str, Any], style: str) -> str:
        if img.kind == "portrait":
            return PORTRAIT_HINT
        transcript = ""
        player = view["player_role"].get("default_name", "the player")
        if img.session_id:
            with dbmod.new_session() as db:
                game = db.get(GameSession, img.session_id)
                player = game.player_name if game else player
                q = select(Message).where(Message.session_id == img.session_id)
                if img.after_message_id:
                    q = q.where(Message.id <= img.after_message_id)
                msgs = db.exec(q.order_by(Message.id.desc()).limit(4)).all()  # type: ignore[union-attr]
            transcript = format_transcript([(m.role, m.content) for m in reversed(msgs)], view["name"], player)
        tag_style = "Danbooru-style tags" if style == "anime" else "short comma-separated phrases"
        messages = [
            {"role": "system", "content": "You turn roleplay scenes into Stable Diffusion prompts. "
             f"Reply with {tag_style} in English only. No sentences, no explanations."},
            {"role": "user", "content": (
                f"Character: {view['name']}. Fixed appearance (do not repeat): {view['appearance'].get('tags', '')}\n"
                f"Scene hint: {img.hint or '-'}\n"
                f"Recent story:\n{transcript or '-'}\n\n"
                f"Write 10-25 tags describing {view['name']} in the current moment: location, lighting, clothing, "
                f"pose, emotion, camera angle. Show only {view['name']}, not {player}."
            )},
        ]
        try:
            tags = await self.llm.complete(settings["llm_model"], messages, max_tokens=150, temperature=0.3)
        except LLMError as e:
            log.warning("Tag generation failed, using hint: %s", e)
            tags = img.hint
        return " ".join(tags.replace("\n", ", ").split())

    async def process(self, image_id: int) -> None:
        with dbmod.new_session() as db:
            img = db.get(Image, image_id)
            if img is None or img.status not in ("queued", "running"):
                return
            scenario = db.get(Scenario, img.scenario_id)
            if scenario is None:
                return
            settings = get_settings(db)
            game = db.get(GameSession, img.session_id) if img.session_id else None
            view = localize(scenario.card, game.language if game else "en")
            ref = db.get(Image, scenario.reference_image_id) if scenario.reference_image_id else None
            img.status = "running"
            db.add(img)
            db.commit()

        style = img.style
        if not img.prompt:
            tags = await self._scene_tags(img, view, settings, style)
            img.prompt, img.negative = compose_prompts(view["appearance"].get("tags", ""), tags, style, settings["nsfw"])

        if settings["unload_llm_for_images"]:
            await unload_ollama_model(config.ollama_url, settings["llm_model"])

        preset = STYLE_PRESETS[style]
        use_ref = img.kind == "scene" and ref is not None and ref.filename and (config.images_dir / ref.filename).exists()
        width, height = PORTRAIT_SIZE if img.kind == "portrait" else SCENE_SIZE
        values: dict[str, Any] = {
            "POSITIVE": img.prompt, "NEGATIVE": img.negative, "SEED": img.seed,
            "CHECKPOINT": settings[f"checkpoint_{style}"], "WIDTH": width, "HEIGHT": height,
            "STEPS": preset["steps"], "CFG": preset["cfg"], "SAMPLER": preset["sampler"], "SCHEDULER": preset["scheduler"],
        }
        if use_ref:
            assert ref is not None and ref.filename
            values["REFERENCE"] = await self.comfy.upload_image(config.images_dir / ref.filename, f"rpc_ref_{ref.id}{Path(ref.filename).suffix}")
        wf = fill_workflow(load_workflow("scene_ipadapter" if use_ref else "portrait"), values)
        lora = view["appearance"].get("lora")
        if lora:
            wf = add_lora(wf, str(lora))

        data = await self.comfy.run(wf, config.image_timeout_s)
        if settings["unload_llm_for_images"]:
            await self.comfy.free()

        config.images_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{img.id}.png"
        path = config.images_dir / filename
        path.write_bytes(data)
        blurred = False
        if not settings["nsfw"] and await asyncio.to_thread(self.nsfw.is_nsfw, path):
            await asyncio.to_thread(blur_file, path)
            blurred = True

        with dbmod.new_session() as db:
            row = db.get(Image, image_id)
            if row is None:  # deleted while generating
                path.unlink(missing_ok=True)
                return
            row.prompt, row.negative = img.prompt, img.negative
            row.status, row.filename, row.blurred, row.error = "done", filename, blurred, None
            db.add(row)
            if row.kind == "portrait" and not blurred:
                sc = db.get(Scenario, row.scenario_id)
                if sc:
                    sc.reference_image_id = row.id
                    db.add(sc)
            db.commit()


def new_seed() -> int:
    return random.randint(1, 2**31 - 1)
