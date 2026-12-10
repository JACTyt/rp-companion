from app.images import add_lora, compose_prompts, fill_workflow, load_workflow
from app.prompt import build_messages, clean_reply
from app.safety import sanitize_image_prompt

VIEW = {
    "name": "Mira", "description": "Owns a cafe.", "personality": "ironic", "scenario": "{{user}} walks in.",
    "mes_example": "<START>\n{{user}}: hi\n{{char}}: *nods* hi", "player_role": {"summary": "a stranger"},
}


def build(history: list[tuple[str, str]], ctx: int = 8192, scene_turns: int = 0) -> list[dict[str, str]]:
    return build_messages(
        VIEW, player="Alex", language="uk", nsfw=False, scene_turns=scene_turns, summary="Met in rain.",
        facts=["Mira hates pity"], history=history, context_tokens=ctx, max_reply_tokens=400,
    )


def test_prompt_order_and_content() -> None:
    sys = build([("assistant", "We close soon."), ("user", "Coffee?")])[0]["content"]
    order = [sys.index(s) for s in ("You are Mira", "## Mira", "## Story direction", "## Story so far", "## Example replies")]
    assert order == sorted(order)
    assert "Write in Ukrainian" in sys and "Alex walks in." in sys and "Mira hates pity" in sys


def test_first_turn_is_user() -> None:
    msgs = build([("assistant", "We close soon.")])
    assert [m["role"] for m in msgs] == ["system", "user", "assistant"]


def test_examples_dropped_before_history_when_context_is_tight() -> None:
    history = [("user", "x" * 8000), ("assistant", "y" * 4000)]
    msgs = build(history, ctx=3000)
    assert "## Example replies" not in msgs[0]["content"]
    assert msgs[-1]["content"].startswith("y")
    assert not any(m["content"].startswith("x") for m in msgs)  # oldest message dropped
    assert "## Example replies" in build(history[1:], ctx=3000)[0]["content"]  # fits → examples kept


def test_free_play_direction_and_nudge_on_long_scene() -> None:
    calm = build([], scene_turns=2)[0]["content"]
    assert "There is no fixed plot" in calm and "new development" not in calm
    assert "new development" in build([], scene_turns=8)[0]["content"]


def test_clean_reply_cuts_player_paragraphs() -> None:
    text = "Mira: *smiles* Sure.\n\nAlex: thanks!\n\nMore stuff"
    assert clean_reply(text, "Mira", "Alex") == "*smiles* Sure."
    assert clean_reply("*pours coffee\n\n*Alex takes it and drinks*", "Mira", "Alex") == "*pours coffee*"


def test_image_prompt_safety() -> None:
    pos, neg = compose_prompts("1girl, short hair", "kitchen, loli, Taylor Swift, smiling", "anime", nsfw=False)
    assert "loli" not in pos and "Taylor" not in pos and pos.startswith("adult")
    assert "underage" in neg and "nude" in neg
    assert sanitize_image_prompt("teen, child, cafe") == "cafe"


def test_compose_prompts_dedupes_danbooru_underscores() -> None:
    pos, _ = compose_prompts("short black hair, green eyes", "short_black_hair, Green_Eyes, behind_counter", "anime", nsfw=False)
    assert pos.count("short black hair") == 1 and "green eyes" in pos.lower() and pos.lower().count("green eyes") == 1
    assert "behind counter" in pos and "_" not in pos


def test_workflow_fill_keeps_types_and_lora_rewires() -> None:
    wf = fill_workflow(load_workflow("portrait"), {"SEED": 42, "STEPS": 20, "POSITIVE": "a", "NEGATIVE": "b",
                                                   "CHECKPOINT": "c", "WIDTH": 8, "HEIGHT": 8, "CFG": 5.0,
                                                   "SAMPLER": "euler", "SCHEDULER": "normal"})
    assert wf["3"]["inputs"]["seed"] == 42 and wf["5"]["inputs"]["width"] == 8
    wf = add_lora(wf, "mira.safetensors")
    assert wf["6"]["inputs"]["clip"] == ["rpc_lora", 1]
    assert wf["3"]["inputs"]["model"] == ["rpc_lora", 0]
    assert wf["rpc_lora"]["inputs"]["model"] == ["4", 0]
