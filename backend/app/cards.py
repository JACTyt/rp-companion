"""Character Card V2 parsing, validation and localization.

Our own fields live in data.extensions.rp_companion, so any SillyTavern/Chub card imports as a scenario
and our cards stay readable by other apps. A card only sets up the story (background, opening situation,
character behaviour); everything after the first message is improvised.
"""

import base64
import json
import re
import struct
import zlib
from typing import Any

from .safety import SafetyError, find_minor_indicators, find_real_people, validate_age

LANGUAGES = {"en": "English", "uk": "Ukrainian", "ru": "Russian"}
TEXT_FIELDS = ("name", "description", "personality", "scenario", "first_mes", "mes_example")
EXT_KEY = "rp_companion"


class CardError(ValueError):
    def __init__(self, code: str, detail: str, extra: dict[str, Any] | None = None):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.extra = extra or {}


# ---------- parsing ----------

def _png_text_chunks(data: bytes) -> dict[str, str]:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise CardError("invalid_file", "Not a PNG file.")
    pos, out = 8, {}
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"tEXt" and b"\x00" in body:
            key, _, val = body.partition(b"\x00")
            out[key.decode("latin-1")] = val.decode("latin-1")
        elif ctype == b"zTXt" and b"\x00" in body:
            key, _, rest = body.partition(b"\x00")
            out[key.decode("latin-1")] = zlib.decompress(rest[1:]).decode("latin-1")
        elif ctype == b"iTXt" and b"\x00" in body:
            key, _, rest = body.partition(b"\x00")
            compressed, rest = rest[0], rest[2:]
            _lang, _, rest = rest.partition(b"\x00")
            _tkey, _, text = rest.partition(b"\x00")
            out[key.decode("latin-1")] = (zlib.decompress(text) if compressed else text).decode("utf-8")
        elif ctype == b"IEND":
            break
    return out


def parse_card_bytes(data: bytes, filename: str = "") -> dict[str, Any]:
    """Return a raw card dict from JSON or PNG (tEXt 'chara'/'ccv3') bytes."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" or filename.lower().endswith(".png"):
        chunks = _png_text_chunks(data)
        payload = chunks.get("ccv3") or chunks.get("chara")
        if not payload:
            raise CardError("invalid_file", "PNG has no embedded character card.")
        try:
            return json.loads(base64.b64decode(payload).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise CardError("invalid_file", f"Embedded card is not valid: {e}") from e
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as e:
        raise CardError("invalid_file", f"File is not valid JSON: {e}") from e


def normalize_card(raw: dict[str, Any]) -> dict[str, Any]:
    """Convert V1/V2/V3 into a V2 envelope with an rp_companion extension dict present."""
    if not isinstance(raw, dict):
        raise CardError("invalid_card", "Card must be a JSON object.")
    if raw.get("spec") in ("chara_card_v2", "chara_card_v3") and isinstance(raw.get("data"), dict):
        data = dict(raw["data"])
    elif "name" in raw:  # V1: flat fields
        data = {k: raw.get(k, "") for k in (*TEXT_FIELDS, "tags", "creator_notes")}
    else:
        raise CardError("invalid_card", "Unrecognized card format.")
    for field in TEXT_FIELDS:
        value = data.get(field)
        data[field] = value if isinstance(value, str) else ""
    if not data["name"].strip():
        raise CardError("invalid_card", "Card has no character name.")
    data["tags"] = [t for t in data.get("tags") or [] if isinstance(t, str)]
    ext = data.get("extensions") if isinstance(data.get("extensions"), dict) else {}
    data["extensions"] = {**ext, EXT_KEY: dict(ext.get(EXT_KEY) or {})}
    return {"spec": "chara_card_v2", "spec_version": "2.0", "data": data}


def _all_text(card: dict[str, Any]) -> str:
    data = card["data"]
    ext = data["extensions"][EXT_KEY]
    parts = [data.get(f, "") for f in TEXT_FIELDS]
    parts.append(json.dumps(ext.get("translations") or {}, ensure_ascii=False))
    parts.append(json.dumps(ext.get("player_role") or {}, ensure_ascii=False))
    parts.append(str((ext.get("appearance") or {}).get("tags", "")))
    return "\n".join(parts)


def validate_card(
    card: dict[str, Any], *, age: int | None = None, content_rating: str | None = None
) -> dict[str, Any]:
    """Enforce safety rules. Missing age/rating can be supplied by the importer; otherwise CardError(needs_info)."""
    ext = card["data"]["extensions"][EXT_KEY]
    if age is not None:
        ext["age"] = age
    if content_rating is not None:
        ext["content_rating"] = content_rating

    missing = [k for k in ("age", "content_rating") if ext.get(k) in (None, "")]
    if missing:
        raise CardError("needs_info", "Card is missing required fields.", {"missing": missing})
    ext["age"] = validate_age(ext["age"])
    if ext["content_rating"] not in ("sfw", "nsfw"):
        raise CardError("invalid_card", "content_rating must be 'sfw' or 'nsfw'.")

    text = _all_text(card)
    minors = find_minor_indicators(text)
    if minors:
        raise SafetyError("minor_indicators", "The card contains signs of an underage character.", minors)
    people = find_real_people(text)
    if people:
        raise SafetyError("real_person", "Cards based on real people are not allowed.", people)

    # Reference photos must be generated inside the app (no real people). Drop any external reference.
    appearance = dict(ext.get("appearance") or {})
    appearance.pop("reference_image", None)
    appearance.setdefault("style", "anime")
    appearance.setdefault("tags", "")
    appearance.setdefault("lora", None)
    ext["appearance"] = appearance

    ext.pop("beats", None)  # scripted chapters were dropped: stories are free play from the first message
    for tr in (ext.get("translations") or {}).values():
        if isinstance(tr, dict):
            tr.pop("beats", None)
    role = ext.get("player_role") if isinstance(ext.get("player_role"), dict) else {}
    ext["player_role"] = {"default_name": str(role.get("default_name") or "Traveler"), "summary": str(role.get("summary") or "")}
    return card


def slugify(name: str) -> str:
    s = re.sub(r"[^\w]+", "-", name.lower(), flags=re.UNICODE).strip("-")
    return s[:40] or "character"


# ---------- localization & macros ----------

def localize(card: dict[str, Any], lang: str) -> dict[str, Any]:
    """Flatten a card into a view for one language. Missing translations fall back to the base (English) text."""
    data = card["data"]
    ext = data["extensions"][EXT_KEY]
    tr = (ext.get("translations") or {}).get(lang) or {}

    def pick(key: str, base: Any) -> Any:
        v = tr.get(key)
        return v if v else base

    role = dict(ext.get("player_role") or {})
    role.update({k: v for k, v in (tr.get("player_role") or {}).items() if v})
    return {
        "name": pick("name", data["name"]),
        "description": pick("description", data["description"]),
        "personality": pick("personality", data["personality"]),
        "scenario": pick("scenario", data["scenario"]),
        "first_mes": pick("first_mes", data["first_mes"]),
        "mes_example": pick("mes_example", data["mes_example"]),
        "tagline": pick("tagline", ext.get("tagline") or ""),
        "tags": data.get("tags") or [],
        "player_role": role,
        "appearance": ext.get("appearance") or {},
        "age": ext.get("age"),
        "content_rating": ext.get("content_rating", "sfw"),
    }


EDITABLE_FIELDS = ("name", "tagline", "description", "personality", "scenario", "first_mes", "player_role_summary")


def apply_edits(card: dict[str, Any], lang: str, edits: dict[str, str]) -> dict[str, Any]:
    """Return a copy of the card with player edits written for one language.

    English edits change the base text; other languages go into that language's translation, so the
    English original (and the other translation) stays as it was.
    """
    out = json.loads(json.dumps(card))
    data = out["data"]
    ext = data["extensions"][EXT_KEY]
    base = lang == "en"
    tr = data if base else ext.setdefault("translations", {}).setdefault(lang, {})
    for key, value in edits.items():
        if key not in EDITABLE_FIELDS:
            continue
        value = value.strip()
        if key == "player_role_summary":
            role = ext.setdefault("player_role", {}) if base else tr.setdefault("player_role", {})
            role["summary"] = value
        elif key == "tagline" and base:
            ext["tagline"] = value
        elif key == "name" and not value:
            continue  # a story always keeps a name
        else:
            tr[key] = value
    return out


_USER_RE = re.compile(r"\{\{user\}\}|<user>", re.IGNORECASE)
_CHAR_RE = re.compile(r"\{\{char\}\}|<bot>", re.IGNORECASE)


def apply_macros(text: str, char: str, user: str) -> str:
    return _CHAR_RE.sub(lambda _: char, _USER_RE.sub(lambda _: user, text or ""))
