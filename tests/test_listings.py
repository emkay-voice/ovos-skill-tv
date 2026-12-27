"""What is on ordinary television: reading, asking, and the panel."""

import pytest
from conftest import NOON
from test_skill import ask, params, say  # noqa: F401
from ovos_skill_tv import highlights, listings

H = 3600
#: NOON is a Sunday; the device is in Denmark (13:00)
ROWS = {"DR1": [[NOON - H, NOON + H, "Matador", "", "series", 0, ""], [NOON + 7 * H, NOON + 8 * H, "TV Avisen", "", "news", 1, ""], [NOON + 8 * H, NOON + 10 * H, "Notting Hill", "", "film", 0, "1999"], [NOON + 33 * H, NOON + 34 * H, "Barnaby", "S1", "series", 0, ""]],
        "TV 2": [[NOON - H, NOON + 6 * H, "Fodbold", "", "sport", 1, ""], [NOON + 6 * H, NOON + 9 * H, "Nyheder", "", "news", 0, ""], [NOON + 9 * H, NOON + 10 * H, "X Factor", "", "show", 2, ""]]}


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
    assert tv.said == ["TV 2 is showing Fodbold, sport. DR1 is showing Matador, series."]
    assert "Matador" in tv.pages[0] and "smartstream" in tv.pages[0]


def test_tonight_on_one_channel(tv):
    tv.handle_on(say("what is on dr1 tonight"))
    assert tv.said == ["Tonight. At 21:00: Notting Hill, film."]


def test_tonight_tells_what_is_worth_seeing_and_shows_it_all(tv):
    tv.handle_now(say("what is on tv tonight"))
    assert tv.said == ["Tonight. DR1 at 21:00: Notting Hill, film. TV 2 at 22:00: X Factor, show."]
    assert "Worth watching" in tv.pages[0] and "TV Avisen" in tv.pages[0] and "1999" in tv.pages[0]


def test_films_and_sport(tv):
    tv.handle_films(say("which films are on tv tonight"))
    tv.handle_sport(say("is there any sport on tv"))
    assert tv.said[0] == "Tonight. DR1 at 21:00: Notting Hill." and "don't know of anything" in tv.said[1]


@pytest.mark.parametrize("row, kind", [
    (("Midt om natten", ["Film", "Drama & Fiktion"], "", 135), "film"), (("Downton Abbey", [], "Britisk drama fra 2019.", 120), "film"),
    (("Canada", [], "Tysk naturprogram fra 2023.", 50), "documentary"), (("TVA", [], "", 15), "news"), (("Stade 2", ["Sport"], "", 60), "sport"),
    (("Vejret", ["Underholdning"], "", 5), "news"), (("X Factor", ["Underholdning"], "", 70), "show"), (("Tatort", ["Krimi"], "", 90), "film"),
    (("Matador", ["Drama", "Serie"], "", 85), "series"), (("Noget", [], "", 30), "")])
def test_kinds(row, kind):
    assert highlights.kind(*row) == kind


def test_a_magazine_every_day_is_no_highlight():
    rows = [[NOON + d * 24 * H, NOON + d * 24 * H + H, "Quiz", "", "show", 0, ""] for d in range(6)]
    assert highlights.best({"A": rows}, ["A"], NOON, NOON + H) == []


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
    assert tv.calls == ["DK", "DK"] and tv.said[-1] == "DR1 is showing Matador, series."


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
    assert programmes == {"DR1": [[NOON, NOON + H, "Matador & co", "", "", 0, ""]]} and names == ["DR1"]


def test_a_question_that_names_no_television_is_common_querys(tv):
    assert tv.answer_when("when is barnaby", "en-US") == (None, 0) and not tv.calls       # nothing on the device yet
    tv.handle_now(say("what is on tv"))
    assert tv.answer_when("when is notting hill?", "en-US") == ("Notting Hill is on DR1, 21:00.", 0.9)
    assert tv.answer_when("when is barnaby on monday", "en-US") == ("Barnaby is on DR1, tomorrow 22:00.", 0.75)
    for other in ("when is christmas", "when is the meeting on friday", "who is barnaby"):
        assert tv.answer_when(other, "en-US") == (None, 0)
    assert len(tv.calls) == 1
