import json
import time

from fastapi.testclient import TestClient

from app import engine as engine_mod

from .conftest import FakeComfy, FakeLLM, sse_events


def wait_images_done(client: TestClient, session_id: int, timeout: float = 5.0) -> list[dict]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        imgs = client.get(f"/api/sessions/{session_id}").json()["images"]
        if imgs and all(i["status"] in ("done", "failed") for i in imgs):
            return imgs
        time.sleep(0.05)
    raise AssertionError("images not finished")


def start(client: TestClient, lang: str = "en") -> dict:
    r = client.post("/api/sessions", json={"scenario_id": "mira", "player_name": "Alex", "language": lang})
    assert r.status_code == 200, r.text
    return r.json()


def test_library_lists_bundled_localized(client: TestClient) -> None:
    names = {s["id"]: s["name"] for s in client.get("/api/scenarios?lang=uk").json()}
    assert names["mira"] == "Міра" and len(names) >= 3
    detail = client.get("/api/scenarios/mira?lang=ru").json()
    assert detail["player_role"]["default_name"] == "Александр"


def test_full_turn_flow(client: TestClient, fake_llm: FakeLLM, fake_comfy: FakeComfy) -> None:
    game = start(client)
    assert game["messages"][0]["role"] == "assistant" and "Alex" not in game["messages"][0]["content"][:0]
    imgs = wait_images_done(client, game["id"])
    assert [i["status"] for i in imgs] == ["done"]
    # first run generated a portrait (reference), then a scene using IP-Adapter with it
    assert len(fake_comfy.workflows) == 2
    assert any(n["class_type"] == "IPAdapter" for n in fake_comfy.workflows[1].values())
    assert client.get(imgs[0]["url"]).status_code == 200
    assert client.get("/api/scenarios/mira").json()["portrait_url"]

    fake_llm.reply = "*Mira slides a cup over.* On the house.\n\nAlex: wow thanks"
    fake_llm.beat_done = True
    r = client.post(f"/api/sessions/{game['id']}/messages", json={"content": "Can I get a coffee?"})
    events = sse_events(r.text)
    kinds = [e for e, _ in events]
    assert kinds[0] == "user" and "token" in kinds and kinds[-1] == "end"
    done = next(d for e, d in events if e == "done")
    assert done["content"] == "*Mira slides a cup over.* On the house."
    beat = next(d for e, d in events if e == "beat")
    assert beat == {"advanced": True, "beat_index": 1, "total": 4}
    assert "image" not in kinds  # throttled: fewer than 5 turns since the start image

    state = client.get(f"/api/sessions/{game['id']}").json()
    assert state["beat_index"] == 1 and len(state["messages"]) == 3

    # regenerate replaces the last reply without advancing beats again
    fake_llm.reply = "*She shrugs.* Free, this once."
    events = sse_events(client.post(f"/api/sessions/{game['id']}/regenerate").text)
    assert next(d for e, d in events if e == "done")["content"] == "*She shrugs.* Free, this once."
    state = client.get(f"/api/sessions/{game['id']}").json()
    assert len(state["messages"]) == 3 and state["beat_index"] == 1

    # deleting from the player's message rolls the beat back
    user_msg = state["messages"][1]
    assert client.delete(f"/api/messages/{user_msg['id']}").status_code == 204
    state = client.get(f"/api/sessions/{game['id']}").json()
    assert len(state["messages"]) == 1 and state["beat_index"] == 0


def test_auto_image_on_beat_after_enough_turns(client: TestClient, fake_llm: FakeLLM) -> None:
    game = start(client)
    wait_images_done(client, game["id"])
    for _ in range(4):
        client.post(f"/api/sessions/{game['id']}/messages", json={"content": "..."})
    fake_llm.beat_done = True
    events = sse_events(client.post(f"/api/sessions/{game['id']}/messages", json={"content": "!"}).text)
    assert any(e == "image" for e, _ in events)


def test_memory_edit_and_auto_summary(client: TestClient, fake_llm: FakeLLM, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(engine_mod, "SUMMARY_EVERY", 2)
    monkeypatch.setattr(engine_mod, "KEEP_RECENT", 2)
    game = start(client)
    r = client.put(f"/api/sessions/{game['id']}/memory", json={"summary": "x", "facts": ["a", " ", "b"]})
    assert r.json() == {"summary": "x", "facts": ["a", "b"]}
    for _ in range(2):
        client.post(f"/api/sessions/{game['id']}/messages", json={"content": "hello"})
    deadline = time.time() + 3
    while time.time() < deadline and client.get(f"/api/sessions/{game['id']}/memory").json()["summary"] == "x":
        time.sleep(0.05)
    mem = client.get(f"/api/sessions/{game['id']}/memory").json()
    assert mem["summary"] == "They met in the rain." and "Mira owns the cafe" in mem["facts"]
    # the memory reaches the next prompt
    client.post(f"/api/sessions/{game['id']}/messages", json={"content": "and?"})
    system = next(c for c in reversed(fake_llm.calls) if c[0]["content"].startswith("You are Mira"))[0]["content"]
    assert "They met in the rain." in system


def test_manual_image_with_edited_prompt(client: TestClient, fake_comfy: FakeComfy) -> None:
    game = start(client)
    wait_images_done(client, game["id"])
    bad = client.post(f"/api/sessions/{game['id']}/images", json={"prompt": "Taylor Swift in a cafe"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "prompt_real_person"
    ok = client.post(f"/api/sessions/{game['id']}/images", json={"prompt": "rooftop, sunset"})
    assert ok.status_code == 200
    imgs = wait_images_done(client, game["id"])
    assert "rooftop, sunset" in imgs[-1]["prompt"]
    regen = client.post(f"/api/images/{imgs[-1]['id']}/regenerate", json={})
    assert regen.status_code == 200
    imgs = wait_images_done(client, game["id"])
    assert len(imgs) == 2 and imgs[-1]["id"] == regen.json()["id"]


def test_settings_nsfw_requires_adult_confirmation(client: TestClient) -> None:
    assert client.put("/api/settings", json={"nsfw": True}).status_code == 400
    r = client.put("/api/settings", json={"nsfw": True, "confirm_adult": True, "language": "uk"})
    assert r.json()["nsfw"] is True and r.json()["language"] == "uk"
    assert client.put("/api/settings", json={"language": "de"}).status_code == 422


def test_import_flow(client: TestClient) -> None:
    card = {"spec": "chara_card_v2", "spec_version": "2.0", "data": {"name": "Rin", "description": "A sellsword.", "first_mes": "Yo."}}
    files = {"file": ("rin.json", json.dumps(card), "application/json")}
    r = client.post("/api/scenarios/import", files=files)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "needs_info"
    r = client.post("/api/scenarios/import", files=files, data={"age": "15", "content_rating": "sfw"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "age_under_18"
    r = client.post("/api/scenarios/import", files=files, data={"age": "29", "content_rating": "nsfw"})
    assert r.status_code == 200 and r.json()["id"] == "rin"
    # NSFW scenarios are locked while NSFW mode is off
    assert client.post("/api/sessions", json={"scenario_id": "rin"}).status_code == 403
    assert client.delete("/api/scenarios/rin").status_code == 204
    assert client.delete("/api/scenarios/mira").status_code == 400


def test_health(client: TestClient) -> None:
    h = client.get("/api/health").json()
    assert h["llm"]["ok"] and h["llm"]["model_available"] and h["comfyui"]["ok"]
