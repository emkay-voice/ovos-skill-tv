"""The television on another screen in the house, and the house's own televisions."""
import pytest
from conftest import NOON
from ovos_bus_client.message import Message
from test_skill import say

STUE = {"id": "kodi:1", "name": "Kodi in the living room", "room": "Living room", "video": True, "state": "idle"}


@pytest.fixture
def house(skill):
    """What ovos-PHAL-plugin-media-output answers."""
    skill.sent, skill.house = [], {"play": {"ok": True, "output": STUE}, "power": {"ok": True, "output": STUE},
                                   "source": {"ok": True, "output": STUE, "source": "HDMI1"}, "state": {"ok": True, "state": "idle"}}

    def heard(message):
        kind = message.msg_type.rsplit(".", 1)[-1]
        if message.msg_type.endswith(".response") or kind == "changed":
            return
        skill.sent.append((kind, message.data))
        if skill.house.get(kind):
            skill.bus.emit(message.response(skill.house[kind]))
    for kind in ("play", "power", "source", "state", "stop", "pause", "resume"):
        skill.bus.on(f"ovos.media.output.{kind}", heard)
    skill.bus.emit(Message("ovos.media.output.changed", {"outputs": [STUE]}))
    return skill


def error(code):
    return {"ok": False, "error": {"code": code, "message": ""}}


def test_a_stream_in_a_room(house):
    house.handle_watch(say("show eu tv in the living room", place="in the living room"))
    assert house.asked[0]["uri"].endswith("#tv=live/eu@living%20room")       # through the media player, like everything
    kind, data = house.sent[0]
    assert kind == "play" and data == {"uri": "https://live.example.org/a.m3u8", "title": "EU TV", "artist": "The EU", "video": True, "room": "living room"}
    assert house.said == ["EU TV is on Kodi in the living room."] and not house.pages and house.can_stop()
    assert house.stop() is True and house.sent[-1] == ("stop", {"output": "kodi:1"}) and not house.can_stop()


def test_a_channel_of_films_goes_on_with_the_next(house):
    house._now = lambda: NOON + 100
    house.handle_watch(say("show cartoons on the tv", place="on the tv"))
    data = house.sent[0][1]
    assert data["start"] == 90 and data["duration"] == 590 and "room" not in data       # 100 seconds in, less the title card
    assert house._next_there.seconds == 590 - 90 + 5
    house._now = lambda: NOON + 605
    house._next_there.fn()
    assert [k for k, _ in house.sent] == ["play", "state", "play"] and house.sent[-1][1]["output"] == "kodi:1"
    assert len(house.said) == 1                                             # said once, not for every film


def test_paused_there_it_waits(house):
    house.handle_watch(say("show cartoons in the living room", place="in the living room"))
    house.on_pause()
    assert house.sent[-1] == ("pause", {"output": "kodi:1"})
    house.house["state"] = {"ok": True, "state": "paused"}
    house._next_there.fn()
    assert house._next_there.seconds == 60 and house.sent[-1][0] == "state"
    house.on_resume()
    assert house.sent[-1][0] == "resume"


def test_turned_off_there_it_does_not_come_back(house):
    house.handle_watch(say("show cartoons in the living room", place="in the living room"))
    house._now = lambda: NOON + 200
    house.bus.emit(Message("ovos.media.output.changed", {"outputs": [{**STUE, "state": "playing"}]}))
    assert house.can_stop()
    timer = house._next_there
    house.bus.emit(Message("ovos.media.output.changed", {"outputs": [STUE]}))
    assert not house.can_stop() and timer.cancelled
    timer.fn()
    assert [k for k, _ in house.sent] == ["play"]


def test_what_cannot_be_sent(house):
    house.handle_watch(say("show un tv in the living room", place="in the living room"))
    assert not house.sent and "can't be shown on another screen" in house.said[0]
    programmes = house._providers["films"].programmes
    house._providers["films"].programmes = lambda *a: [type(p)(**{**p.__dict__, "mute": True}) for p in programmes(*a)]
    house.handle_watch(say("show cartoons in the living room", place="in the living room"))    # it would have its sound there
    assert not house.sent and len(house.said) == 2


def test_next_there_skips_what_cannot_be_sent(house):
    house.handle_watch(say("show space in the living room", place="in the living room"))
    house.handle_next(say("next channel"))
    assert house._away["channel"] == "live/eu" and house.sent[-1][1]["output"] == "kodi:1"      # not UN TV, a web page


@pytest.mark.parametrize("code, words", [("no_room", "don't know of a screen"), ("which", "which room"), ("unavailable", "said no")])
def test_what_the_house_says(house, code, words):
    house.house["play"] = error(code)
    house.handle_watch(say("show eu tv in the attic", place="in the attic"))
    assert words in house.said[0] and not house.can_stop()


def test_no_house(house):
    house.house["play"] = None
    house.handle_watch(say("show eu tv in the attic", place="in the attic"))
    house.timers[-1].fn()
    assert "don't know of a screen" in house.said[0]


def test_play_a_film_in_a_room(house):
    from test_skill import search
    uri, _ = search(house, "big buck bunny in the living room")[0]
    assert uri == "https://example.org/bbb.mp4#tv=films#bbb@living%20room"
    house.on_play(Message("x", {"uri": uri, "track": "Big Buck Bunny"}))
    assert house.sent[0][1] == {"uri": "https://example.org/bbb.mp4", "title": "Big Buck Bunny", "artist": "Blender", "duration": 600,
                                "video": True, "room": "living room"}
    assert search(house, "big buck bunny in the attic") == []               # no such room: not guessed at


def test_the_houses_television(house):
    house.handle_tv_on(say("turn on the tv in the living room", room="living room"))
    house.handle_source(say("switch the tv to hdmi 1", source="hdmi 1"))
    house.handle_tv_off(say("turn off the tv"))
    assert house.sent == [("power", {"on": True, "room": "living room"}), ("source", {"source": "hdmi 1"}), ("power", {"on": False})]
    assert house.said == ["I have turned on Kodi in the living room.", "Kodi in the living room is on HDMI1.", "I have turned off Kodi in the living room."]
    house.house["source"] = error("no_source")
    house.handle_source(say("switch the tv to vhs", source="vhs"))
    assert house.said[-1] == "It has no vhs."


def test_without_a_television_in_the_house_it_is_this_one(house):
    house.house["power"] = error("no_screen")
    house.handle_tv_on(say("turn on the tv"))
    assert house._on and house.pages
    house.handle_tv_off(say("turn off the tv"))
    assert not house._on and len(house.sent) == 1
    house.handle_tv_on(say("turn on the tv in the attic", room="attic"))
    assert not house._on and "don't know of a screen" in house.said[-1]


def test_local_only_brings_it_home(house):
    house.handle_watch(say("show eu tv in the living room", place="in the living room"))
    house.bus.emit(Message("ovos.local_only.changed", {"enabled": True}))
    assert house.sent[-1][0] == "stop" and not house.can_stop()
