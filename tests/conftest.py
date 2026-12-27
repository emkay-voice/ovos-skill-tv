"""Shared fixtures. The package is installed (pip install -e .), so it is
imported as ovos_skill_tv."""
import itertools
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# keep the tests' configuration and data out of the user's folders
_TMP = tempfile.mkdtemp(prefix="tv-tests-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_TMP, "config")
os.environ["XDG_DATA_HOME"] = os.path.join(_TMP, "data")

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
#: Emkay's languages (emkay-voice/design's languages.json) have every text. Other
#: languages come one file at a time from OVOS Localize, so they may be partial.
LANGS = ["ca-ES", "da-DK", "de-DE", "en-US", "es-ES", "eu-ES", "fr-FR", "gl-ES", "it-IT", "nb-NO", "nl-NL",
         "pt-BR", "pt-PT", "sv-SE"]
#: 27 December 2026, 12:00 UTC
NOON = 1798372800
_ids = itertools.count(1)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class Timer:
    def __init__(self, seconds, fn):
        self.seconds, self.fn, self.cancelled = seconds, fn, False

    def cancel(self):
        self.cancelled = True


class Entry:
    def __init__(self, provider):
        self.provider = provider

    def load(self):
        return self.provider


def make_providers():
    from ovos_skill_tv.provider import FILMS, PLAYER, STREAM, Channel, Programme, TVProvider

    class Films(TVProvider):
        name = title = "films"

        def channels(self, lang, country):
            return [Channel("cartoons", "Cartoons", FILMS, "An archive", "free films", ["cartoons", "the cartoon channel"]),
                    Channel("space", "Space", FILMS, "An archive", "free films", ["space", "the space channel"]),
                    Channel("bad", "Bad", FILMS, "", "")]

        def programmes(self, channel, start, end, lang):
            first = int(start) // 600 * 600
            return [Programme(s, f"{channel} </script> {i % 3}", s + 600, id=f"{channel}{i % 3}", url="https://example.org/f.mp4", year="1930")
                    for i, s in enumerate(range(first, int(end), 600))]

        def find(self, words, lang):
            return [Programme(0, "Big Buck Bunny", 610, id="bbb", url="https://example.org/bbb.mp4", by="Blender")] if words == "big buck bunny" else []

    class Live(TVProvider):
        name = title = "live"

        def channels(self, lang, country):
            return [Channel("un", "UN TV", PLAYER, "The UN", "its own player", ["un tv"], "https://player.example.org/?x=1"),
                    Channel("eu", "EU TV", STREAM, "The EU", "free with source", ["eu tv"], "https://live.example.org/a.m3u8")]

        def programmes(self, channel, start, end, lang):
            return [Programme(NOON - 600, "A debate", NOON + 600), Programme(NOON + 600, "A vote")] if channel == "eu" else []

    return {"films": Entry(Films), "live": Entry(Live)}


@pytest.fixture
def skill(monkeypatch):
    import ovos_skill_tv
    from ovos_utils.fakebus import FakeBus
    providers = make_providers()
    monkeypatch.setattr(ovos_skill_tv, "installed_providers", lambda: dict(providers))
    TVSkill = ovos_skill_tv.TVSkill
    TVSkill.__del__ = lambda self: None
    s = TVSkill(bus=FakeBus(), skill_id=f"ovos-skill-tv.test{next(_ids)}")
    s.providers_here = providers
    s.said, s.pages, s.released, s.asked, s.timers = [], [], 0, [], []
    s.speak = lambda text, *a, **k: s.said.append(text)
    s.gui.show_html = lambda html, **k: s.pages.append(html)
    s.gui.show_url = lambda url, **k: s.pages.append(url)

    def release():
        s.released += 1

    def later(seconds, fn):
        s.timers.append(Timer(seconds, fn))
        return s.timers[-1]

    def player(entry, *a, **k):
        """The media player hands it straight back, as OCP does with a skill's own media."""
        s.asked.append(entry)
        s.on_play(Message("play", {"uri": entry["uri"], "title": entry["title"]}))
    from ovos_bus_client.message import Message
    s.gui.release, s._later, s.play_media = release, later, player
    s._now = lambda: NOON
    yield s
    s.shutdown()
