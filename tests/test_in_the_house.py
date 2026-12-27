"""In a house without a screen of its own (Emkay Home): the picture goes to one of the house's screens, several people may
have one each, and the channels are lent to the Emkays in a browser."""
import json

import pytest
from conftest import NOON
from ovos_bus_client.message import Message
from test_house import HERS, STUE, error

SITES = {"emkay-1": "Living room", "emkay-2": "Bedroom", "emkay-3": "Kitchen"}
BUTTON = {**STUE, "can": ["power", "source"], "tv": True}


def says(site, text, **data):
    return Message("test", {"utterance": text, **data}, {"session": {"session_id": f"s-{site}", "site_id": site, "lang": "en-US"}, "skill_id": "x"})


@pytest.fixture
def home(skill):
    skill.sent, skill.outputs, skill.power = [], [STUE, HERS], None
    skill.states, skill.told, skill.questions, skill.reply = {}, [], [], None

    def play(m):
        d = m.data
        skill.sent.append(d)
        there = [o for o in skill.outputs if d.get("output") == o["id"] or d.get("room", "").lower() == o["room"].lower()]
        skill.bus.emit(m.response({"ok": True, "output": there[0]} if there else error("no_room")))
    skill.bus.on("ovos.media.output.play", play)
    skill.bus.on("ovos.media.output.get", lambda m: skill.bus.emit(m.response({"outputs": skill.outputs})))
    skill.bus.on("ovos.home.site.get", lambda m: skill.bus.emit(m.response({"room": SITES.get(m.data.get("site_id"))})))
    skill.bus.on("ovos.media.output.stop", lambda m: skill.sent.append({"stop": m.data["output"]}))
    skill.bus.on("ovos.common_play.status.response", lambda m: skill.told.append((m.context["session"]["site_id"], int(m.data["player_state"]))))

    def ask(text, *a, message=None, **k):
        skill.questions.append((text, message.context["session"]["site_id"]))
        return skill.reply
    skill.get_response = ask
    speak = skill.speak
    from ovos_bus_client.message import dig_for_message

    def said(text, *a, **k):
        speak(text)
        skill.to = ((dig_for_message() or Message("")).context.get("session") or {}).get("site_id")
    skill.speak = said
    skill.bus.emit(Message("gui.status.request.response", {"connected": False}))
    assert skill._screenless
    return skill


def test_the_only_screen(home):
    home.outputs = [STUE, {**HERS, "video": False}]
    home.handle_watch(says("emkay-3", "show eu tv"))
    assert home.sent == [{"uri": "https://live.example.org/a.m3u8", "title": "EU TV", "artist": "The EU", "video": True, "room": "Living room"}]
    assert home.said == ["EU TV is on Kodi in the living room."] and home.to == "emkay-3" and not home.pages and not home.asked


def test_one_that_is_off_does_not_count(home):
    home.outputs = [STUE, {**HERS, "state": "unavailable"}]
    home.handle_watch(says("emkay-3", "show eu tv"))
    assert home.sent[0]["room"] == "Living room" and not home.questions


def test_where_the_one_asking_is(home):
    home.handle_watch(says("emkay-2", "show eu tv"))
    assert home.sent[0]["room"] == "Bedroom" and not home.questions


@pytest.mark.parametrize("reply, room", [("bedroom", "Bedroom"), ("in the living room", "Living room"), ("the attic", None), (None, None)])
def test_else_we_ask(home, reply, room):
    home.reply = reply
    home.handle_watch(says("emkay-3", "show eu tv"))
    assert home.questions == [("In which room: Living room or Bedroom?", "emkay-3")]
    assert [d["room"] for d in home.sent] == ([room] if room else [])
    if reply == "the attic":
        assert "don't know of a screen there" in home.said[-1]


def test_no_screen_at_all(home):
    home.outputs = []
    home.handle_start(says("emkay-3", "turn on the tv channels"))
    assert "a screen in the house" in home.said[0] and not home.sent and not home.pages


def test_a_player_is_told_of_kindly(home):
    home.handle_watch(says("emkay-2", "show un tv"))
    assert home.said == ["UN TV can only be seen in its own player, so I can't show it on another screen."] and not home.sent


def test_two_at_once(home):
    home.handle_watch(says("emkay-1", "show cartoons"))
    home.handle_watch(says("emkay-2", "show eu tv"))
    assert {k: a["output"] for k, a in home._aways.items()} == {"emkay-1": "kodi:1", "emkay-2": "kodi:2"}
    home.handle_next(says("emkay-1", "next channel"))
    assert home.sent[-1]["output"] == "kodi:1" and home._aways["emkay-1"]["channel"] == "films/space" and len(home.said) == 2
    home.handle_next(says("emkay-1", "next channel"))
    assert home._aways["emkay-1"]["channel"] == "live/eu"                 # past UN TV, which is a page
    assert not home.can_stop(says("emkay-3", "stop")) and home.can_stop(says("emkay-2", "stop"))
    home._for(says("emkay-2", "stop"))
    home._come_home()
    assert home.sent[-1] == {"stop": "kodi:2"} and list(home._aways) == ["emkay-1"]
    assert home.told[-1] == ("emkay-2", 0)


def test_one_thing_on_a_screen(home):
    home.handle_watch(says("emkay-1", "show cartoons"))
    timer = home._aways["emkay-1"]["timer"]
    home.handle_watch(says("emkay-3", "show eu tv in the living room", place="in the living room"))
    assert list(home._aways) == ["emkay-3"] and timer.cancelled


def test_the_film_there_goes_on_for_the_one_who_asked(home):
    home.bus.on("ovos.media.output.state", lambda m: home.bus.emit(m.response({"ok": True, "state": "idle"})))
    home.handle_watch(says("emkay-1", "show cartoons"))
    home.handle_watch(says("emkay-2", "show eu tv"))
    home._now = lambda: NOON + 605
    home._aways["emkay-1"]["timer"].fn()
    assert home.sent[-1]["output"] == "kodi:1" and home._aways["emkay-1"]["since"] == NOON + 605


def test_from_the_houses_ocp(home):
    """OCP sends what it found to the Emkay that asked: that one is told to leave it."""
    stops = []
    home.bus.on("ovos.common_play.stop", lambda m: stops.append(m.context["destination"]))
    m = says("emkay-1", "play eu tv").forward("ovos.common_play.play", {"media": {
        "uri": "https://live.example.org/a.m3u8#tv=live/eu", "title": "EU TV", "skill_id": home.skill_id}})
    m.context["destination"] = "HiveMind"
    home.bus.emit(m)
    assert not home.sent and not home.said                                   # OCP isn't done yet: a question would be forgotten
    home.bus.emit(says("emkay-2", "x").forward("ovos.utterance.handled"))
    assert not home.sent
    home.bus.emit(m.forward("ovos.utterance.handled"))
    assert stops == ["HiveMind"] and home.sent[0]["room"] == "Living room" and home.said == ["EU TV is on Kodi in the living room."]
    home.on_play(Message("x", {"uri": "https://live.example.org/a.m3u8#tv=live/eu"}, m.context))      # a player that hands it over too
    assert len(home.sent) == 1
    for name, kind in (("pause", "pause"), ("resume", "resume")):
        heard = []
        home.bus.once(f"ovos.media.output.{kind}", lambda m, h=heard: h.append(m.data))
        home.bus.emit(says("emkay-2", name).forward(f"ovos.common_play.{name}"))
        assert not heard                                                    # not theirs
        home.bus.emit(says("emkay-1", name).forward(f"ovos.common_play.{name}"))
        assert heard == [{"output": "kodi:1"}]
    heard = []
    home.bus.on("ovos.media.output.pause", lambda m: heard.append(m.data))
    home.bus.emit(says("emkay-1", "pause").forward("mycroft.audio.service.pause"))      # to one OCP knows no player of
    assert heard == [{"output": "kodi:1"}]
    home.bus.emit(says("emkay-1", "stop").forward("ovos.common_play.stop"))
    assert home.sent[-1] == {"stop": "kodi:1"} and not home._aways


def test_without_any_player(home):
    """The house itself, or a voice device of Home Assistant's: OCP throws away what a skill plays, and asks the audio service."""
    from ovos_utils.ocp import PlaybackType
    found = list(home.search_tv("eu tv", 0))
    assert [(e.playback, e.match_confidence) for e in found if e.title == "EU TV"] == [(PlaybackType.SKILL, 100), (PlaybackType.AUDIO, 99)]
    stops = []
    home.bus.on("mycroft.audio.service.stop", lambda m: stops.append(1))
    m = says("emkay-2", "play eu tv").forward("mycroft.audio.service.play", {"tracks": [found[1].uri]})
    home.bus.emit(m)
    home.bus.emit(m.forward("ovos.audio.service.play", m.data))              # the same, under its other name
    home.bus.emit(m.forward("ovos.utterance.handled"))
    assert len(home.sent) == 1 and home.sent[0]["room"] == "Bedroom" and home._aways and stops
    home.bus.emit(m.forward("mycroft.audio.service.play", {"tracks": ["https://a.b/c.mp3"]}))
    assert len(home.sent) == 1


def test_the_stable_workshop_says_who_pauses(home):
    home.handle_watch(says("emkay-1", "show eu tv"))
    assert home.on_pause(message=says("emkay-1", "x")) and home.on_resume(message=says("emkay-1", "x"))


def test_the_question_can_be_answered(home):
    from ovos_bus_client.session import Session
    if not hasattr(Session, "add_converse_handler"):
        pytest.skip("an ovos-bus-client from before this")
    home.reply = "bedroom"
    m = says("emkay-3", "show eu tv")
    home.handle_watch(m)
    assert home.skill_id in json.dumps(m.context["session"].get("converse_handlers"))


def test_music_afterwards_is_what_pause_is_about(home):
    home.handle_watch(says("emkay-1", "show eu tv"))
    home.bus.emit(says("emkay-1", "x").forward("ovos.common_play.play", {"media": {"uri": "https://a.b/c.mp3", "skill_id": "radio"}}))
    home.bus.on("ovos.media.output.pause", lambda m: pytest.fail("paused the picture"))
    home.bus.emit(says("emkay-1", "pause").forward("ovos.common_play.pause"))
    assert home._aways


def test_a_film_by_its_name(home):
    home.bus.emit(says("emkay-2", "x").forward("ovos.common_play.play", {"media": {
        "uri": "https://example.org/bbb.mp4#tv=films#bbb", "title": "Big Buck Bunny", "skill_id": home.skill_id}}))
    home.timers[-1].fn()                                                     # an older OpenVoiceOS doesn't say when
    assert home.sent[0]["uri"] == "https://example.org/bbb.mp4" and home.sent[0]["room"] == "Bedroom"


def test_which_television_to_turn_on(home):
    home.outputs, asked = [BUTTON, {**BUTTON, "id": "ha:2", "room": "Bedroom", "name": "Bedroom TV"}], []

    def power(m):
        asked.append(m.data)
        home.bus.emit(m.response({"ok": True, "output": {"name": m.data["room"]}} if m.data.get("room") else error("which")))
    home.bus.on("ovos.media.output.power", power)
    home.handle_tv_on(says("emkay-2", "turn on the tv"))
    assert asked[-1] == {"on": True, "room": "Bedroom"} and home.said == ["I have turned on Bedroom."]
    home.reply = "living room"
    home.handle_tv_on(says("emkay-3", "turn on the tv"))
    assert asked[-1] == {"on": True, "room": "Living room"}


def test_with_a_screen_again(home):
    home.bus.emit(Message("mycroft.gui.connected"))
    home.handle_watch(says("emkay-1", "show eu tv"))
    assert home.pages and not home.sent


# -- lending

@pytest.fixture
def lender(skill):
    skill._set("own", [{"id": "secret", "name": "Mine", "url": "https://me:pw@example.org/a.m3u8"}])
    skill._house = {"house/dr1": {"name": "DR1", "sender": "x", "outputs": ["kodi:1"]}}
    skill._listing = lambda ask=True: {"DR1": [[NOON - 60, NOON + 60, "News", "", "news", 1, ""], [NOON - 9000, NOON - 8000, "Old", "", "", 1, ""]]}
    skill._wanted = lambda: ["DR1"]
    return skill


def ask(skill, kind, data):
    got = []
    skill.bus.once(f"ovos.tv.guide.{kind}.response", lambda m: got.append(m))
    skill.bus.emit(Message(f"ovos.tv.guide.{kind}", data, {"peers": {"from": "a"}}))
    assert len(json.dumps(got[0].data)) < 200_000
    return got[0].data


def test_what_the_house_lends(lender):
    told = ask(lender, "channels", {"lang": "en-US"})
    assert [c["id"] for c in told["channels"]] == ["films/cartoons", "films/space", "live/un", "live/eu"]
    assert "pw" not in json.dumps(told) and told["listed"] == ["DR1"]
    rows = ask(lender, "programmes", {"channels": ["films/cartoons", "live/eu", "own/secret", "house/dr1"], "lang": "en-US"})["programmes"]
    assert list(rows) == ["films/cartoons", "live/eu"] and rows["live/eu"][0] == [NOON - 600, NOON + 600, "A debate"]
    assert len(rows["films/cartoons"]["films"]) == 3 and rows["films/cartoons"]["plan"][0][:2] == [NOON, NOON + 600]
    assert [r[2] for r in ask(lender, "listed", {"name": "dr 1"})["rows"]] == ["News"]


def test_only_what_is_turned_on_in_the_house(lender):
    lender._providers["live"].terms = {"en-US": "Terms."}
    assert [c["id"] for c in ask(lender, "channels", {})["channels"]] == ["films/cartoons", "films/space"]
    lender._screenless, items = True, []
    lender.bus.once("ovos.tv.providers.response", lambda m: items.extend(m.data["items"]))
    lender.bus.emit(Message("ovos.tv.providers"))
    assert [i["about"] for i in items] == ["", "Terms. This also covers what the house lends to your Emkays."]


@pytest.fixture
def borrowed(skill, monkeypatch):
    """An Emkay in a browser with none of the house's providers, and a house that answers over JSON."""
    import ovos_skill_tv.house as module
    from conftest import make_providers
    monkeypatch.setattr(module, "BROWSER", True)
    here = {n: e.load()() for n, e in make_providers().items()}
    skill.lent_by, skill._providers = here, {}
    skill.requests = []

    def channels(m):
        skill.requests.append("channels")
        skill.bus.emit(m.response(json.loads(json.dumps({"channels": [
            {**{k: getattr(c, k) for k in ("name", "kind", "sender", "why", "says", "url", "site", "any_language")}, "queue": [], "id": f"{n}/{c.id}"}
            for n, p in here.items() for c in p.channels("", "") if c.sender], "listed": ["DR1"], "names": ["DR1", "TV 2"]}))))

    def programmes(m):
        skill.requests.append(m.data["channels"])
        out = {}
        for id_ in m.data["channels"]:
            n, _, c = id_.partition("/")
            rows = here[n].programmes(c, NOON, NOON + 7200, "")
            out[id_] = {"films": {p.id: {"title": p.title, "url": p.url} for p in rows}, "plan": [[p.start, p.end, p.id] for p in rows]} \
                if n == "films" else [[p.start, p.end, p.title] for p in rows]
        skill.bus.emit(m.response(json.loads(json.dumps({"programmes": out}))))
    skill.bus.on("ovos.tv.guide.channels", channels)
    skill.bus.on("ovos.tv.guide.programmes", programmes)
    skill.bus.on("ovos.tv.guide.listed", lambda m: skill.bus.emit(m.response({"name": "DR1", "rows": [[NOON, NOON + 60, "News", "", "news", 1, ""]]})))
    skill._wanted = lambda: ["DR1"]
    skill._ask_lender()
    return skill


def test_the_houses_channels_here(borrowed):
    assert borrowed.requests == ["channels", ["films/cartoons"], ["films/space"], ["live/un", "live/eu"]]      # little at a time
    assert list(borrowed._lineup()) == ["films/cartoons", "films/space", "live/un", "live/eu"]
    assert borrowed._programmes("live/eu", NOON, NOON + 60)[0].title == "A debate"
    borrowed.handle_watch(Message("test", {"utterance": "show cartoons"}))
    assert "https://example.org/f.mp4" in borrowed.pages[0]
    assert borrowed._listing()["DR1"][0][2] == "News"                        # and not 20 megabytes here
    kept = json.loads(borrowed._lent_file().read_text())
    assert len(kept["channels"]) == 4 and len(kept["programmes"]) == 4


def test_a_borrowed_film_by_its_name(borrowed):
    from test_skill import search
    uri, sure = search(borrowed, "cartoons </script> 1")[0]
    assert uri == "https://example.org/f.mp4#tv=films#cartoons1"
    borrowed.on_play(Message("x", {"uri": uri, "title": "cartoons </script> 1"}))
    assert borrowed._film["film"].id == "cartoons1"


def test_its_own_come_first_and_what_is_off_stays_off(borrowed):
    borrowed._providers = {"live": borrowed.lent_by["live"]}
    assert list(borrowed._lineup()) == ["live/un", "live/eu", "films/cartoons", "films/space"]
    borrowed._set("off", ["films"])
    assert list(borrowed._lineup()) == ["live/un", "live/eu"]


def test_turned_off_and_on_in_the_panel(borrowed):
    def items():
        got = []
        borrowed.bus.once("ovos.tv.providers.response", lambda m: got.extend(m.data["items"]))
        borrowed.bus.emit(Message("ovos.tv.providers"))
        return got
    assert [(i["id"], i["on"]) for i in items()] == [("@house", True)]
    borrowed.bus.emit(Message("ovos.tv.provider.turn", {"id": "@house"}))
    assert not borrowed._lineup() and [(i["id"], i["can"]) for i in items()] == [("@house", True)]
    borrowed.bus.emit(Message("ovos.tv.provider.turn", {"id": "@house"}))
    assert len(borrowed._lineup()) == 4


def test_asked_for_again_when_old(borrowed):
    borrowed.requests.clear()
    borrowed._programmes("live/eu", NOON, NOON + 60)
    assert not borrowed.requests
    borrowed._now = lambda: NOON + 5 * 3600
    borrowed._programmes("live/eu", NOON, NOON + 60)
    assert borrowed.requests[0] == "channels" and borrowed.requests.count("channels") == 1


def test_a_house_that_fails_on_the_way(borrowed):
    borrowed.handle_lent_channels(Message("x", {"error": "no_lender"}))
    assert len(borrowed._lineup()) == 4                                      # what we had is still there
    borrowed._to_ask = [("programmes", {"channels": ["live/eu"]})]
    borrowed.handle_lent_programmes(Message("x", {"error": "timeout"}))
    assert not borrowed._to_ask


def test_an_emkay_is_not_a_lender(borrowed):
    got = []
    borrowed.bus.on("ovos.tv.guide.listed.response", lambda m: got.append(m.data))
    borrowed.handle_lend_listed(Message("ovos.tv.guide.listed", {"name": "DR1"}))
    assert not got
