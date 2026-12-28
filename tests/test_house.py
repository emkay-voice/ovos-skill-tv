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
    assert house.asked[0]["uri"].endswith("//tv/live/eu@living%20room")       # through the media player, like everything
    kind, data = house.sent[0]
    assert kind == "play" and data == {"uri": "https://live.example.org/a.m3u8", "title": "EU TV", "artist": "The EU", "video": True, "room": "living room"}
    assert house.said == ["EU TV is on Kodi in the living room."] and not house.pages and house.can_stop()
    assert house.player.answer == {"skill_id": house.skill_id, "elsewhere": True}
    assert house.stop() is True and house.sent[-1] == ("stop", {"output": "kodi:1"}) and not house.can_stop() and not house.player.address


def test_the_media_player_pauses_and_stops_it(house):
    house.handle_watch(say("show eu tv in the living room", place="in the living room"))
    house.player.tell("paused")
    house.player.tell("resumed")
    assert [k for k, _ in house.sent] == ["play", "pause", "resume"]
    house.player.close()
    house.timers[-1].fn()
    assert house.sent[-1][0] == "stop" and not house.can_stop()


def test_next_to_the_media_player(house):
    """Only what can be sent; and the screen goes from one to the other without being stopped."""
    house.handle_watch(say("show space in the living room", place="in the living room"))
    assert [e["title"] for e in house.player.playlist] == ["Cartoons", "Space", "EU TV"][:len(house.player.playlist)]
    house.player.step(1)
    assert [k for k, _ in house.sent] == ["play", "play"] and house.sent[-1][1]["title"] == "EU TV"
    assert next(t for t in house.timers if t.seconds == 1 and t.fn == house._come_home).cancelled and len(house.said) == 1


def test_from_there_to_here(house):
    house.handle_watch(say("show space in the living room", place="in the living room"))
    house.handle_watch(say("show un tv"))
    house.player.start("webplayer//tv/live/un")
    assert house.sent[-1][0] == "stop" and house._away is None and house.pages and house._on


def test_music_after_it_goes_on(house):
    house.handle_watch(say("show eu tv in the living room", place="in the living room"))
    house.bus.emit(Message("ovos.common_play.play", {"media": {"uri": "https://example.org/a.mp3"}}))
    house.bus.on("ovos.common_play.stop", lambda m: pytest.fail("stopped the music"))
    house.timers[-1].fn()
    assert house.sent[-1][0] == "stop"


def test_without_a_screen_page_here_another_screen_still_can(house):
    house.player.schemes = []
    house.handle_watch(say("show eu tv in the living room", place="in the living room"))
    assert house.sent[0][0] == "play" and not house.asked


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
    house.player.tell("paused")
    assert house.sent[-1] == ("pause", {"output": "kodi:1"})
    house.house["state"] = {"ok": True, "state": "paused"}
    house._next_there.fn()
    assert house._next_there.seconds == 60 and house.sent[-1][0] == "state"
    house.player.tell("resumed")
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
    assert not house.sent and "only be seen in its own player" in house.said[0]
    programmes = house._tv.providers["films"].programmes
    house._tv.providers["films"].programmes = lambda *a: [type(p)(**{**p.__dict__, "mute": True}) for p in programmes(*a)]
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
    assert uri == "webplayer//tv/films#bbb#Big%20Buck%20Bunny@living%20room"
    house.player.start(uri)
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


# -- what a screen has itself: a Kodi with a tuner and a film collection

HERS = {"id": "kodi:2", "name": "Bedroom Kodi", "room": "Bedroom", "video": True, "state": "idle"}


@pytest.fixture
def kodi(house):
    house.house["channels"] = {"ok": True, "channels": [
        {"name": "DR1", "outputs": ["kodi:1", "kodi:2"], "now": {"title": "TV Avisen", "start": NOON - 600, "end": NOON + 600},
         "next": {"title": "Notting Hill", "start": NOON + 600, "end": NOON + 7200}}, {"name": "TV 2", "outputs": ["kodi:1"]}]
        + [{"name": f"Extra number {i}", "outputs": ["kodi:1"]} for i in range(40)]}
    house.house["library"] = {"ok": True, "items": [{"id": "kodi:1|film:7", "output": "kodi:1", "title": "Midt om natten", "kind": "film", "year": 1984}]}
    for kind in ("channels", "library"):
        house.bus.on(f"ovos.media.output.{kind}", lambda m, k=kind: house.bus.emit(m.response(house.house[k])))
    house.bus.emit(Message("ovos.media.output.changed", {"outputs": [STUE, HERS]}))
    house._learn.fn()
    return house


def test_a_channel_of_the_houses(kodi):
    kodi.handle_watch(say("show dr 1"))
    assert kodi.sent == [("play", {"channel": "DR1", "title": "DR1", "video": True})] and not kodi.pages
    kodi.handle_watch(say("show dr1 in the bedroom", place="in the bedroom"))
    assert kodi.sent[-1][1]["room"] == "bedroom"
    kodi.handle_next(say("next channel"))
    assert kodi.sent[-1][1]["channel"] == "TV 2" and kodi.sent[-1][1]["output"] == "kodi:1"


def test_what_is_on_it(kodi):
    kodi.handle_on(say("what is on dr1"))
    assert kodi.said[0].startswith("DR1 is showing TV Avisen. At") and "Notting Hill" in kodi.said[0]


def test_here_they_are_not_among_the_channels(kodi):
    seen = []
    for _ in range(5):
        kodi.handle_next(say("next channel"))
        seen.append(kodi._channel)
    assert seen[0] == seen[4] == "films/cartoons" and not kodi.sent
    from test_skill import params
    assert [c["id"] for c in params(kodi.pages[0])["channels"]] == ["films/cartoons", "films/space", "live/un", "live/eu"]


def test_play_finds_them_all_and_the_library(kodi):
    from test_skill import search
    assert search(kodi, "dr 1")[0] == ("webplayer//tv/house/dr1", 100)
    best = max(search(kodi, "extra number 39"), key=lambda f: f[1])
    assert best[1] == 100 and len([c for c in kodi._lineup() if c.startswith("house/")]) == 25
    uri, sure = search(kodi, "midt om natten in the living room")[0]
    assert sure == 100
    kodi.player.start(uri)
    assert kodi.sent[-1] == ("play", {"item": "kodi:1|film:7", "title": "Midt om natten", "video": True, "room": "living room"})
    kodi.player.start(best[0])
    assert kodi.sent[-1][1]["channel"] == "Extra number 39"


def test_they_are_asked_for_again_when_old(kodi):
    asked = []
    kodi.bus.on("ovos.media.output.channels", lambda m: asked.append(1))
    kodi.bus.emit(Message("ovos.media.output.changed", {"outputs": [{**STUE, "state": "playing"}, HERS]}))
    assert not asked
    kodi._now = lambda: NOON + 1000
    kodi.bus.emit(Message("ovos.media.output.changed", {"outputs": [STUE, HERS]}))
    assert asked


def test_from_one_room_to_another(house):
    house.handle_watch(say("show eu tv in the living room", place="in the living room"))
    house.house["play"] = {"ok": True, "output": HERS}
    house.handle_watch(say("show space in the bedroom", place="in the bedroom"))
    assert house.sent[-1] == ("stop", {"output": "kodi:1"}) and house._away["output"] == "kodi:2" and len(house._aways) == 1
