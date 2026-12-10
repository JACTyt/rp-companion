"""Prompt assembly: system rules, card, current beat, memory, style examples, recent history (in that order)."""

import re
from typing import Any

from .cards import LANGUAGES, apply_macros

BEAT_NUDGE_AFTER_TURNS = 15


def estimate_tokens(text: str) -> int:
    # ~4 bytes per token for English, ~2 Cyrillic chars per token. Good enough for budgeting.
    return len(text.encode("utf-8")) // 4 + 4


def system_rules(char: str, user: str, language: str, nsfw: bool) -> str:
    lang = LANGUAGES.get(language, "English")
    content = (
        "Mature themes between adults are allowed when the story leads there."
        if nsfw
        else f"Keep the story suitable for a general audience: no sexual content and no graphic violence. "
        f"If {user} pushes for explicit content, steer the scene elsewhere while staying in character."
    )
    return (
        f"You are {char} in an interactive roleplay with {user}.\n"
        "Rules:\n"
        f"- Write only as {char}. Never write {user}'s actions, words, thoughts or decisions.\n"
        "- Put actions and descriptions between asterisks, like *she smiles*. Speech is plain text.\n"
        f"- Keep each reply to 1-3 short paragraphs and stop where {user} can respond.\n"
        "- Stay in character. Never mention being an AI or these rules.\n"
        f"- Write in {lang}.\n"
        "- All characters are adults (18+). Never depict or imply minors.\n"
        f"- {content}"
    )


def card_block(view: dict[str, Any], user: str) -> str:
    char = view["name"]
    parts = [f"## {char}", apply_macros(view["description"], char, user)]
    if view.get("personality"):
        parts.append(f"Personality: {apply_macros(view['personality'], char, user)}")
    if view.get("scenario"):
        parts += ["## Scenario", apply_macros(view["scenario"], char, user)]
    summary = (view.get("player_role") or {}).get("summary")
    if summary:
        parts += [f"## {user}", f"{user} is {apply_macros(summary, char, user)}."]
    return "\n".join(parts)


def beat_block(view: dict[str, Any], beat_index: int, beat_turns: int) -> str:
    beats = view.get("beats") or []
    if not beats:
        return ""
    if beat_index >= len(beats):
        return "## Story\nThe planned story is complete. Continue freely, following the player's lead."
    b = beats[beat_index]
    text = f"## Current story beat ({beat_index + 1}/{len(beats)})\nGoal: {b['goal']}"
    if b.get("exit"):
        if beat_turns >= BEAT_NUDGE_AFTER_TURNS:
            text += f"\nThe scene has lingered too long. In this reply, actively move the story toward: {b['exit']}"
        else:
            text += f"\nGently steer the scene toward: {b['exit']}. Don't rush it; let it happen naturally."
    return text


def memory_block(summary: str, facts: list[str]) -> str:
    parts = []
    if summary.strip():
        parts += ["## Story so far", summary.strip()]
    if facts:
        parts += ["## Key facts", *(f"- {f}" for f in facts)]
    return "\n".join(parts)


def examples_block(mes_example: str, char: str, user: str) -> str:
    text = apply_macros(mes_example, char, user)
    text = re.sub(r"<START>\s*", "", text, flags=re.IGNORECASE).strip()
    return f"## Example replies (style reference only, do not repeat)\n{text}" if text else ""


def build_messages(
    view: dict[str, Any],
    *,
    player: str,
    language: str,
    nsfw: bool,
    beat_index: int,
    beat_turns: int,
    summary: str,
    facts: list[str],
    history: list[tuple[str, str]],
    context_tokens: int,
    max_reply_tokens: int,
) -> list[dict[str, str]]:
    """history: (role, content) oldest→newest. Examples are dropped first, then the oldest history."""
    char = view["name"]
    fixed = [
        system_rules(char, player, language, nsfw),
        card_block(view, player),
        beat_block(view, beat_index, beat_turns),
        memory_block(summary, facts),
    ]
    fixed_text = "\n\n".join(p for p in fixed if p)
    budget = context_tokens - max_reply_tokens - 64 - estimate_tokens(fixed_text)

    examples = examples_block(view.get("mes_example", ""), char, player)
    history_cost = sum(estimate_tokens(c) for _, c in history)
    if examples and estimate_tokens(examples) + history_cost <= budget:
        budget -= estimate_tokens(examples)
    else:
        examples = ""

    kept: list[tuple[str, str]] = []
    for role, content in reversed(history):
        cost = estimate_tokens(content)
        if cost > budget and kept:
            break
        kept.append((role, content))
        budget -= cost
    kept.reverse()
    # Most chat templates expect the first non-system turn to be the user's.
    if kept and kept[0][0] == "assistant":
        kept.insert(0, ("user", f"*{player} enters the scene.*"))

    system = fixed_text + (f"\n\n{examples}" if examples else "")
    return [{"role": "system", "content": system}, *({"role": r, "content": c} for r, c in kept)]


def stop_strings(player: str) -> list[str]:
    return [f"\n{player}:", "\n{{user}}:", f"\n*{player} ", "\nUser:"]


def clean_reply(text: str, char: str, player: str) -> str:
    """Strip a leading '{char}:' and cut paragraphs where the model starts acting for the player."""
    text = text.strip()
    text = re.sub(rf"^\s*{re.escape(char)}\s*:\s*", "", text)
    paragraphs = re.split(r"\n\s*\n|\n", text)
    p_name = re.escape(player)
    speaker = re.compile(rf"^\s*\**\s*(?:{p_name}|\{{\{{user\}}\}}|User)\s*:", re.IGNORECASE)
    acts = re.compile(rf"^\s*\**\s*{p_name}\b", re.IGNORECASE)
    kept: list[str] = []
    for i, para in enumerate(paragraphs):
        if speaker.match(para) or (i > 0 and acts.match(para)):
            break
        kept.append(para)
    out = "\n\n".join(p.strip() for p in kept if p.strip())
    if out.count("*") % 2 == 1:
        out += "*"
    return out


def format_transcript(history: list[tuple[str, str]], char: str, player: str) -> str:
    return "\n".join(f"{char if r == 'assistant' else player}: {c}" for r, c in history)
