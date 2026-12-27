"""The texts: every language has them all, and the page fits the control panel."""
import re

import pytest
from conftest import LANGS, ROOT, load

from ovos_skill_tv import highlights

INTENTS = ("start", "list", "now", "when", "next", "previous", "films", "sport")


def slots(text):
    return sorted(re.findall(r"{\w+}", text))


@pytest.mark.parametrize("lang", LANGS)
def test_texts(lang):
    mine, english = (load(ROOT / "locale" / x / "tv.json") for x in (lang, "en-US"))
    for part in ("say", "screen"):
        assert set(mine[part]) == set(english[part])
        assert all(slots(mine[part][k]) == slots(english[part][k]) and mine[part][k].strip() for k in mine[part])
    assert set(mine["kinds"]) == set(highlights.KINDS)
    assert set(mine["days"]) == set(english["days"]) and len(mine["days"]["weekdays"]) == 7


@pytest.mark.parametrize("lang", LANGS)
def test_sentences(lang):
    seen = set()
    for name in ("tv_on", "tv_off", "source"):
        lines = (ROOT / "locale" / lang / f"{name}.intent").read_text(encoding="utf-8").splitlines()
        assert len(lines) >= 2 and all(("{source}" in x) == (name == "source") and "{W}" not in x and x == x.lower() for x in lines), (lang, name)
    for name in INTENTS:
        for line in (ROOT / "locale" / lang / f"{name}.intent").read_text(encoding="utf-8").splitlines():
            assert line.count("(") == line.count(")") and line == line.lower().replace("{D}", "") and line not in seen, (lang, line)
            assert slots(line) == (["{programme}"] if name == "when" else [])
            seen.add(line)
    for name, lines in load(ROOT / "locale" / lang / "sentences.json").items():
        slot = "{programme}" if name == "asked" else "{N}"
        assert lines and all(slot in line and "{D}" not in line for line in lines), (lang, name)


@pytest.mark.parametrize("lang", LANGS)
def test_control_panel_texts(lang):
    page = (ROOT / "controlpanel.json").read_text(encoding="utf-8")
    wanted = {k for k in re.findall(r'"(tv\.\w+)"', page) if not k.startswith("tv.c_")}
    # and those an answer to the page names
    wanted |= set(re.findall(r'"error": "(tv\.\w+)"', (ROOT / "__init__.py").read_text(encoding="utf-8")))
    wanted.add("tv.own_name")
    assert wanted == set(load(ROOT / "locale" / lang / "controlpanel.json"))


@pytest.mark.parametrize("lang", LANGS)
def test_skill_json(lang):
    info = load(ROOT / "locale" / lang / "skill.json")
    assert info["skill_id"] == "ovos-skill-tv.emkay-voice" and "emkay" in info["tags"] and len(info["examples"]) >= 5
