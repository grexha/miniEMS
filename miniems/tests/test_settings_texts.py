"""Texts of the settings page: complete in both languages, used by the page."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import web_server

_PAGE = (Path(web_server.__file__).parent / "templates" / "settings.html").read_text(encoding="utf-8")


def _raw(lang: str) -> dict:
    return web_server._read_translations(lang)["settings"]


def test_both_languages_have_the_same_keys():
    en, de = _raw("en"), _raw("de")
    assert set(en) == set(de) == {"ui", "sections", "labels"}
    for part in en:
        assert set(en[part]) == set(de[part]), part


@pytest.mark.parametrize("lang", ["en", "de"])
def test_every_text_is_a_filled_string(lang):
    for part, texts in _raw(lang).items():
        for key, text in texts.items():
            assert isinstance(text, str) and text.strip(), f"{part}.{key}"


def test_every_field_and_section_of_the_page_has_a_text():
    fields = set(re.findall(r"\{ key: '(\w+)'", _PAGE))
    sections = set(re.findall(r"^\s+id: '(\w+)',$", _PAGE, re.M))
    modes = {f"mode_{m}" for m in re.findall(r"\{ id: '(\w+)'", _PAGE)}
    en = _raw("en")
    assert len(fields) > 200 and len(sections) > 15 and modes
    assert fields == set(en["labels"])
    assert sections == set(en["sections"])
    used = set(re.findall(r"\bT\.ui\.(\w+)", _PAGE)) | modes | {"loading", "mode_hint"}
    used |= {"problem_missing", "problem_domain", "problem_unit"}
    assert used == set(en["ui"])


def test_missing_text_falls_back_to_english(monkeypatch):
    en = {"settings": {"ui": {"save": "Save", "error": "Error"}}}
    de = {"settings": {"ui": {"save": "Speichern"}}}
    monkeypatch.setattr(web_server, "_read_translations", lambda lang: de if lang == "de" else en)
    assert web_server.load_settings_texts("de") == {"ui": {"save": "Speichern", "error": "Error"}}


def test_other_pages_do_not_carry_the_settings_texts():
    assert "settings" not in web_server.load_translations("de")


def test_watch_entities_are_checked_only_while_the_watch_is_on():
    from ha_entities import validate
    values = {"hp_watch_ambient_entity": "sensor.gone"}
    assert validate({**values, "hp_watch_enabled": False}, []) == []
    assert validate({**values, "hp_watch_enabled": True}, [])[0]["code"] == "missing"
