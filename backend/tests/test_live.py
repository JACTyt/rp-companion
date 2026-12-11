"""Live playthrough against the real Ollama and ComfyUI. Skipped unless RPC_LIVE=1.

    RPC_LIVE=1 .venv/Scripts/python -m pytest tests/test_live.py -s

It plays one story in a temporary data folder (your saves are never touched), with the model and checkpoints from
your own settings, and paints every kind of picture: a portrait, the opening scene, whatever the model asks for with
the show_picture tool, and each camera shot. The pictures are copied to RPC_LIVE_OUT (default: a temp folder,
printed at the end) so you can look at them. Expect it to take several minutes.
"""

import json
import os
import shutil
import sqlite3
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image as PILImage

from app import db as dbmod
from app.config import config
from app.images import SHOTS
from app.main import create_app

from .conftest import sse_events

pytestmark = pytest.mark.skipif(os.environ.get("RPC_LIVE") != "1", reason="live test: set RPC_LIVE=1 (needs Ollama and ComfyUI)")

IMAGE_TIMEOUT_S = 900
PLAYER_LINES = [
    "*I push the door open, shaking rain off my coat.* Still open? I could use something warm.",
    "*I sit at the counter and watch you work.* You look like you've had a long night. What happened?",
    "Hey, take a selfie with the neon sign behind you and send it to me. I want to remember this place.",
]


def own_settings() -> dict:
    """The model, style and checkpoints you play with, read from your real database without changing it."""
    path = config.data_dir / "rp_companion.db"
    keys = ("llm_model", "style", "checkpoint_anime", "checkpoint_realistic", "nsfw", "unload_llm_for_images")
    if not path.exists():
        return {}
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as con:
        rows = con.execute("SELECT key, value FROM setting").fetchall()
    return {k: json.loads(v) for k, v in rows if k in keys}


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    settings = own_settings()
    monkeypatch.setattr(config, "data_dir", tmp_path)
    monkeypatch.setattr(config, "local_scenarios_dir", tmp_path / "local")
    dbmod.init_engine(f"sqlite:///{tmp_path / 'live.db'}")
    with TestClient(create_app()) as c:
        if settings:
            if settings.get("nsfw"):
                settings["confirm_adult"] = True
            r = c.put("/api/settings", json=settings)
            assert r.status_code == 200, r.text
        c.put("/api/settings", json={"auto_images": True, "language": "en"})
        yield c


def wait_done(client: TestClient, image_ids: list[int]) -> list[dict]:
    deadline = time.time() + IMAGE_TIMEOUT_S
    while time.time() < deadline:
        imgs = [client.get(f"/api/images/{i}").json() for i in image_ids]
        if all(i["status"] in ("done", "failed") for i in imgs):
            return imgs
        time.sleep(2)
    raise AssertionError(f"images {image_ids} not finished in {IMAGE_TIMEOUT_S}s")


def test_live_playthrough(live: TestClient) -> None:
    out = Path(os.environ.get("RPC_LIVE_OUT") or tempfile.mkdtemp(prefix="rpc-live-"))
    out.mkdir(parents=True, exist_ok=True)
    health = live.get("/api/health").json()
    assert health["llm"]["ok"] and health["llm"]["model_available"], health
    assert health["comfyui"]["ok"], health

    # Portrait first, so every later scene has a face to keep.
    portrait = live.post("/api/scenarios/mira/portrait").json()
    pics: dict[str, dict] = {"portrait": wait_done(live, [portrait["id"]])[0]}

    game = live.post("/api/sessions", json={"scenario_id": "mira", "player_name": "Alex"}).json()
    sid = game["id"]
    assert game["messages"][0]["content"].strip()
    opening = live.get(f"/api/sessions/{sid}").json()["images"]
    if opening:
        pics["opening"] = wait_done(live, [opening[0]["id"]])[0]

    # Real text turns. The model may call show_picture on its own; the selfie request invites it to.
    asked: list[int] = []
    for line in PLAYER_LINES:
        events = sse_events(live.post(f"/api/sessions/{sid}/messages", json={"content": line}).text)
        errors = [d for e, d in events if e == "error"]
        assert not errors, errors
        reply = next(d for e, d in events if e == "done")
        assert len(reply["content"].strip()) > 20
        asked += [d["id"] for e, d in events if e == "image"]
        print(f"\n[player] {line}\n[mira] {reply['content'][:300]}")
    for i, img in enumerate(wait_done(live, asked) if asked else []):
        pics[f"asked-{i + 1}-{img['shot']}"] = img
    print(f"\nThe model asked for {len(asked)} picture(s) with the show_picture tool.")

    # Every camera shot from the button.
    for shot in SHOTS:
        img = live.post(f"/api/sessions/{sid}/images", json={"shot": shot}).json()
        pics[shot] = wait_done(live, [img["id"]])[0]

    failed = {k: v.get("error") for k, v in pics.items() if v["status"] != "done"}
    assert not failed, failed
    for name, img in pics.items():
        path = config.images_dir / f"{img['id']}.png"
        with PILImage.open(path) as im:
            size = im.size
        if img["kind"] == "scene" and img["shot"]:
            assert size == SHOTS[img["shot"]]["size"], (name, size)
        shutil.copyfile(path, out / f"{name}.png")
        print(f"{name:>16}: {size[0]}x{size[1]}  {img['prompt'][:140]}")
    print(f"\nPictures saved to {out}")
