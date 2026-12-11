import io
import json
import shutil
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image as PILImage

from app import db as dbmod
from app.config import config
from app.images import ComfyClient, ImageService, NsfwChecker
from app.llm import ToolCall, ToolsUnsupported
from app.main import create_app


class FakeLLM:
    def __init__(self) -> None:
        self.reply = "*Mira glances up.* Fine. Sit down."
        self.new_scene = False
        self.mood = "romantic"
        self.shot = "medium"
        self.clothing = "usual"
        self.tools_supported = True
        self.picture: dict[str, str] | None = None  # arguments of the show_picture call the director makes, None = no picture
        self.calls: list[list[dict[str, str]]] = []

    async def stream_chat(self, model: str, messages: list[dict[str, str]], **_: Any) -> AsyncIterator[str]:
        self.calls.append(messages)
        for i in range(0, len(self.reply), 7):
            yield self.reply[i : i + 7]

    async def complete(self, model: str, messages: list[dict[str, str]], **_: Any) -> str:
        self.calls.append(messages)
        system = messages[0]["content"]
        if "storyboard artist" in system:
            return json.dumps({"shot": self.shot, "clothing": self.clothing, "tags": "cafe interior, night, rain, warm light"})
        if "story analyst" in system:
            return json.dumps({"new_scene": self.new_scene, "mood": self.mood, "scene": "at the counter, smiling"})
        if "editor for a roleplay" in system:
            return '"*sits down at the counter* Could I get a coffee, please?"'
        if "memory" in system:
            return '```json\n{"summary": "They met in the rain.", "new_facts": ["Mira owns the cafe"]}\n```'
        return "cafe interior, night, rain, warm light"

    async def complete_tools(self, model: str, messages: list[dict[str, str]], tools: list[dict[str, Any]], **_: Any) -> tuple[str, list[ToolCall]]:
        self.calls.append(messages)
        if not self.tools_supported:
            raise ToolsUnsupported("model does not support tools")
        if self.picture is None:
            return "none", []
        return "", [ToolCall(name="show_picture", arguments=dict(self.picture))]

    async def list_models(self) -> list[str]:
        return ["mistral-nemo:latest"]


class FakeComfy(ComfyClient):
    def __init__(self) -> None:
        super().__init__("http://fake")
        self.workflows: list[dict[str, Any]] = []

    async def ping(self) -> bool:
        return True

    async def upload_image(self, path: Path, name: str) -> str:
        return name

    async def list_checkpoints(self) -> list[str]:
        return ["illustrious.safetensors", "realistic.safetensors"]

    async def run(self, workflow: dict[str, Any], timeout_s: int) -> bytes:
        self.workflows.append(workflow)
        buf = io.BytesIO()
        PILImage.new("RGB", (8, 8), "purple").save(buf, format="PNG")
        return buf.getvalue()

    async def free(self) -> None:
        pass


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def fake_comfy() -> FakeComfy:
    return FakeComfy()


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: FakeLLM, fake_comfy: FakeComfy) -> Iterator[TestClient]:
    monkeypatch.setattr(config, "data_dir", tmp_path)
    monkeypatch.setattr(config, "local_scenarios_dir", tmp_path / "local")  # never load the developer's private cards
    # Cards only, without the shipped portraits, so tests exercise portrait generation.
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    for card in config.scenarios_dir.glob("*.json"):
        shutil.copyfile(card, scenarios / card.name)
    monkeypatch.setattr(config, "scenarios_dir", scenarios)
    dbmod.init_engine(f"sqlite:///{tmp_path / 'test.db'}")
    app = create_app()
    app.state.llm = fake_llm
    app.state.images = ImageService(fake_comfy, fake_llm, NsfwChecker(False, ""))
    with TestClient(app) as c:
        yield c
    dbmod.engine = None


def sse_events(text: str) -> list[tuple[str, Any]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((lines.get("event", ""), json.loads(lines.get("data", "{}"))))
    return events
