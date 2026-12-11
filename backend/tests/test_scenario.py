"""One full playthrough, end to end through the HTTP API: story, text turns, every kind of picture, edits and saves.

Runs on the fake LLM and fake ComfyUI from conftest, so it is fast and deterministic. tests/test_live.py plays the
same kind of story against the real Ollama and ComfyUI.
"""

from fastapi.testclient import TestClient

from app.images import SHOTS

from .conftest import FakeComfy, FakeLLM, sse_events
from .test_api import wait_images_done


def latent_size(workflow: dict) -> tuple[int, int]:
    node = next(n for n in workflow.values() if n["class_type"] == "EmptyLatentImage")
    return node["inputs"]["width"], node["inputs"]["height"]


def uses_face_reference(workflow: dict) -> bool:
    return any(n["class_type"] == "IPAdapter" for n in workflow.values())


def turn(client: TestClient, session_id: int, text: str) -> list[tuple[str, dict]]:
    r = client.post(f"/api/sessions/{session_id}/messages", json={"content": text})
    assert r.status_code == 200, r.text
    events = sse_events(r.text)
    assert not any(e == "error" for e, _ in events), events
    return events


def test_full_playthrough(client: TestClient, fake_llm: FakeLLM, fake_comfy: FakeComfy) -> None:
    # ---- pick a story and start it ----
    library = client.get("/api/scenarios").json()
    assert any(s["id"] == "mira" for s in library)
    story = client.get("/api/scenarios/mira").json()
    assert story["scenario"] and story["first_mes"] and story["sessions"] == []

    game = client.post("/api/sessions", json={"scenario_id": "mira", "player_name": "Alex"}).json()
    sid = game["id"]
    assert game["messages"][0]["role"] == "assistant"  # the story opens with the character's first message
    opening = wait_images_done(client, sid)
    assert [i["status"] for i in opening] == ["done"]
    portrait_wf, opening_wf = fake_comfy.workflows[0], fake_comfy.workflows[1]
    assert latent_size(portrait_wf) == (832, 1216) and not uses_face_reference(portrait_wf)  # the portrait comes first
    assert uses_face_reference(opening_wf)  # then the opening scene keeps that face

    # ---- text turns: tokens stream, the reply is saved, mood follows the story ----
    fake_llm.mood = "tense"
    events = turn(client, sid, "*I sit at the counter.* Rough night?")
    names = [e for e, _ in events]
    assert names[0] == "user" and "token" in names and "done" in names
    assert ("mood", {"mood": "tense"}) in events
    reply = next(d for e, d in events if e == "done")
    assert reply["content"] == fake_llm.reply
    assert not any(e == "image" for e, _ in events)  # the director saw nothing worth a picture

    # ---- the model asks for a picture with the show_picture tool ----
    fake_llm.picture = {"moment": "Mira takes a selfie under the neon sign", "shot": "selfie"}
    fake_llm.shot = "selfie"
    events = turn(client, sid, "Send me a picture of you!")
    asked = next(d for e, d in events if e == "image")
    fake_llm.picture = None
    wait_images_done(client, sid)
    assert latent_size(fake_comfy.workflows[-1]) == SHOTS["selfie"]["size"]
    assert client.get(f"/api/images/{asked['id']}").json()["shot"] == "selfie"

    # ---- every kind of picture from the button, each with its own size and framing ----
    by_shot: dict[str, dict] = {}
    for shot in SHOTS:
        img = client.post(f"/api/sessions/{sid}/images", json={"shot": shot}).json()
        wait_images_done(client, sid)
        wf = fake_comfy.workflows[-1]
        done = client.get(f"/api/images/{img['id']}").json()
        by_shot[shot] = done
        assert done["status"] == "done" and done["shot"] == shot
        assert latent_size(wf) == SHOTS[shot]["size"], shot
        assert "multiple views" in done["negative"] and "comic" in done["negative"]  # one frame, never a collage
        if SHOTS[shot]["character"]:
            assert uses_face_reference(wf) and "solo" in done["prompt"], shot
        else:
            assert not uses_face_reference(wf) and "no humans" in done["prompt"] and "1girl" in done["negative"]
        assert client.get(done["url"]).status_code == 200
    assert len({tuple(SHOTS[s]["size"]) for s in SHOTS}) >= 4  # pictures really come in different sizes

    # Editing a picture's prompt keeps its shot.
    edited = client.post(f"/api/images/{by_shot['wide']['id']}/regenerate", json={"prompt": "harbor at dawn, fog"}).json()
    wait_images_done(client, sid)
    assert edited["shot"] == "wide" and latent_size(fake_comfy.workflows[-1]) == SHOTS["wide"]["size"]

    # ---- writing help, edits, regenerate, continue ----
    improved = client.post(f"/api/sessions/{sid}/improve", json={"text": "i ask for cofee"}).json()["text"]
    assert improved and "cofee" not in improved
    msgs = client.get(f"/api/sessions/{sid}").json()["messages"]
    last_reply = msgs[-1]
    client.patch(f"/api/messages/{last_reply['id']}", json={"content": "*Mira smiles.* Fixed it."})
    assert client.get(f"/api/sessions/{sid}").json()["messages"][-1]["content"] == "*Mira smiles.* Fixed it."
    regen = sse_events(client.post(f"/api/sessions/{sid}/regenerate").text)
    assert any(e == "done" for e, _ in regen)

    # ---- per-chat setup and memory steer the next reply ----
    setup = client.get(f"/api/sessions/{sid}").json()["setup"]
    client.put(f"/api/sessions/{sid}/setup", json={**setup, "scenario": "A blackout hits the whole district."})
    client.put(f"/api/sessions/{sid}/memory", json={"summary": "Alex is a regular.", "facts": ["Alex hates thunder"]})
    turn(client, sid, "What now?")
    system = fake_llm.calls[[i for i, c in enumerate(fake_llm.calls) if "blackout" in c[0]["content"]][-1]][0]["content"]
    assert "Alex hates thunder" in system and "Alex is a regular." in system

    # ---- switching the app language changes new replies, not the history ----
    before = client.get(f"/api/sessions/{sid}").json()["messages"]
    client.put("/api/settings", json={"language": "uk"})
    turn(client, sid, "Привіт")
    assert any("Ukrainian" in c[0]["content"] for c in fake_llm.calls[-4:])
    after = client.get(f"/api/sessions/{sid}").json()["messages"]
    assert [m["content"] for m in after[: len(before)]] == [m["content"] for m in before]

    # ---- deleting from a message removes it, everything after it, and their pictures ----
    cut = after[3]
    client.delete(f"/api/messages/{cut['id']}")
    state = client.get(f"/api/sessions/{sid}").json()
    assert [m["id"] for m in state["messages"]] == [m["id"] for m in after[:3]]
    assert all(i["after_message_id"] is None or i["after_message_id"] < cut["id"] for i in state["images"])

    # ---- the save shows up everywhere and the gallery keeps the pictures ----
    recent = client.get("/api/sessions").json()
    assert recent[0]["id"] == sid and recent[0]["character_name"]
    assert client.get("/api/scenarios/mira").json()["sessions"][0]["id"] == sid
    gallery = client.get("/api/scenarios/mira/gallery").json()
    assert any(g["is_reference"] for g in gallery) and len(gallery) >= 2
