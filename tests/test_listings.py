"""What is on ordinary television: reading, asking, and the panel."""
import json

import pytest
from conftest import NOON
from test_skill import ask, params, say  # noqa: F401
from ovos_skill_tv import listings

H = 3600
#: NOON is a Sunday; the device is in Denmark (13:00)
ROWS = {"DR1": [[NOON - H, NOON + H, "Matador", ""], [NOON + 7 * H, NOON + 8 * H, "TV Avisen", ""], [NOON + 33 * H, NOON + 34 * H, "Barnaby", "S1"]],
        "TV 2": [[NOON - H, NOON + 6 * H, "Fodbold", ""], [NOON + 6 * H, NOON + 9 * H, "Nyheder", ""]]}


@pytest.fixture
def tv(skill, monkeypatch):
    monkeypatch.setattr(type(skill), "_country", lambda self: "DK")
    monkeypatch.setattr(type(skill), "location", {"timezone": {"code": "Europe/Copenhagen"}})
    calls = []

    def fetch(country, own, wanted, today, get, days=7):
        calls.append(country)
        return {"programmes": ROWS, "names": ["DR1", "DR2", "TV 2"]}
    monkeypatch.setattr(listings, "fetch", fetch)
    skill.settings["listed"] = ["DR1", "TV 2"]
    skill.calls = calls
    monkeypatch.setattr(type(skill), "_hour12", lambda self: False)
    return skill


def test_what_is_on(tv):
    tv.handle_now(say("what is on tv"))
    assert tv.said == ["DR1 is showing Matador. TV 2 is showing Fodbold."]
    assert "Matador" in tv.pages[0] and "smartstream" in tv.pages[0]


def test_tonight_on_one_channel(tv):
    tv.handle_on(say("what is on dr1 tonight"))
    assert "At 20:00: TV Avisen." in tv.said[0] and "Matador" not in tv.said[0]


def test_when(tv):
    tv.handle_when(say("when is barnaby on monday", programme="barnaby on monday"))
    assert tv.said == ["Barnaby is on DR1, tomorrow 22:00."]
    tv.handle_when(say("when is barnaby on friday", programme="barnaby"))
    assert "can't find barnaby" in tv.said[1]


def test_what_is_on_a_channel_of_ours(tv):
    tv.handle_on(say("what is on eu tv"))
    assert tv.said == ["EU TV is showing A debate. At 13:10: A vote."]


def test_it_is_read_once_and_again_for_other_channels(tv):
    tv.handle_now(say("what is on tv"))
    tv.handle_now(say("what is on tv"))
    assert tv.calls == ["DK"]
    ask(tv, "listed.turn", id="TV 2")
    tv.handle_now(say("what is on tv"))
    assert tv.calls == ["DK", "DK"] and tv.said[-1] == "DR1 is showing Matador."


def test_no_answer(tv, monkeypatch):
    monkeypatch.setattr(listings, "fetch", lambda *a, **k: 1 / 0)
    tv.handle_now(say("what is on tv"))
    assert "listings" in tv.said[0]


def test_the_panel(tv):
    items = ask(tv, "listed")["items"]
    assert [(i["name"], i["on"]) for i in items] == [("DR1", True), ("TV 2", True), ("DR2", False)]
    assert ask(tv, "listed.save", country="XX", xmltv="") == {"error": "tv.xmltv_bad"}
    assert ask(tv, "listed.save", country="NO", xmltv="") == {"saved": True} and tv._get("listed") == []


def test_reading_xmltv():
    xml = (b'<?xml version="1.0"?><tv><channel id="a"><display-name>DR1</display-name></channel>'
           b'<programme start="20261227130000 +0100" stop="20261227140000 +0100" channel="a"><title>Matador &amp; co</title></programme></tv>')
    names, programmes = listings.read_xmltv(xml, {listings.key("DR 1")})[:2]
    assert programmes == {"DR1": [[NOON, NOON + H, "Matador & co", ""]]} and names == ["DR1"]
