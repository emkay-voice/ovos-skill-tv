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


class Player:
    """The media player and its screen, as ovos-media and ovos-video-plugin-browser are: it plays an address of ours, and
    asks what to show. `skill.pages`: what came up; `skill.asked`: what it was given."""

    def __init__(self, skill):
        self.skill, self.bus, self.address, self.answer, self.playlist = skill, skill.bus, None, {}, []
        self.schemes = ["webplayer"]
        self.bus.on("ovos.common_play.SEI.get", lambda m: self.schemes is not None and self.bus.emit(m.response({"SEI": self.schemes})))
        self.bus.on("ovos.common_play.play", self.play)
        self.bus.on("ovos.common_play.stop", lambda m: self.close())
        self.bus.on("ovos.common_play.playlist.set", lambda m: setattr(self, "playlist", m.data["tracks"]))
        self.bus.on("ovos.webplayer.ended", lambda m: self.close())
        self.bus.on("ovos.webplayer.page.get.response", self.answered)

    def play(self, message):
        self.skill.asked.append(message.data["media"])
        self.playlist = message.data.get("playlist") or []
        self.start(message.data["media"]["uri"])

    def start(self, uri):
        self.close()
        if uri.startswith("webplayer//"):
            self.address = uri[len("webplayer//"):]
            self.get(0)

    def get(self, at):
        from ovos_bus_client.message import Message
        self.bus.emit(Message("ovos.webplayer.page.get", {"address": self.address, "at": at}))

    def answered(self, message):
        self.answer = message.data
        self.skill.pages += [message.data[k] for k in ("html", "url") if message.data.get(k)]

    def close(self):
        address, self.address = self.address, None
        self.tell("closed", address)

    def tell(self, what, address=None):
        from ovos_bus_client.message import Message
        if address or self.address:
            self.bus.emit(Message(f"ovos.webplayer.{what}", {"address": address or self.address}))

    def step(self, by):
        """"Next" to the media player."""
        uris = [e["uri"] for e in self.playlist]
        self.start(uris[uris.index(f"webplayer//{self.address}") + by])


def make_providers():
    from ovos_media_provider_tv.provider import FILMS, PLAYER, STREAM, Channel, Programme, TVProvider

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
def skill(monkeypatch, tmp_path):
    import ovos_media_provider_tv as package
    import ovos_skill_tv
    from ovos_media_provider_tv import channels
    from ovos_utils.fakebus import FakeBus
    providers = make_providers()
    monkeypatch.setattr(channels, "installed_providers", lambda: dict(providers))
    monkeypatch.setattr(channels, "get_xdg_config_save_path", lambda: str(tmp_path))
    monkeypatch.setattr(channels, "_here", None)
    channels.here().now = lambda: NOON
    TVSkill = ovos_skill_tv.TVSkill
    TVSkill.__del__ = lambda self: None
    bus = FakeBus()
    package.attach(bus)
    s = TVSkill(bus=bus, skill_id=f"ovos-skill-tv.test{next(_ids)}")
    s.providers_here = providers
    s.said, s.pages, s.asked, s.timers, s.addresses = [], [], [], [], []
    s.speak = lambda text, *a, **k: s.said.append(text)
    s.gui.show_html = lambda html, **k: s.pages.append(html)

    def later(seconds, fn):
        s.timers.append(Timer(seconds, fn))
        return s.timers[-1]
    s._later = later
    s.player = Player(s)
    s._now = lambda: NOON
    yield s
    s.shutdown()
