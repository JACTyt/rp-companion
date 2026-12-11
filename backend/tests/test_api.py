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

    assert game["mood"] == "romantic"  # guessed from the card's genres before any analysis

    fake_llm.reply = "*Mira slides a cup over.* On the house.\n\nAlex: wow thanks"
    fake_llm.new_scene = True
    fake_llm.mood = "sad"
    r = client.post(f"/api/sessions/{game['id']}/messages", json={"content": "Can I get a coffee?"})
    events = sse_events(r.text)
    kinds = [e for e, _ in events]
    assert kinds[0] == "user" and "token" in kinds and kinds[-1] == "end"
    done = next(d for e, d in events if e == "done")
    assert done["content"] == "*Mira slides a cup over.* On the house."
    assert next(d for e, d in events if e == "mood") == {"mood": "sad"}
    assert "image" not in kinds  # new scene, but throttled: fewer than 5 turns since the start image

    state = client.get(f"/api/sessions/{game['id']}").json()
    assert state["mood"] == "sad" and len(state["messages"]) == 3
    assert "beat_index" not in state

    # the same mood again is not re-sent; an unknown mood keeps the current one
    fake_llm.mood = "disco"
    events = sse_events(client.post(f"/api/sessions/{game['id']}/messages", json={"content": "Thanks."}).text)
    assert "mood" not in [e for e, _ in events]

    # regenerate replaces the last reply
    fake_llm.reply = "*She shrugs.* Free, this once."
    events = sse_events(client.post(f"/api/sessions/{game['id']}/regenerate").text)
    assert next(d for e, d in events if e == "done")["content"] == "*She shrugs.* Free, this once."
    state = client.get(f"/api/sessions/{game['id']}").json()
    assert len(state["messages"]) == 5

    user_msg = state["messages"][1]
    assert client.delete(f"/api/messages/{user_msg['id']}").status_code == 204
    state = client.get(f"/api/sessions/{game['id']}").json()
    assert len(state["messages"]) == 1


def test_model_asks_for_pictures_with_the_tool(client: TestClient, fake_llm: FakeLLM) -> None:
    game = start(client)
    wait_images_done(client, game["id"])
    events = sse_events(client.post(f"/api/sessions/{game['id']}/messages", json={"content": "Hi"}).text)
    assert not any(e == "image" for e, _ in events)  # the director saw nothing worth a picture

    fake_llm.picture = {"moment": "Mira snaps a selfie under the neon sign", "shot": "selfie"}
    events = sse_events(client.post(f"/api/sessions/{game['id']}/messages", json={"content": "Show me!"}).text)
    img = next(d for e, d in events if e == "image")
    director = next(c for c in fake_llm.calls if "picture director of an illustrated roleplay" in c[0]["content"])
    assert "Turns since the last picture" in director[1]["content"]

    # Right after a picture the director is not even asked, so pictures stay special.
    calls_before = len(fake_llm.calls)
    events = sse_events(client.post(f"/api/sessions/{game['id']}/messages", json={"content": "Again"}).text)
    assert not any(e == "image" for e, _ in events)
    assert not any("picture director" in c[0]["content"] for c in fake_llm.calls[calls_before:])

    imgs = wait_images_done(client, game["id"])
    asked = next(i for i in imgs if i["id"] == img["id"])
    board = next(c for c in reversed(fake_llm.calls) if "storyboard artist" in c[0]["content"])
    assert "Mira snaps a selfie under the neon sign" in board[1]["content"] and "Suggested shot: selfie" in board[1]["content"]
    assert asked["status"] == "done"


def test_auto_image_on_new_scene_without_tool_support(client: TestClient, fake_llm: FakeLLM) -> None:
    fake_llm.tools_supported = False
    game = start(client)
    wait_images_done(client, game["id"])
    for _ in range(4):
        client.post(f"/api/sessions/{game['id']}/messages", json={"content": "..."})
    events = sse_events(client.post(f"/api/sessions/{game['id']}/messages", json={"content": "?"}).text)
    assert not any(e == "image" for e, _ in events)  # enough turns, but the scene did not change
    fake_llm.new_scene = True
    events = sse_events(client.post(f"/api/sessions/{game['id']}/messages", json={"content": "!"}).text)
    assert any(e == "image" for e, _ in events)


def test_auto_image_every_eight_turns_without_scene_change(client: TestClient) -> None:
    game = start(client)
    wait_images_done(client, game["id"])
    kinds = []
    for _ in range(8):
        events = sse_events(client.post(f"/api/sessions/{game['id']}/messages", json={"content": "..."}).text)
        kinds.append(any(e == "image" for e, _ in events))
    assert kinds == [False] * 7 + [True]


def test_improve_text(client: TestClient, fake_llm: FakeLLM) -> None:
    game = start(client)
    r = client.post(f"/api/sessions/{game['id']}/improve", json={"text": "i sit down and ask for cofee"})
    assert r.status_code == 200 and r.json()["text"] == "*sits down at the counter* Could I get a coffee, please?"
    editor = fake_llm.calls[-1]
    assert "Alex" in editor[0]["content"] and "i sit down and ask for cofee" in editor[1]["content"]
    assert len(client.get(f"/api/sessions/{game['id']}").json()["messages"]) == 1  # nothing saved


def test_music_library_lists_user_tracks(client: TestClient, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from app.config import config

    monkeypatch.setattr(config, "music_dir", tmp_path / "music")
    (tmp_path / "music" / "tense").mkdir(parents=True)
    (tmp_path / "music" / "tense" / "chase.ogg").write_bytes(b"OggS")
    (tmp_path / "music" / "tense" / "notes.txt").write_text("x")
    lib = client.get("/api/music").json()
    assert "eerie" in lib["moods"] and lib["tracks"]["tense"] == ["/api/music/tense/chase.ogg"] and lib["tracks"]["calm"] == []
    assert client.get("/api/music/tense/chase.ogg").status_code == 200
    assert client.get("/api/music/tense/notes.txt").status_code == 404
    assert client.get("/api/music/tense/..%2F..%2Fsecret.ogg").status_code == 404
    assert client.get("/api/music/disco/chase.ogg").status_code == 404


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


def test_local_scenario_with_shipped_portrait(client: TestClient, fake_comfy: FakeComfy, tmp_path) -> None:
    import shutil
    from pathlib import Path

    from PIL import Image as PILImage

    from app.config import config
    from app.main import load_bundled_scenarios

    local = Path(config.local_scenarios_dir)
    local.mkdir(parents=True)
    card = json.loads((Path(config.scenarios_dir) / "mira.json").read_text(encoding="utf-8"))
    card["data"]["name"] = "Local Mira"
    (local / "local-mira.json").write_text(json.dumps(card), encoding="utf-8")
    PILImage.new("RGB", (8, 8), "red").save(local / "local-mira.png")
    load_bundled_scenarios()
    load_bundled_scenarios()  # idempotent: no second portrait row

    sc = client.get("/api/scenarios/local-mira").json()
    assert sc["name"] == "Local Mira" and sc["bundled"] and sc["portrait_url"]
    gallery = client.get("/api/scenarios/local-mira/gallery").json()
    assert len(gallery) == 1 and gallery[0]["is_reference"] and gallery[0]["kind"] == "portrait"

    # a shipped portrait is the IP-Adapter reference: starting a game only renders the opening scene
    r = client.post("/api/sessions", json={"scenario_id": "local-mira", "player_name": "Alex"})
    imgs = wait_images_done(client, r.json()["id"])
    assert [i["kind"] for i in imgs] == ["scene"]
    assert len(fake_comfy.workflows) == 1
    assert any(n.get("class_type") == "IPAdapter" for n in fake_comfy.workflows[0].values())
    shutil.rmtree(local)


def test_gallery_reference_and_recent_sessions(client: TestClient) -> None:
    game = start(client)
    wait_images_done(client, game["id"])
    gallery = client.get("/api/scenarios/mira/gallery").json()
    assert {i["kind"] for i in gallery} == {"portrait", "scene"}
    scene = next(i for i in gallery if i["kind"] == "scene")
    assert not scene["is_reference"]
    r = client.post(f"/api/scenarios/mira/reference/{scene['id']}")
    assert r.status_code == 200 and r.json()["portrait_url"].endswith(f"/{scene['id']}/file")
    assert client.post("/api/scenarios/voss/reference/" + str(scene["id"])).status_code == 400

    recent = client.get("/api/sessions").json()
    assert recent[0]["id"] == game["id"] and recent[0]["character_name"] == "Mira"
    assert recent[0]["last_message"] and recent[0]["mood"] == "romantic"


def test_chat_setup_rewrite_is_per_chat(client: TestClient, fake_llm: FakeLLM) -> None:
    game, other = start(client), start(client)
    original = client.get(f"/api/sessions/{game['id']}").json()["setup"]
    assert original["custom"] == [] and original["scenario"]

    premise = "A storm has trapped them inside the old library overnight."
    r = client.put(f"/api/sessions/{game['id']}/setup", json={**original, "scenario": premise})
    assert r.status_code == 200 and r.json()["custom"] == ["scenario"] and r.json()["scenario"] == premise
    assert client.get(f"/api/sessions/{other['id']}").json()["setup"]["scenario"] == original["scenario"]

    client.post(f"/api/sessions/{game['id']}/messages", json={"content": "Hello"})
    system = next(c[0]["content"] for c in fake_llm.calls if premise in c[0]["content"])
    assert original["scenario"][:40] not in system

    # Same text as the card (or empty) follows the card again.
    r = client.put(f"/api/sessions/{game['id']}/setup", json={**original, "scenario": ""})
    assert r.json()["custom"] == [] and r.json()["scenario"] == original["scenario"]

    unsafe = client.put(f"/api/sessions/{game['id']}/setup", json={**original, "scenario": "She is a 15-year-old student."})
    assert unsafe.status_code == 422


def test_edit_and_restore_story(client: TestClient) -> None:
    from app.main import load_bundled_scenarios

    shipped = client.get("/api/scenarios/mira?lang=en").json()
    r = client.put("/api/scenarios/mira", json={"lang": "en", "fields": {"tagline": "A new hook.", "scenario": "A new premise."}})
    assert r.status_code == 200, r.text
    assert r.json()["scenario"] == "A new premise." and r.json()["tagline"] == "A new hook." and r.json()["edited"]

    # A Ukrainian edit goes into the translation and leaves English alone.
    client.put("/api/scenarios/mira", json={"lang": "uk", "fields": {"scenario": "Нова передісторія."}})
    assert client.get("/api/scenarios/mira?lang=uk").json()["scenario"] == "Нова передісторія."
    assert client.get("/api/scenarios/mira?lang=en").json()["scenario"] == "A new premise."

    load_bundled_scenarios()  # a restart must not wipe the player's rewrite
    assert client.get("/api/scenarios/mira?lang=en").json()["scenario"] == "A new premise."

    r = client.post("/api/scenarios/mira/restore?lang=en")
    assert r.status_code == 200 and not r.json()["edited"] and r.json()["scenario"] == shipped["scenario"]

    bad = client.put("/api/scenarios/mira", json={"lang": "en", "fields": {"description": "A 16 year old girl."}})
    assert bad.status_code == 422


def test_chat_follows_app_language_without_rewriting_history(client: TestClient, fake_llm: FakeLLM) -> None:
    game = start(client, lang="uk")  # a per-chat language request is ignored: the app's language (English) wins
    opening = game["messages"][0]["content"]
    assert game["language"] == "en"

    client.put("/api/settings", json={"language": "uk"})
    client.post(f"/api/sessions/{game['id']}/messages", json={"content": "Привіт"})
    roleplay = [c for c in fake_llm.calls if "Ukrainian" in c[0]["content"]]
    assert roleplay, "the next reply must be written in the new app language"

    after = client.get(f"/api/sessions/{game['id']}").json()
    assert after["messages"][0]["content"] == opening  # history keeps its language
    assert after["language"] == "uk"


def _latent_size(workflow: dict) -> tuple[int, int]:
    node = next(n for n in workflow.values() if n["class_type"] == "EmptyLatentImage")
    return node["inputs"]["width"], node["inputs"]["height"]


def test_scene_shot_sets_size_framing_and_reference(client: TestClient, fake_llm: FakeLLM, fake_comfy: FakeComfy) -> None:
    game = start(client)
    wait_images_done(client, game["id"])  # portrait + opening scene

    fake_llm.shot = "selfie"
    client.post(f"/api/sessions/{game['id']}/images", json={})
    img = wait_images_done(client, game["id"])[-1]
    assert img["shot"] == "selfie" and "selfie" in img["prompt"] and "solo" in img["prompt"]
    assert "multiple views" in img["negative"] and "comic" in img["negative"]
    assert _latent_size(fake_comfy.workflows[-1]) == (832, 1216)
    assert any(n["class_type"] == "IPAdapter" for n in fake_comfy.workflows[-1].values())

    # The storyboard prompt offers the shots and asks for variety after a previous picture.
    board = next(c for c in reversed(fake_llm.calls) if "storyboard artist" in c[0]["content"])
    assert "selfie:" in board[1]["content"] and "place:" in board[1]["content"]

    fake_llm.shot = "place"
    client.post(f"/api/sessions/{game['id']}/images", json={})
    img = wait_images_done(client, game["id"])[-1]
    assert img["shot"] == "place" and "no humans" in img["prompt"] and "1girl" in img["negative"]
    assert _latent_size(fake_comfy.workflows[-1]) == (1344, 768)
    assert not any(n["class_type"] == "IPAdapter" for n in fake_comfy.workflows[-1].values())  # nobody to keep the face of

    # A shot picked by the player wins over the model's choice and survives regeneration.
    fake_llm.shot = "wide"
    client.post(f"/api/sessions/{game['id']}/images", json={"shot": "closeup"})
    img = wait_images_done(client, game["id"])[-1]
    assert img["shot"] == "closeup" and _latent_size(fake_comfy.workflows[-1]) == (896, 1152)
    again = client.post(f"/api/images/{img['id']}/regenerate", json={}).json()
    assert again["shot"] == "closeup"


def test_unstructured_storyboard_reply_still_draws(client: TestClient, fake_llm: FakeLLM, fake_comfy: FakeComfy, monkeypatch) -> None:  # noqa: ANN001
    game = start(client)
    wait_images_done(client, game["id"])
    original = fake_llm.complete

    async def plain(model, messages, **kw):  # noqa: ANN001, ANN202
        if "storyboard artist" in messages[0]["content"]:
            return "rooftop, sunset, wind"
        return await original(model, messages, **kw)

    monkeypatch.setattr(fake_llm, "complete", plain)
    client.post(f"/api/sessions/{game['id']}/images", json={})
    img = wait_images_done(client, game["id"])[-1]
    assert img["shot"] == "medium" and "rooftop" in img["prompt"]
    assert _latent_size(fake_comfy.workflows[-1]) == (1216, 832)


def test_place_picture_drops_people_tags() -> None:
    from app.images import compose_prompts

    pos, neg = compose_prompts("1girl, short black hair", "1girl, solo, standing, leaning forward, green eyes, cafe interior, rain, neon sign", "anime", False, shot="place")
    assert "no humans" in pos and "cafe interior" in pos and "neon sign" in pos
    for tag in ("1girl", "solo", "standing", "leaning forward", "green eyes", "short black hair"):
        assert tag not in pos, tag
    assert "1girl" in neg


def test_scene_picture_follows_the_story_not_the_card(client: TestClient, fake_llm: FakeLLM, fake_comfy: FakeComfy) -> None:
    game = start(client)
    wait_images_done(client, game["id"])
    card_outfit = "linen apron"  # mira.json: "... linen apron, white shirt, rolled sleeves"

    # The story changed her clothes: the card outfit must not fight the moment.
    fake_llm.clothing = "red raincoat, wet hair"
    setup = client.get(f"/api/sessions/{game['id']}").json()["setup"]
    client.put(f"/api/sessions/{game['id']}/setup", json={**setup, "scenario": "They meet again on a rainy pier."})
    client.put(f"/api/sessions/{game['id']}/memory", json={"summary": "Mira closed the cafe and walked to the harbor.", "facts": []})
    client.post(f"/api/sessions/{game['id']}/images", json={"shot": "full"})
    img = wait_images_done(client, game["id"])[-1]
    assert "red raincoat" in img["prompt"] and card_outfit not in img["prompt"]
    assert "short black hair" in img["prompt"] and "green eyes" in img["prompt"]  # identity stays

    board = next(c for c in reversed(fake_llm.calls) if "storyboard artist" in c[0]["content"])[1]["content"]
    assert "rainy pier" in board and "walked to the harbor" in board  # chat setup and memory reach the storyboard
    assert "THE MOMENT TO DRAW" in board and "usual outfit: " in board

    # Unchanged clothes keep the card outfit.
    fake_llm.clothing = "usual"
    client.post(f"/api/sessions/{game['id']}/images", json={"shot": "medium"})
    assert card_outfit in wait_images_done(client, game["id"])[-1]["prompt"]


def test_storyboard_retries_once_after_a_failure(client: TestClient, fake_llm: FakeLLM, monkeypatch) -> None:  # noqa: ANN001
    from app.llm import LLMError

    game = start(client)
    wait_images_done(client, game["id"])
    original, failures = fake_llm.complete, []

    async def flaky(model, messages, **kw):  # noqa: ANN001, ANN202
        if "storyboard artist" in messages[0]["content"] and not failures:
            failures.append(1)
            raise LLMError("timeout")
        return await original(model, messages, **kw)

    monkeypatch.setattr(fake_llm, "complete", flaky)
    client.post(f"/api/sessions/{game['id']}/images", json={})
    img = wait_images_done(client, game["id"])[-1]
    assert failures and "cafe interior" in img["prompt"]


def test_removed_clothing_goes_to_the_negative_prompt() -> None:
    from app.images import compose_prompts

    pos, neg = compose_prompts("1girl, long black hair, elegant black dress, velvet choker", "on the sofa", "anime", True,
                               shot="medium", clothing="lace lingerie, no dress, no choker")
    assert "lace lingerie" in pos and "dress" not in pos and "choker" not in pos
    assert "dress" in neg and "choker" in neg


def test_pick_image_model_per_picture(client: TestClient, fake_comfy: FakeComfy) -> None:
    assert client.get("/api/images/checkpoints").json() == ["illustrious.safetensors", "realistic.safetensors"]
    game = start(client)
    img = wait_images_done(client, game["id"])[-1]

    def checkpoint_used() -> str:
        return next(n for n in fake_comfy.workflows[-1].values() if n["class_type"] == "CheckpointLoaderSimple")["inputs"]["ckpt_name"]

    default = checkpoint_used()
    again = client.post(f"/api/images/{img['id']}/regenerate", json={"prompt": "cafe, night", "checkpoint": "realistic.safetensors"}).json()
    wait_images_done(client, game["id"])
    assert again["checkpoint"] == "realistic.safetensors" and checkpoint_used() == "realistic.safetensors"

    kept = client.post(f"/api/images/{again['id']}/regenerate", json={}).json()  # no choice: keeps the picture's model
    wait_images_done(client, game["id"])
    assert kept["checkpoint"] == "realistic.safetensors"

    reset = client.post(f"/api/images/{kept['id']}/regenerate", json={"checkpoint": ""}).json()  # back to Settings
    wait_images_done(client, game["id"])
    assert reset["checkpoint"] == "" and checkpoint_used() == default

    assert next(s for s in client.get("/api/scenarios").json() if s["id"] == "mira")["images"] >= 2


def test_negative_prompt_is_editable_but_safety_stays(client: TestClient) -> None:
    from app.safety import NSFW_NEGATIVE, SAFETY_NEGATIVE

    game = start(client)
    img = wait_images_done(client, game["id"])[-1]
    assert "comic" in img["negative_editable"] and "loli" not in img["negative_editable"]
    assert NSFW_NEGATIVE.split(",")[0] in img["negative_editable"]  # NSFW tags are the player's to edit
    assert img["negative_locked"] == SAFETY_NEGATIVE

    # The player rewrites the negative completely and even tries to drop the safety tags.
    r = client.post(f"/api/images/{img['id']}/regenerate", json={"prompt": "cafe, night", "negative": "blurry, extra arms"}).json()
    assert r["negative_editable"] == "blurry, extra arms"
    assert r["negative"] == f"blurry, extra arms, {SAFETY_NEGATIVE}"

    # Editing only the prompt keeps the player's negative.
    r2 = client.post(f"/api/images/{r['id']}/regenerate", json={"prompt": "cafe, rain"}).json()
    assert r2["negative_editable"] == "blurry, extra arms"

    # An empty negative still carries the adults-only tags, and they can't be typed away.
    r3 = client.post(f"/api/images/{r2['id']}/regenerate", json={"prompt": "cafe", "negative": ""}).json()
    assert r3["negative"] == SAFETY_NEGATIVE


def test_safety_negative_comes_from_its_file() -> None:
    from app.safety import SAFETY_NEGATIVE, SAFETY_NEGATIVE_FILE

    listed = [ln.strip() for ln in SAFETY_NEGATIVE_FILE.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    assert listed and SAFETY_NEGATIVE.split(", ") == listed


def test_negative_cannot_push_away_from_adults(client: TestClient) -> None:
    from app.safety import SAFETY_NEGATIVE

    game = start(client)
    img = wait_images_done(client, game["id"])[-1]
    r = client.post(
        f"/api/images/{img['id']}/regenerate",
        json={"prompt": "cafe", "negative": "blurry, adult, mature female, woman, tall, large breasts, old, "
              "mature_female, (adult:1.3), [Woman], grown-up, MILF, 30yo_man"},
    ).json()
    assert r["negative"] == f"blurry, {SAFETY_NEGATIVE}"
