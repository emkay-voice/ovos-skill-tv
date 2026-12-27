"""The television on a fake bus: providers, channels, the media player, stepping aside, own channels."""
import json

import pytest
from conftest import NOON
from ovos_bus_client.message import Message
from ovos_skill_tv import LOADS
from ovos_skill_tv.provider import Channel, fits
from ovos_utils.ocp import MediaType, PlaybackType


def say(text, **data):
    return Message("test", {"utterance": text, "utterances": [text], **data})


def params(page):
    return json.loads(page.split("const PARAMS = ", 1)[1].split(";\n", 1)[0])


def ask(skill, name, /, **data):
    answers = []
    skill.bus.on(f"ovos.tv.{name}.response", lambda m: answers.append(m.data))
    skill.bus.emit(Message(f"ovos.tv.{name}", data))
    return answers[0]


def back(skill):
    timer = skill._back
    assert timer and not timer.cancelled
    timer.fn()


def test_channels_come_from_the_providers(skill):
    assert list(skill._lineup()) == ["films/cartoons", "films/space", "live/un", "live/eu"]     # "bad" says not who sends it


def test_everything_goes_through_the_media_player(skill):
    skill.handle_start(say("turn on the tv channels"))
    assert skill.asked[0]["uri"].endswith("#tv=films/cartoons") and skill.asked[0]["playback"] == PlaybackType.SKILL
    assert skill._alone is None                                    # it answered, so nothing is started twice
    p = params(skill.pages[0])
    assert p["channel"] == "films/cartoons" and [c["kind"] for c in p["channels"]] == ["films", "films", "player", "stream"]
    assert p["channels"][3]["url"].endswith(".m3u8") and p["channels"][2]["url"] == ""
    assert "cartoons </script>" not in skill.pages[0]              # a title can't end the script


def test_without_a_media_player_it_shows_itself(skill):
    skill.play_media = lambda entry: None
    skill.handle_start(say("turn on the tv channels"))
    assert not skill.pages
    skill._alone.fn()
    assert len(skill.pages) == 1


def test_a_stations_own_player_is_shown_as_it_is(skill):
    skill.handle_watch(say("show un tv"))
    assert skill.pages == ["https://player.example.org/?x=1"]


def test_a_players_queue(skill):
    """One video's page after the other, by the clock; after a break it goes on where it was."""
    un = skill._providers["live"].channels("en-US", "US")[0]
    un.queue = (("https://v.example.org/a?start={at}", 100), ("https://v.example.org/b?start={at}", 200))
    skill._providers["live"].channels = lambda lang, country: [un]
    skill.handle_watch(say("show un tv"))
    skill._now = lambda: NOON + LOADS + 40
    skill.on_pause()
    skill._now = lambda: NOON + 900
    skill.on_resume()
    assert skill.pages == ["https://v.example.org/a?start=0", "https://v.example.org/a?start=40"] and skill._renew.seconds == 60 + LOADS
    skill._renew.fn()
    assert skill.pages[-1] == "https://v.example.org/b?start=0" and skill._renew.seconds == 200 + LOADS
    skill._renew.fn()
    assert skill.pages[-1] == "https://v.example.org/a?start=0"                  # round again
    skill.handle_watch(say("show un tv"))
    skill._now = lambda: NOON + 5000
    skill.on_pause(), skill.on_resume()
    assert skill.pages[-1] == "https://v.example.org/b?start=0"                  # it was over
    skill._turn_off()
    shown = len(skill.pages)
    skill._next_in_queue()
    assert len(skill.pages) == shown


def test_a_queue_of_one_begins_again_itself(skill):
    """The screen doesn't load the same address twice."""
    un = skill._providers["live"].channels("en-US", "US")[0]
    un.queue = (("https://v.example.org/a?loop=1&start={at}", 100),)
    skill._providers["live"].channels = lambda lang, country: [un]
    skill.handle_watch(say("show un tv"))
    assert skill._renew is None or skill._renew.cancelled
    skill._now = lambda: NOON + LOADS + 230
    skill.on_pause(), skill.on_resume()
    assert skill.pages[-1] == "https://v.example.org/a?loop=1&start=30"


def test_a_queue_is_only_for_players():
    ok = dict(id="a", name="A", sender="Somebody", why="It is their own player", url="https://v.example.org")
    assert not fits(Channel(kind="player", queue=(("https://v.example.org/a", 5),), **ok))
    assert fits(Channel(kind="stream", queue=(("https://v.example.org/a", 5),), **ok)) and fits(Channel(kind="player", queue=(("http://x", 5),), **ok))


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
    assert skill._channel == "live/eu" and len(skill.asked) == 1    # the media player has it already


def search(skill, words, kind=MediaType.VIDEO):
    return [(e.uri, e.match_confidence) for e in skill.search_tv(words, kind)]


def test_what_the_media_player_finds(skill):
    assert search(skill, "un tv", MediaType.GENERIC) == [("https://player.example.org/?x=1#tv=live/un", 100)]
    assert search(skill, "the movie Big Buck Bunny", MediaType.MOVIE) == [("https://example.org/bbb.mp4#tv=films#bbb", 100)]
    assert search(skill, "some jazz", MediaType.GENERIC) == [] and search(skill, "un tv", MediaType.MUSIC) == []
    ask(skill, "provider.turn", id="films")
    assert search(skill, "big buck bunny") == []


def test_the_media_player_takes_the_addresses(skill):
    """OCP drops what doesn't start like something that can be played."""
    for words in ("un tv", "the cartoon channel", "big buck bunny"):
        assert search(skill, words)[0][0].startswith("https://")


def test_a_film_by_name_plays_once_from_the_start(skill):
    skill.on_play(Message("x", {"uri": "https://example.org/bbb.mp4#tv=films#bbb", "track": "Big Buck Bunny"}))     # as OCP calls it
    p = params(skill.pages[0])
    assert p["one"] and p["films"][0]["title"] == "Big Buck Bunny" and p["channels"][0]["plan"] == [[NOON, 0]]
    skill._now = lambda: NOON + 100
    skill.on_pause()
    skill._now = lambda: NOON + 500
    skill.on_resume()
    assert params(skill.pages[1])["channels"][0]["plan"][0][0] == NOON + 400        # 100 seconds in, as it was left
    skill.bus.emit(Message(f"{skill.skill_id}.ended"))
    assert not skill.can_stop()


@pytest.mark.parametrize("name", ["recognizer_loop:wakeword", "recognizer_loop:utterance", "ovos.utterance.handle", "speak"])
def test_it_steps_aside_and_comes_back(skill, name):
    skill.handle_start(say("turn on the tv channels"))
    skill.bus.emit(Message(name, {"utterance": "x"}))
    assert skill.released == 1 and skill.can_stop()
    back(skill)
    assert len(skill.pages) == 2 and skill._shown


def test_the_sentence_that_turned_it_on_comes_late(skill):
    skill.handle_watch(say("show the space channel"))
    skill.bus.emit(Message("recognizer_loop:utterance", {"utterances": ["Show the space channel"]}))
    assert skill._shown
    skill.bus.emit(Message("recognizer_loop:utterance", {"utterances": ["what time is it"]}))
    assert not skill._shown


def test_stop_and_other_pages(skill):
    skill.handle_start(say("x"))
    skill.bus.emit(Message("gui.page.show", {"__from": "ovos.common_play", "__idle": True}))
    assert skill._shown                                             # the media player's page is about us
    skill.bus.emit(Message("gui.page.show", {"__from": "weather", "__idle": 25}))
    assert skill._back.seconds == 25 and skill.can_stop()
    skill.bus.emit(Message("gui.page.show", {"__from": "game", "__idle": True}))
    assert not skill.can_stop() and skill.stop() is False
    skill.handle_start(say("x"))
    assert skill.stop() is True


def test_one_thing_plays_at_a_time(skill):
    skill.handle_start(say("x"))
    skill.bus.emit(Message("ovos.common_play.play", {"media": {"uri": "https://example.org/a.mp3", "skill_id": "radio"}}))
    assert not skill.can_stop()


def test_local_only_and_no_channels(skill):
    skill.bus.emit(Message("ovos.local_only.changed", {"enabled": True}))
    skill.handle_start(say("x"))
    assert not skill.pages and search(skill, "un tv") == []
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
    skill._providers["films"].channels = lambda *a: 1 / 0
    assert list(skill._lineup()) == ["live/un", "live/eu"]


def test_the_sentences_have_the_channels_names(skill):
    lines = (skill.file_system.path and open(f"{skill.file_system.path}/en-US.watch.intent").read())
    assert "un tv" in lines and "the space channel" in lines and "{N}" not in lines


# -- the user's own channels

def test_one_stream(skill):
    link = "https://example.org/a.m3u8"
    assert ask(skill, "own.add", link=link, name="My Town", sure=False) == {"error": "tv.own_must"}
    assert skill._add_own({"link": "http://x.y/a.m3u8", "sure": True}) == {"error": "tv.own_bad"}
    assert skill._add_own({"link": link, "name": "My Town", "sure": True}) == {"added": 1}
    skill.handle_watch(say("show my town"))
    assert skill._channel == "own/my-town" and params(skill.pages[0])["channels"][-1]["url"] == link
    ask(skill, "own.remove", id="my-town")
    assert "own/my-town" not in skill._lineup() and not skill.can_stop()


def test_a_list(skill):
    skill._fetch = lambda a: (b"#EXTM3U\n#EXTINF:-1 tvg-name=\"A\",A One\nhttps://example.org/1.m3u8\n"
                              b"#EXTINF:-1,Old\nrtmp://example.org/2\n#EXTINF:-1,B Two\nhttps://example.org/2.m3u8\n")
    assert skill._add_own({"link": "https://example.org/list.m3u", "sure": True}) == {"added": 2}
    assert [o["name"] for o in ask(skill, "own.list")["items"]] == ["A One", "B Two"]
    assert skill._add_own({"link": "https://example.org/list.m3u", "sure": True}) == {"added": 0}


def test_the_control_panel(skill):
    items = ask(skill, "channels")["items"]
    assert items[3]["now"] == "A debate" and items[3]["sender"] == "The EU"
    assert ask(skill, "show", id="live/eu") == {"shown": "live/eu"} and skill.asked[-1]["uri"].endswith("#tv=live/eu")
    assert ask(skill, "hide") == {"hidden": True}
    assert [p["on"] for p in ask(skill, "providers")["items"]] == [True, True]


def test_a_provider_with_terms_is_off_until_they_are_read(skill):
    skill._providers["live"].terms = {"en-US": "Read this"}
    assert "live/eu" not in skill._lineup()
    item = next(i for i in ask(skill, "providers")["items"] if i["id"] == "live")
    assert item["about"] == "Read this" and item["ask"] and not item["on"] and not item["can"]
    assert ask(skill, "provider.turn", id="live") == {"on": True} and "live/eu" in skill._lineup()
    assert ask(skill, "provider.turn", id="live") == {"on": False} and "live/eu" not in skill._lineup()
    assert "error" in ask(skill, "provider.turn", id="nobody")


def test_the_guide_lends_a_channel_its_programmes(skill, monkeypatch):
    skill._providers["live"].programmes = lambda *a: []
    monkeypatch.setattr(skill, "_listing", lambda ask=True: {"EU TV": [[NOON - 60, NOON + 60, "The news", "", "news", 0, ""]]})
    assert [p.title for p in skill._programmes("live/eu", NOON, NOON + 1)] == ["The news"] and skill._programmes("live/un", NOON, NOON + 1) == []


def test_another_countrys_guide_knows_the_channel(skill, monkeypatch):
    """France 24 is in France's guide, wherever the device is. It is fetched when somebody asks, once, and not else."""
    from ovos_skill_tv import listings
    live, calls = skill._providers["live"], []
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
