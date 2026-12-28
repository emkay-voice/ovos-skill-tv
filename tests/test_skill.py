"""The television on a fake bus: providers, channels, the media player, stepping aside, own channels."""
import json

import pytest
from conftest import NOON, ROOT
from ovos_bus_client.message import Message
from ovos_media_provider_tv import TVMediaProvider
from ovos_skill_tv import LOADS, NAME
from ovos_utils.ocp import PlaybackType


def say(text, **data):
    return Message("test", {"utterance": text, "utterances": [text], **data})


def params(page):
    return json.loads(page.split("const PARAMS = ", 1)[1].split(";\n", 1)[0])


def ask(skill, name, /, **data):
    answers = []
    skill.bus.on(f"ovos.tv.{name}.response", lambda m: answers.append(m.data))
    skill.bus.emit(Message(f"ovos.tv.{name}", data))
    return answers[0]


def test_channels_come_from_the_providers(skill):
    assert list(skill._lineup()) == ["films/cartoons", "films/space", "live/un", "live/eu"]     # "bad" says not who sends it


def test_everything_goes_through_the_media_player(skill):
    skill.handle_start(say("turn on the tv channels"))
    assert skill.asked[0]["uri"] == "webplayer//tv/films/cartoons" and skill.asked[0]["playback"] == PlaybackType.VIDEO
    p = params(skill.pages[0])
    assert p["channel"] == "films/cartoons" and [c["kind"] for c in p["channels"]] == ["films", "films", "player", "stream"]
    assert p["channels"][3]["url"].endswith(".m3u8") and p["channels"][2]["url"] == ""
    assert "cartoons </script>" not in skill.pages[0]              # a title can't end the script
    assert skill.player.answer["skill_id"] == skill.skill_id and skill.player.answer["seconds"] and skill.can_stop()


@pytest.mark.parametrize("schemes", [[], ["youtube"], None])
def test_a_device_that_cannot_show_it_says_so(skill, schemes):
    skill.player.schemes = schemes
    skill.handle_watch(say("show eu tv"))
    if schemes is None:                                            # no media player at all
        skill.timers[-1].fn()
    assert not skill.asked and skill.said == ["I don't know of a screen in the house that can show it."] and not skill.can_stop()


def test_a_stations_own_player_is_shown_as_it_is(skill):
    """Its name first, on a page of ours, as for every channel: nothing may stand on top of the picture."""
    skill.handle_watch(say("show un tv"))
    p = params(skill.pages[0])
    assert p["only"] and [(c["name"], c["number"]) for c in p["channels"]] == [("UN TV", 3)] and skill.player.answer["seconds"] == NAME
    skill.player.get(1)                                            # somebody spoke meanwhile
    assert skill.player.answer["seconds"] == NAME - 1
    skill.player.get(NAME)
    assert skill.pages[-1] == "https://player.example.org/?x=1" and "seconds" not in skill.player.answer


def test_every_channel_has_its_name_first(skill):
    skill.handle_watch(say("show eu tv"))
    p = params(skill.pages[0])
    assert p["name"] == NAME and not p["only"] and len(p["channels"]) == 4
    text = (ROOT / "tv.html").read_text(encoding="utf-8")
    assert 'id="name"' not in text and "PARAMS.name" in text


def queue(skill, *pages):
    un = skill._tv.providers["live"].channels("en-US", "US")[0]
    un.queue = pages
    skill._tv.providers["live"].channels = lambda lang, country: [un]
    watch_un(skill)


def watch_un(skill):
    skill.handle_watch(say("show un tv"))
    skill.player.get(NAME)                                         # its name has been there


def test_a_players_queue(skill):
    """One video's page after the other, by the clock; after a break it goes on where it was."""
    queue(skill, ("https://v.example.org/a?start={at}", 100), ("https://v.example.org/b?start={at}", 200))
    assert skill.pages[-1] == "https://v.example.org/a?start=0" and skill.player.answer["seconds"] == 100 + LOADS
    skill.player.get(NAME + LOADS + 40)                            # it was paused, and loads once more
    assert skill.pages[-1] == "https://v.example.org/a?start=40" and skill.player.answer["seconds"] == 60 + LOADS
    skill.player.get(NAME + LOADS + 40 + 60 + LOADS)
    assert skill.pages[-1] == "https://v.example.org/b?start=0" and skill.player.answer["seconds"] == 200 + LOADS
    skill.player.get(NAME + 3 * LOADS + 299)                       # whole seconds: a little less
    assert skill.pages[-1] == "https://v.example.org/a?start=0"    # round again
    watch_un(skill)
    assert skill.pages[-1] == "https://v.example.org/a?start=0"


def test_a_queue_of_one_begins_again_itself(skill):
    """The screen doesn't load the same address twice."""
    queue(skill, ("https://v.example.org/a?loop=1&start={at}", 100))
    assert "seconds" not in skill.player.answer
    skill.player.get(NAME + LOADS + 230)
    assert skill.pages[-1] == "https://v.example.org/a?loop=1&start=30"


@pytest.mark.parametrize("text, channel", [("show the space channel", "films/space"), ("switch to EU TV", "live/eu"),
                                           ("put on the cartoon channel", "films/cartoons")])
def test_a_channel_by_name(skill, text, channel):
    skill.handle_watch(say(text))
    assert skill._channel == channel and not skill.said


def test_next_and_previous_go_round(skill):
    seen = []
    for _ in range(5):
        skill.handle_next(say("next channel"))
        seen.append(skill._channel)
    assert seen == ["films/cartoons", "films/space", "live/un", "live/eu", "films/cartoons"]
    skill._zap(-1)
    assert skill._channel == "live/eu"


def test_next_to_the_media_player_goes_round_too(skill):
    """It has the channels beside the one shown, and gets new ones each time."""
    skill.handle_watch(say("show the space channel"))
    seen = []
    for by in (1, 1, 1, 1, -1, -1):
        skill.player.step(by)
        seen.append(skill._channel)
    assert seen == ["live/un", "live/eu", "films/cartoons", "films/space", "films/cartoons", "live/eu"] and len(skill.asked) == 1
    assert len(skill.player.playlist) == 4 and len({e["uri"] for e in skill.player.playlist}) == 4


def test_changed_on_the_screen(skill):
    skill.handle_start(say("x"))
    skill.handle_screen_channel(Message("x", {"channel": "films/space"}))
    assert len(skill.pages) == 1 and [e["title"] for e in skill.player.playlist] == ["Cartoons", "Space", "UN TV", "EU TV"]
    skill.player.get(30)                                           # it stepped aside, and is back
    assert params(skill.pages[-1])["channel"] == "films/space"
    skill.handle_screen_channel(Message("x", {"channel": "live/un"}))
    skill.player.get(NAME)
    assert skill.pages[-1] == "https://player.example.org/?x=1" and skill.asked[-1]["uri"] == "webplayer//tv/live/un"
    skill.handle_start(say("x"))
    skill.handle_screen_channel(Message("x", {"channel": "live/eu"}))
    skill.handle_watch(say("show un tv"))
    assert skill._channel == "live/un"


def search(skill, words):
    return [(e["uri"], e["sure"]) for e in skill._tv.find(words, "en-US")]


def test_what_the_media_player_finds(skill):
    assert search(skill, "un tv") == [("webplayer//tv/live/un", 100)]
    assert search(skill, "the movie Big Buck Bunny") == [("webplayer//tv/films#bbb#Big%20Buck%20Bunny", 100)]
    assert search(skill, "some jazz") == []
    ask(skill, "provider.turn", id="films")
    assert search(skill, "big buck bunny") == []


def releases(skill, words, **more):
    from mediavocab import Signals
    return TVMediaProvider().search(Signals.as_query(title=words), "en-US", **more)


def test_in_mediavocab(skill):
    channel, = releases(skill, "un tv")
    assert (channel.uri, channel.work.title, str(channel.work.media_type.value), channel.match_confidence) == ("webplayer//tv/live/un", "UN TV", "tv", 1.0)
    film, = releases(skill, "big buck bunny")
    assert film.work.runtime == 610 and film.work.extra["artist"] == "Blender" and film.work.media_type.value == "movie"
    assert releases(skill, "un tv", supported_playback_types={"audio"}) == [] and releases(skill, "") == []


def test_a_film_by_name_plays_once_from_the_start(skill):
    uri = search(skill, "big buck bunny")[0][0]
    stops = []
    skill.bus.on("ovos.common_play.stop", stops.append)
    skill.player.start(uri)
    p = params(skill.pages[0])
    assert p["one"] and p["films"][0]["title"] == "Big Buck Bunny" and p["channels"][0]["plan"] == [[NOON, 0]] and not skill.player.playlist
    skill._now = lambda: NOON + 500
    skill.player.get(100)
    assert params(skill.pages[1])["channels"][0]["plan"][0][0] == NOON + 400        # 100 seconds in, as it was left
    skill.bus.emit(Message(f"{skill.skill_id}.ended"))
    assert not skill.can_stop() and len(stops) == 1


def test_an_address_nobody_knows(skill):
    for tail in ("tv/gone/channel", "tv/films#gone#Gone"):
        skill.player.start(f"webplayer//{tail}")
        assert skill.player.answer["error"] and not skill.can_stop() and not skill.pages
    skill.player.answer = None
    skill.player.start("webplayer//radio/p1")                      # another skill's
    assert skill.player.answer is None


def test_stop_and_something_else(skill):
    told = []
    skill.bus.on("ovos.tv.hidden", told.append)
    skill.handle_start(say("x"))
    assert skill.stop() is True and not skill.player.address and not skill.can_stop() and len(told) == 1
    assert skill.stop() is False
    skill.handle_start(say("x"))
    skill.bus.emit(Message("ovos.common_play.play", {"media": {"uri": "https://example.org/a.mp3", "skill_id": "radio"}}))
    assert not skill.can_stop() and len(told) == 2


def test_other_channels_while_it_is_on(skill):
    changed = []
    skill.bus.on("ovos.webplayer.changed", lambda m: changed.append(m.data["address"]))
    skill.handle_start(say("x"))
    skill._tv.changed()
    assert changed == ["tv/films/cartoons"]
    skill.handle_watch(say("show un tv"))
    skill._tv.changed()
    assert len(changed) == 1                                       # a player would begin again


def test_local_only_and_no_channels(skill):
    skill.bus.emit(Message("ovos.local_only.changed", {"enabled": True}))
    skill.handle_start(say("x"))
    assert not skill.pages and search(skill, "un tv") == []
    skill.player.start("webplayer//tv/live/un")
    assert skill.player.answer["error"] and not skill.pages
    skill.bus.emit(Message("ovos.local_only.changed", {"enabled": False}))
    for name in ("films", "live"):
        ask(skill, "provider.turn", id=name)
    skill.handle_start(say("x"))
    assert not skill.pages and "control panel" in skill.said[-1]


def test_the_announcer(skill):
    skill.handle_start(say("x"))
    skill.bus.emit(Message(f"{skill.skill_id}.starts", {"title": "Balloon Land", "year": "1935"}))
    assert skill.said == ["Now: Balloon Land, from 1935."]
    skill.bus.emit(Message(f"{skill.skill_id}.starts", {"title": "Balloon Land", "year": "1935"}))
    assert len(skill.said) == 1                                     # the same card again: once is enough
    ask(skill, "listed.save", country="", xmltv="", announcer=False)
    skill.bus.emit(Message(f"{skill.skill_id}.starts", {"title": "Jack Frost", "year": "1935"}))
    assert len(skill.said) == 1


def test_a_provider_installed_later(skill):
    live = skill.providers_here.pop("live")
    skill.bus.emit(Message("ovos.pip.uninstall.complete"))
    assert len(skill._lineup()) == 2
    skill.providers_here["live"] = live
    skill.bus.emit(Message("ovos.pip.install.complete"))
    assert len(skill._lineup()) == 4


def test_a_provider_that_fails_takes_only_itself(skill):
    skill._tv.providers["films"].channels = lambda *a: 1 / 0
    assert list(skill._lineup()) == ["live/un", "live/eu"]


def test_the_sentences_have_the_channels_names(skill):
    lines = (skill.file_system.path and open(f"{skill.file_system.path}/en-US.watch.intent").read())
    assert "un tv" in lines and "the space channel" in lines and "{N}" not in lines


def lines(skill, name):
    return open(f"{skill.file_system.path}/en-US.{name}.intent").read()


def test_a_channel_that_sends_now_and_then(skill):
    """Said once; the page comes again when we have spoken, and finds the same."""
    live = skill._tv.providers["live"]
    channels = live.channels
    live.channels = lambda *a: [c for c in channels(*a) if setattr(c, "sometimes", c.id == "eu") is None]
    skill.handle_watch(say("show eu tv"))
    assert [c["sometimes"] for c in params(skill.pages[-1])["channels"]] == [False, False, False, True]
    said = len(skill.said)
    for _ in range(2):
        skill.handle_screen_silent(Message("x", {"channel": "live/eu"}))
    assert skill.said[said:] == ["EU TV isn't on right now."]
    skill.handle_screen_silent(Message("x", {"channel": "live/nobody"}))
    assert len(skill.said) == said + 1
    skill.handle_watch(say("show eu tv"))                          # asked again: said again
    skill.handle_screen_silent(Message("x", {"channel": "live/eu"}))
    assert len(skill.said) == said + 2


def test_who_is_behind_it(skill):
    live = skill._tv.providers["live"]
    channels = live.channels

    def known(*a):
        out = channels(*a)
        for c in out:
            if c.id == "un":
                c.owner, c.paid_by, c.paid_from, c.behind_source = "The UN", ("international",), "UN", "https://www.un.org/budget"
        return out
    live.channels = known
    skill.handle_behind(say("who is behind un tv"))
    assert skill.said[-1] == "UN TV. Owner: The UN. Funding: United Nations." and "https://www.un.org/budget" in skill.pages[-1]
    skill.handle_behind(say("who owns eu tv"))
    assert skill.said[-1] == "I don't know who is behind EU TV." and "(who is behind" not in lines(skill, "behind") and "who is behind (" in lines(skill, "behind")


def test_a_channel_we_may_not_show(skill):
    skill.handle_watch(say("play rt"))
    assert "RT and Sputnik can't be shown here" in skill.said[-1] and "833/2014" in skill.pages[-1] and not skill.asked
    for name in ("un tv", "eu tv"):
        skill.handle_watch(say(f"show {name}"))
    assert len(skill.said) == 1 and len(skill.asked) == 2


def test_two_changes_at_once(skill):
    """Learning lets others run. The next change came in the middle, and the older sentences were learned last."""
    register, seen = skill.intent_service.register_padatious_intent, []

    def slow(topic, file, lang):
        seen.append(topic)
        if len(seen) == 1:
            skill._tv.set("off", ["films", "live"])
            skill._teach()                                         # what the timer does
        register(topic, file, lang)
    skill.intent_service.register_padatious_intent = slow
    skill._tv.set("off", ["films"])
    skill._teach()
    assert "un tv" not in lines(skill, "watch") +  lines(skill, "on") and not skill._learning


def test_no_channels_any_more(skill):
    gone = []
    skill.intent_service.remove_intent = gone.append
    skill._tv.set("off", ["films", "live"])
    skill._teach()
    assert "behind.intent" in gone and lines(skill, "behind") == "" and "un tv" not in lines(skill, "watch")
    assert "|sputnik|" in lines(skill, "watch")                    # still answered: why they can't be shown
    skill._tv.set("off", [])
    skill._teach()
    assert "un tv" in lines(skill, "watch") and gone.count("behind.intent") == 1


def test_the_control_panel(skill):
    items = ask(skill, "channels")["items"]
    assert items[3]["now"] == "Now: A debate" and items[2]["now"] == "" and items[3]["about"] == "The EU"
    assert ask(skill, "show", id="live/eu") == {"shown": "live/eu"} and skill.asked[-1]["uri"].endswith("//tv/live/eu")
    assert ask(skill, "hide") == {"hidden": True}
    assert [p["on"] for p in ask(skill, "providers")["items"]] == [True, True]


def test_a_provider_with_terms_is_off_until_they_are_read(skill):
    skill._tv.providers["live"].terms = {"en-US": "Read this"}
    assert "live/eu" not in skill._lineup()
    item = next(i for i in ask(skill, "providers")["items"] if i["id"] == "live")
    assert item["about"] == "Read this" and item["ask"] and not item["on"] and not item["can"]
    assert ask(skill, "provider.turn", id="live") == {"on": True} and "live/eu" in skill._lineup()
    assert ask(skill, "provider.turn", id="live") == {"on": False} and "live/eu" not in skill._lineup()
    assert "error" in ask(skill, "provider.turn", id="nobody")


def test_the_guide_lends_a_channel_its_programmes(skill, monkeypatch):
    skill._tv.providers["live"].programmes = lambda *a: []
    monkeypatch.setattr(skill, "_listing", lambda ask=True: {"EU TV": [[NOON - 60, NOON + 60, "The news", "", "news", 0, ""]]})
    assert [p.title for p in skill._programmes("live/eu", NOON, NOON + 1)] == ["The news"] and skill._programmes("live/un", NOON, NOON + 1) == []


def test_another_countrys_guide_knows_the_channel(skill, monkeypatch):
    """France 24 is in France's guide, wherever the device is. It is fetched when somebody asks, once, and not else."""
    from ovos_skill_tv import listings
    live, calls = skill._tv.providers["live"], []
    channels = live.channels
    live.programmes = lambda *a: []
    live.channels = lambda *a: [c for c in channels(*a) if setattr(c, "listing", ("FR", "EU by satellite")) is None]
    monkeypatch.setattr(skill, "_listing", lambda ask=True: {})

    def fetch(country, own, wanted, today, get, days, before):
        calls.append((country, wanted, days, before))
        return {"names": [], "programmes": {"EU by Satellite": [[NOON - 60, NOON + 60, "The news", "", "news", 0, ""]]}}
    monkeypatch.setattr(listings, "fetch", fetch)
    assert skill._programmes("live/eu", NOON, NOON + 1) == [] and calls == []
    for _ in range(2):
        assert [p.title for p in skill._programmes("live/eu", NOON, NOON + 1, ask=True)] == ["The news"]
    assert calls == [("FR", [listings.key("EU by satellite")], 2, 0)]
    skill._guides = None                          # after a restart it is still on the device
    assert [p.title for p in skill._programmes("live/eu", NOON, NOON + 1)] == ["The news"]


def test_no_answer_from_the_other_country_is_no_programme(skill, monkeypatch):
    from ovos_skill_tv import listings
    monkeypatch.setattr(listings, "fetch", lambda *a, **k: 1 / 0)
    assert skill._abroad("FR", True) == {}


def test_the_days_to_read():
    import datetime
    from ovos_skill_tv import listings
    day = datetime.date(2026, 12, 27)
    assert [a[-15:-5] for _, a in listings.addresses("FR", "", day, 2, 0)] == ["2026-12-27", "2026-12-28"]
    assert len(listings.addresses("FR", "", day)) == 8


def test_ovos_media_provider_tv_is_told(skill):
    """What finds "play …" may run in another process: it hears what we know, and that we stop."""
    told = []
    skill.bus.on("ovos.tv.told", lambda m: told.append(m.data))
    skill._know_screens({"outputs": [{"id": "a", "video": True, "room": "Bedroom"}]})
    skill.bus.emit(Message("ovos.tv.told.get"))
    assert [t["rooms"] for t in told] == [["Bedroom"], ["Bedroom"]] and search(skill, "un tv in the bedroom") == [("webplayer//tv/live/un@bedroom", 100)]
    skill.shutdown()
    assert told[-1] == {} and search(skill, "un tv") == [("webplayer//https://player.example.org/?x=1", 100)]


def test_a_channel_turned_off_leaves_the_screen(skill):
    skill.handle_watch(say("show eu tv"))
    ask(skill, "provider.turn", id="live")
    assert not skill.can_stop() and not skill.player.address


def test_some_channels_are_in_another_file():
    """Folketinget is in the list of seven days."""
    import datetime
    from ovos_skill_tv import listings
    def xmltv(name, title):
        return (f'<tv><channel id="{name}"><display-name>{name}</display-name><icon src="https://l.example.org/{name}.png"/></channel>'
                f'<programme start="20261227110000 +0000" stop="20261227130000 +0000" channel="{name}"><title>{title}</title></programme></tv>').encode()
    asked = []

    def get(address):
        asked.append(address.rpartition("/")[2])
        return xmltv("DR1", "Matador") if address.endswith("/14.gz") else xmltv("Folketinget", "The chamber")
    got = listings.fetch("DK", "", ["DR1", "Folketinget"], datetime.date(2026, 12, 27), get)
    assert asked == ["14.gz", "7.gz"] and [r[2] for r in got["programmes"]["Folketinget"]] == ["The chamber"] and set(got["logos"]) == {"dr1", "folketinget"}


def test_a_channel_in_this_countrys_guide_is_read_with_the_rest(skill, monkeypatch):
    """Not once more on its own: the list is twenty megabytes."""
    from ovos_skill_tv import listings
    live, calls = skill._tv.providers["live"], []
    channels = live.channels
    live.programmes = lambda *a: []
    live.channels = lambda *a: [c for c in channels(*a) if setattr(c, "listing", ("DK", "The house")) is None]
    monkeypatch.setattr(type(skill._tv), "country", staticmethod(lambda lang: "DK"))

    def fetch(country, own, wanted, today, get, **k):
        calls.append((country, wanted))
        return {"names": [], "programmes": {"The House": [[NOON - 60, NOON + 60, "The chamber", "", "news", 0, ""]]}}
    monkeypatch.setattr(listings, "fetch", fetch)
    skill._teach()
    assert [p.title for p in skill._programmes("live/eu", NOON, NOON + 1, ask=True)] == ["The chamber"]
    assert len(calls) == 1 and "The house" in calls[0][1] and "DR1" in calls[0][1]
