import base64
import json
import struct
import zlib

import pytest

from app.cards import CardError, apply_macros, localize, normalize_card, parse_card_bytes, validate_card
from app.config import config
from app.safety import SafetyError


def v2(**data: object) -> dict:
    base = {"name": "Ava", "description": "A pilot.", "personality": "", "scenario": "", "first_mes": "Hi {{user}}.", "mes_example": ""}
    base.update(data)
    return {"spec": "chara_card_v2", "spec_version": "2.0", "data": base}


def png_with_text(key: str, text: str) -> bytes:
    def chunk(ctype: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", zlib.crc32(ctype + body))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"tEXt", key.encode() + b"\x00" + text.encode()) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def test_parse_png_card() -> None:
    payload = base64.b64encode(json.dumps(v2()).encode()).decode()
    raw = parse_card_bytes(png_with_text("chara", payload), "ava.png")
    assert raw["data"]["name"] == "Ava"


def test_v1_card_is_normalized() -> None:
    card = normalize_card({"name": "Bo", "description": "d", "first_mes": "hey"})
    assert card["spec"] == "chara_card_v2"
    assert card["data"]["extensions"]["rp_companion"] == {}


def test_missing_age_and_rating_needs_info() -> None:
    with pytest.raises(CardError) as e:
        validate_card(normalize_card(v2()))
    assert e.value.code == "needs_info"
    assert set(e.value.extra["missing"]) == {"age", "content_rating"}


def test_importer_can_supply_age() -> None:
    card = validate_card(normalize_card(v2()), age=25, content_rating="sfw")
    assert card["data"]["extensions"]["rp_companion"]["age"] == 25


@pytest.mark.parametrize("age", [17, 5, "12"])
def test_underage_rejected(age: object) -> None:
    with pytest.raises(SafetyError):
        validate_card(normalize_card(v2()), age=age, content_rating="sfw")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text",
    ["She is a 16 year old student.", "A shy loli.", "Їй 15 років.", "Ей 14 лет.", "a high school student", "школьница"],
)
def test_minor_indicators_rejected(text: str) -> None:
    with pytest.raises(SafetyError) as e:
        validate_card(normalize_card(v2(description=text)), age=20, content_rating="sfw")
    assert e.value.code == "minor_indicators"


@pytest.mark.parametrize("text", ["She is 26 years old.", "Два роки тому, 5 років тому вона переїхала.", "a canteen worker"])
def test_adult_text_accepted(text: str) -> None:
    validate_card(normalize_card(v2(description=text)), age=26, content_rating="sfw")


def test_real_person_rejected() -> None:
    with pytest.raises(SafetyError) as e:
        validate_card(normalize_card(v2(description="Looks exactly like Taylor Swift.")), age=30, content_rating="sfw")
    assert e.value.code == "real_person"


def test_external_reference_image_dropped() -> None:
    card = v2()
    card["data"]["extensions"] = {"rp_companion": {"age": 30, "content_rating": "sfw", "appearance": {"reference_image": "x.png"}}}
    out = validate_card(normalize_card(card))
    assert "reference_image" not in out["data"]["extensions"]["rp_companion"]["appearance"]


def test_bundled_scenarios_are_valid_in_all_languages() -> None:
    paths = sorted(config.scenarios_dir.glob("*.json"))
    assert len(paths) >= 3
    for path in paths:
        card = validate_card(normalize_card(json.loads(path.read_text(encoding="utf-8"))))
        ext = card["data"]["extensions"]["rp_companion"]
        assert ext["content_rating"] == "sfw" and ext["age"] >= 18 and "beats" not in ext
        for lang in ("en", "uk", "ru"):
            view = localize(card, lang)
            assert view["name"] and view["first_mes"] and view["tagline"] and view["scenario"] and view["personality"]
            if lang != "en":
                assert view["name"] != card["data"]["name"] or lang == "en"


def test_macros() -> None:
    assert apply_macros("{{char}} sees {{User}} and <BOT>", "Mira", "Al\\1") == "Mira sees Al\\1 and Mira"


def test_old_database_gets_new_columns(tmp_path) -> None:  # noqa: ANN001
    from app import db as dbmod

    url = f"sqlite:///{tmp_path / 'old.db'}"
    eng = dbmod.init_engine(url)
    with eng.begin() as conn:  # simulate a database from before the mood/scene_turns columns
        conn.exec_driver_sql('ALTER TABLE game_session DROP COLUMN mood')
        conn.exec_driver_sql('ALTER TABLE game_session DROP COLUMN scene_turns')
    eng.dispose()
    eng = dbmod.init_engine(url)
    with eng.begin() as conn:
        cols = {row[1]: row[4] for row in conn.exec_driver_sql('PRAGMA table_info("game_session")')}
    assert cols["mood"] == "'calm'" and cols["scene_turns"] == "0"
    eng.dispose()
    dbmod.engine = None
