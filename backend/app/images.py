"""Scene images via ComfyUI: prompt building, workflow templating, and a single-worker GPU queue."""

import asyncio
import copy
import json
import logging
import random
import re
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
from .llm import LLM, LLMError, parse_json_object, unload_ollama_model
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

# Camera shots for scene pictures. Each has its own SDXL-native size and framing tags; "place" shows no one,
# so it skips the character's appearance and the face reference.
SHOTS: dict[str, dict[str, Any]] = {
    "selfie": {"size": (832, 1216), "tags": "selfie, holding phone, arm up, looking at viewer, upper body, from above", "character": True},
    "closeup": {"size": (896, 1152), "tags": "close-up, face focus, upper body", "character": True},
    "medium": {"size": (1216, 832), "tags": "cowboy shot, detailed background", "character": True},
    "full": {"size": (832, 1216), "tags": "full body, detailed background", "character": True},
    "wide": {"size": (1344, 768), "tags": "wide shot, from a distance, scenery, detailed background", "character": True},
    "place": {"size": (1344, 768), "tags": "scenery, no humans, detailed background, establishing shot", "character": False},
}
DEFAULT_SHOT = "medium"
# SDXL anime checkpoints like to tile several frames into one picture; keep every scene a single shot.
SINGLE_FRAME_NEGATIVE = (
    "multiple views, comic, 4koma, manga panels, panels, collage, split screen, grid, border, frame, inset, "
    "multiple angles, reference sheet, character sheet, speech bubble"
)
NO_PEOPLE_NEGATIVE = "1girl, 1boy, person, people, human, character, face"
_PERSON_TAG = re.compile(
    r"\b(?:\d+\s*(?:girls?|boys?|others?)|solo|girls?|boys?|woman|women|man|men|person|people|looking at viewer|"
    r"standing|sitting|leaning|kneeling|lying|posing|smil\w*|blush\w*|gaz\w*|hair|eyes|face|expression|holding|wearing|"
    r"apron|dress|shirt|pov)\b",
    re.IGNORECASE,
)


# Card appearance mixes who the character is (hair, eyes, horns) with what they wear, carry and how they look.
# In a scene the story decides the outfit and the expression, so only identity tags are always kept.
_OUTFIT_TAG = re.compile(
    r"\b(?:dress|gown|robes?|shirt|blouse|apron|suit|jacket|coat|cloak|hoodie|kimono|hanfu|yukata|uniform|jumpsuit|"
    r"tank top|shorts|skirt|pants|jeans|breastplate|armou?r|scarf|hat|choker|cravat|tie|sleeves|lingerie|bra|panties|"
    r"bikini|swimsuit|clothes|clothing|techwear|sweater|cardigan|vest|boots|gloves|stockings|thighhighs|holster|"
    r"sword|katana|fan|pistols?|guns?|talismans?|cigarette|staff|office lady|noble lady|pilot|samurai|wizard|captain)\b",
    re.IGNORECASE,
)
_EXPRESSION_TAG = re.compile(r"\b(?:smil\w*|smirk\w*|grin\w*|frown\w*|blush\w*|pout\w*|expression)\b", re.IGNORECASE)
USUAL_CLOTHING = ("", "usual", "same", "default", "unchanged", "none")


def split_appearance(tags: str) -> tuple[str, str]:
    """Split card appearance tags into (identity, usual outfit and props). Expression tags are dropped."""
    identity: list[str] = []
    outfit: list[str] = []
    for tag in (t.strip() for t in tags.split(",")):
        if not tag or _EXPRESSION_TAG.search(tag):
            continue
        (outfit if _OUTFIT_TAG.search(tag) else identity).append(tag)
    return ", ".join(identity), ", ".join(outfit)


def _tags(text: str) -> list[str]:
    return [" ".join(t.split()) for t in text.split(",") if t.strip()]


_SAFETY_TAGS = {t.lower() for t in _tags(SAFETY_NEGATIVE)}


def split_negative(negative: str) -> tuple[str, str]:
    """Split a negative prompt into (editable, locked).

    Only the adults-only tags from safety_negative.txt are locked; everything else, NSFW tags included, is the player's.
    """
    editable = [t for t in _tags(negative) if t.lower() not in _SAFETY_TAGS]
    return ", ".join(editable), SAFETY_NEGATIVE


# Putting "adult" or "mature woman" into the negative prompt would push pictures away from adults and undo the
# locked tags from the other side, so such tags are dropped from the player's negative.
_ADULT_SIGNAL_TAG = re.compile(
    r"(?<![a-z])(?:adults?|mature|grown ?ups?|grown|woman|women|man|men|lady|ladies|milf|aged|older|old|elderly|"
    r"middle aged|curvy|voluptuous|large breasts|huge breasts|tall)(?![a-z])",
)


def _normalize_tag(tag: str) -> str:
    """Compare tags the way the model reads them: "(Mature_Female:1.3)" and "mature female" are the same tag."""
    t = tag.lower()
    t = re.sub(r":\s*[\d.]+", " ", t)  # weights like :1.3
    t = re.sub(r"[_\-()\[\]{}<>\\|/]+", " ", t)  # Danbooru underscores, hyphens, emphasis brackets
    t = re.sub(r"\d+", " ", t)  # 1girl -> girl, 30yo -> yo
    return " ".join(t.split())


def with_locked_negative(editable: str) -> str:
    """The player's negative prompt plus the adults-only tags, which are always added."""
    safety = {_normalize_tag(t) for t in _SAFETY_TAGS}
    kept = []
    for t in _tags(editable):
        norm = _normalize_tag(t)
        if norm in safety or _ADULT_SIGNAL_TAG.search(norm):
            continue
        kept.append(t)
    return ", ".join([*kept, SAFETY_NEGATIVE])


def shot_of(name: str | None) -> str:
    return name if name in SHOTS else DEFAULT_SHOT


def image_size(kind: str, shot: str | None) -> tuple[int, int]:
    return PORTRAIT_SIZE if kind == "portrait" else SHOTS[shot_of(shot)]["size"]


def resolve_style(setting_style: str, scenario_style: str | None) -> str:
    if setting_style in STYLE_PRESETS:
        return setting_style
    return scenario_style if scenario_style in STYLE_PRESETS else "anime"


def compose_prompts(
    appearance_tags: str, scene_tags: str, style: str, nsfw: bool, shot: str | None = None, clothing: str | None = None
) -> tuple[str, str]:
    """Build positive/negative prompts. Order matters to SDXL: quality, framing, who, what they wear, then the moment.

    `shot` is set for scene pictures only; portraits keep the full card appearance. In a scene the card's usual outfit
    is used only while the story has not changed it (`clothing` empty or "usual"), and card expressions never override
    the moment's.
    """
    preset = STYLE_PRESETS[style]
    extra_negative: list[str] = []
    framing: list[str] = []
    if shot is not None:
        spec = SHOTS[shot_of(shot)]
        framing = [spec["tags"]]
        extra_negative.append(SINGLE_FRAME_NEGATIVE)
        if spec["character"]:
            framing.append("solo")
            identity, outfit = split_appearance(appearance_tags)
            worn = outfit if (clothing or "").strip().lower() in USUAL_CLOTHING else clothing
            # "no dress" in a positive prompt still pulls a dress in: move removed pieces to the negative prompt.
            kept = [t.strip() for t in worn.split(",") if t.strip()]
            removed = [t[3:].strip() for t in kept if t.lower().startswith("no ")]
            worn = ", ".join(t for t in kept if not t.lower().startswith("no "))
            if removed:
                extra_negative.append(", ".join(removed))
            appearance_tags = ", ".join(t for t in (identity, worn) if t)
        else:
            appearance_tags = ""
            extra_negative.append(NO_PEOPLE_NEGATIVE)
            # The storyboard model sometimes still lists the character; a place picture has nobody in it.
            scene_tags = ",".join(t for t in scene_tags.split(",") if not _PERSON_TAG.search(t.replace("_", " ")))
    parts = [SAFETY_POSITIVE, preset["positive"], *framing, appearance_tags, sanitize_image_prompt(scene_tags)]
    seen: set[str] = set()
    tags: list[str] = []
    for tag in ",".join(parts).split(","):
        tag = " ".join(tag.replace("_", " ").split())  # Danbooru "short_hair" == "short hair"
        if tag and tag.lower() not in seen:  # dedupe so re-applying presets to an edited prompt is idempotent
            seen.add(tag.lower())
            tags.append(tag)
    positive = ", ".join(tags)
    negative = ", ".join([preset["negative"], *extra_negative, SAFETY_NEGATIVE, *([] if nsfw else [NSFW_NEGATIVE])])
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

    async def list_checkpoints(self) -> list[str]:
        """Checkpoint files ComfyUI can load (models/checkpoints)."""
        async with httpx.AsyncClient(timeout=10.0) as c:
            resp = await c.get(f"{self.base_url}/object_info/CheckpointLoaderSimple")
            resp.raise_for_status()
            return list(resp.json()["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0])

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

    async def _scene_plan(
        self, img: Image, view: dict[str, Any], settings: dict[str, Any], style: str
    ) -> tuple[str, str, str]:
        """Pick a camera shot for this moment and describe it. Returns (shot, tags, clothing)."""
        if img.kind == "portrait":
            return "", PORTRAIT_HINT, ""
        context, moment, summary, previous_shot = "", "", "", ""
        name = view["name"]
        player = view["player_role"].get("default_name", "the player")
        if img.session_id:
            with dbmod.new_session() as db:
                game = db.get(GameSession, img.session_id)
                if game:
                    player, summary = game.player_name, game.summary
                q = select(Message).where(Message.session_id == img.session_id)
                if img.after_message_id:
                    q = q.where(Message.id <= img.after_message_id)
                msgs = list(reversed(db.exec(q.order_by(Message.id.desc()).limit(7)).all()))  # type: ignore[union-attr]
                prev = db.exec(
                    select(Image).where(Image.session_id == img.session_id, Image.kind == "scene", Image.id != img.id, Image.shot != "")
                    .order_by(Image.id.desc())  # type: ignore[union-attr]
                ).first()
                previous_shot = prev.shot if prev else ""
            if msgs:
                last = msgs[-1]
                moment = format_transcript([(last.role, last.content)], name, player)
                context = format_transcript([(m.role, m.content) for m in msgs[:-1]], name, player)
        identity, outfit = split_appearance(view["appearance"].get("tags", ""))
        if img.shot in SHOTS:
            shots_rule = f'The shot is fixed: "{img.shot}".'
        else:
            shots_rule = (
                "Pick the shot that tells this moment best:\n"
                f"- selfie: {name} takes a photo of themself or sends a selfie\n"
                f"- closeup: a face and emotion moment: a confession, a whisper, tears, a kiss, a tense stare\n"
                f"- medium: {name} doing something in the place, waist up, the surroundings visible\n"
                f"- full: the whole figure matters: an outfit, walking, dancing, fighting, lying down\n"
                f"- wide: {name} small in a big place: arriving somewhere new, a landscape, a crowd\n"
                f"- place: only the place, nobody in it: a new location is described, {name} is not there, "
                "or a room or object matters more than the people\n"
                + (f'The previous picture was "{previous_shot}"; prefer a different shot unless the moment clearly calls for it.\n' if previous_shot else "")
            )
        tag_style = "Danbooru-style tags" if style == "anime" else "short comma-separated phrases"
        messages = [
            {"role": "system", "content": "You are a storyboard artist for an illustrated roleplay. You choose the camera shot for one "
             "picture and write its Stable Diffusion prompt from what is happening NOW. Reply with a single JSON object only."},
            {"role": "user", "content": (
                f"Character: {name}. Identity, already in the prompt (do not repeat): {identity or '-'}\n"
                f"{name}'s usual outfit: {outfit or '-'}\n"
                f"Original premise (may be outdated: where the recent story differs, the recent story wins): "
                f"{view.get('scenario', '')[:400] or '-'}\n"
                f"Story so far: {summary[:600] or '-'}\n"
                f"Scene note: {img.hint or '-'}\n"
                f"Earlier messages:\n{context or '-'}\n\n"
                f"THE MOMENT TO DRAW (the last message):\n{moment or '-'}\n\n"
                f"{shots_rule}\n"
                "Work out from the story where they are now, what time it is, what " + name + " is wearing now and doing right now. "
                "Reply as JSON:\n"
                '{"shot": "selfie|closeup|medium|full|wide|place", '
                f'"clothing": "what {name} is wearing at this moment as English tags, from the story; \'usual\' if the story did not change it", '
                f'"tags": "12-25 English {tag_style} for exactly this moment, most important first: what {name} is doing, pose, '
                "facial expression, gaze, hands and held objects; then the current place, furniture and objects, time of day, "
                "lighting, weather. For place: the room or landscape, notable objects, time of day, lighting, atmosphere. "
                f"Draw only what the story says is there now. Never draw {player}; use pov if {player}'s presence matters, "
                'for example pov, hand holding."}'
            )},
        ]
        raw = ""
        for attempt in (1, 2):  # one retry: a missed plan would paint the character with no moment at all
            try:
                raw = await self.llm.complete(settings["llm_model"], messages, max_tokens=300, temperature=0.4)
            except LLMError as e:
                log.warning("Scene planning failed (attempt %d): %s", attempt, e)
                continue
            if raw.strip():
                break
        plan = parse_json_object(raw)
        if plan:
            shot, tags, clothing = str(plan.get("shot") or ""), str(plan.get("tags") or ""), str(plan.get("clothing") or "")
        else:
            shot, tags, clothing = "", raw, ""  # a model that ignored the JSON format still gave usable tags
        shot = img.shot if img.shot in SHOTS else shot_of(shot.strip().lower())
        tags = " ".join(tags.replace("\n", ", ").split()) or img.hint
        return shot, tags, " ".join(clothing.split())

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
            for field in ("scenario", "description", "personality"):  # this chat's own setup rewrites, as in the story
                if game and (custom := getattr(game, f"setup_{field}")):
                    view[field] = custom
            ref = db.get(Image, scenario.reference_image_id) if scenario.reference_image_id else None
            img.status = "running"
            db.add(img)
            db.commit()

        style = img.style
        if not img.prompt:
            shot, tags, clothing = await self._scene_plan(img, view, settings, style)
            if img.kind == "scene":
                img.shot = shot
            img.prompt, img.negative = compose_prompts(
                view["appearance"].get("tags", ""), tags, style, settings["nsfw"],
                shot=img.shot if img.kind == "scene" else None, clothing=clothing,
            )

        if settings["unload_llm_for_images"]:
            await unload_ollama_model(config.ollama_url, settings["llm_model"])

        preset = STYLE_PRESETS[style]
        shows_character = img.kind == "portrait" or SHOTS[shot_of(img.shot)]["character"]
        use_ref = img.kind == "scene" and shows_character and ref is not None and ref.filename and (config.images_dir / ref.filename).exists()
        width, height = image_size(img.kind, img.shot)
        values: dict[str, Any] = {
            "POSITIVE": img.prompt, "NEGATIVE": img.negative, "SEED": img.seed,
            "CHECKPOINT": img.checkpoint or settings[f"checkpoint_{style}"], "WIDTH": width, "HEIGHT": height,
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
            row.prompt, row.negative, row.shot = img.prompt, img.negative, img.shot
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
