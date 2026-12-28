# Copyright 2026 emkay-voice
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""The television. It has no channels of its own: they come from providers (small packages, see provider.py) and from
what the user adds. Everything plays through OVOS' media player (OCP), so "play", "pause", "next" and "stop" are the same as
for music: media.py finds it for "play …", and the screen (ovos-video-plugin-browser) asks here what to show at an address.
It also knows what is on ordinary television (listings.py). See README.md.
"""
import datetime
import html
import json
import re
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote, unquote

from ovos_broadcast_guide import asked, clock, country, day_said, named, norm, said_as, strip_days, sure, window
from ovos_bus_client.message import Message, dig_for_message
from ovos_utils import classproperty
from ovos_utils.ocp import MediaEntry, MediaType, PlaybackType, PlayerState
from ovos_utils.process_utils import RuntimeRequirements
from ovos_workshop.decorators import common_query, intent_handler
from ovos_workshop.skills import OVOSSkill

from . import highlights, house, listings, media, own
from .house import LENT, MARK, SCREENS
from .provider import ENTRY_POINT, FILMS, PLAYER, STREAM, Channel, Programme, fits

BUS = "ovos.tv."
DEFAULTS = {
    "off": [],              # providers the user has turned off
    "accepted": [],         # providers with terms, that the user has read and turned on
    "providers": {},        # each provider's own settings
    "own": [],              # the user's own channels: {"id", "name", "url"}
    "announcer": True,      # says what the film is, when it starts
    "country": "",          # for the listings; empty: where the device is
    "listed": [],           # the channels to know the programmes of; empty: the country's largest
    "xmltv": "",            # an XMLTV address of the user's own
}
#: the page gets what is on this far ahead, and a new page before it runs out (seconds)
AHEAD, RENEW = 12 * 3600, 11 * 3600
#: every film has its title card first (seconds). Providers leave room for it.
CARD = 10
#: the media player may take so long to say what it can play (seconds)
NO_PLAYER = 3
#: the answer goes out before the TV guide is fetched for the logos, as a browser does one thing at a time (seconds)
LOGOS = 2
#: more channels than this aren't all said
SAY_MOST = 6
#: the listings are read again when they are older than this (seconds)
STALE = 20 * 3600
#: a film is announced once within this time (seconds)
SAID = 300
OWN = "own"
#: channels a screen in the house has itself (a Kodi with a tuner): only it can show them
HOUSE_OWN = "house"
#: a player needs so long to load; the next in its queue waits for it (seconds)
LOADS = 6
#: so many of them can be said in every way; the rest with "play …" (the device has to learn each name)
HOUSE_MOST = 25
#: they are asked for again when they are older than this (seconds)
HOUSE_STALE = 900
#: seconds before new channels' names are learned
LEARN = 1
#: the rows of listings.py as they are now; older ones on the device are read again
ROWS = 3
#: our addresses, for the screen: "webplayer//tv/archive/space", "webplayer//tv/archive#film#title", and "@room" after them.
#: The screen takes the first part off, and asks us for the page
SCHEME, OURS = "webplayer", "tv/"
PAGE = "ovos.webplayer."
SEI = "ovos.common_play.SEI.get"
#: without a screen here ours stands behind a real one (MARK): "https://….mp4#tv=archive/space". What only a screen in the
#: house has, has none
NOWHERE = "https://tv.invalid/"
#: so many channels on each side of the one shown are in the player's playlist, for "next" and "previous"
BESIDE = 3
#: one page is gone; if no other of ours comes within this time, it was "stop" (seconds)
CLOSED = 1


def installed_providers():
    from importlib.metadata import entry_points
    return {e.name: e for e in entry_points(group=ENTRY_POINT)}


class TVSkill(house.HouseMixin, OVOSSkill):

    @classproperty
    def runtime_requirements(self):
        return RuntimeRequirements(
            internet_before_load=False, network_before_load=False,
            requires_internet=True, requires_network=True,
            no_internet_fallback=False, no_network_fallback=False)

    def __init__(self, *args, **kwargs):
        self._now = time.time                    # the tests use their own
        self._on = False                         # the television is on, on the screen here
        self._address = None                     # what the media player has of ours: "tv/archive/space"
        self._given = None                       # ... and the one whose neighbours are in its playlist
        self._tuned = (None, None)               # (address, channel): changed on the screen, so it isn't the address' own
        self._channel = None                     # the channel on, or last on: "provider/channel"
        self._film = None                        # one film by its name: {"film": Programme, "start": when}
        self._turn = {"channel": None, "place": 0, "seen": 0, "at": 0}     # in a player's queue: which, and seconds seen of it
        self._announced = ("", 0)
        self._local_only = False
        self._closing = None                     # timer: is it "stop", or the next one?
        self._screens = []                       # the rooms with a screen, as the house names them
        self._house = {}                         # {"house/dr1": {"name", "outputs", "now", "next"}}: channels of the house's screens
        self._library = []                       # films and series there: {"id", "title", "kind", "year"}
        self._house_asked = (None, 0)            # for which screens, and when
        self._learn = None                       # timer: the sentences with the channels' names
        self._lock = threading.RLock()
        self._providers = {}                     # name -> provider
        self._listed = None                      # what the listings said last
        self._guides = None                      # other countries' TV guides, for the channels here that are in them
        self._begin_house()
        super().__init__(*args, **kwargs)

    # -- providers and channels -----------------------------------------------------

    def initialize(self):
        for name, handler in (("page.get", self.handle_wanted), ("paused", self.handle_paused), ("resumed", self.handle_resumed),
                              ("closed", self.handle_closed)):
            self.add_event(PAGE + name, handler)
        self.add_event(SEI + ".response", lambda m: self._answered_by_house(SEI, m))
        self.add_event(media.FIND, self.handle_find)
        self.add_event("ovos.common_play.play", self._caught)
        for msg_type in ("ovos.local_only.changed", "ovos.local_only.status.response"):
            self.add_event(msg_type, self.handle_local_only)
        for msg_type in ("mycroft.skills.install.complete", "ovos.skills.install.complete", "ovos.pip.install.complete",
                         "ovos.pip.uninstall.complete"):
            self.add_event(msg_type, self.handle_installed)
        self.add_event(SCREENS + "changed", self.handle_house)
        for name, handler in (("channel", self.handle_screen_channel), ("subtitles", self.handle_screen_subtitles),
                              ("starts", self.handle_screen_starts), ("ended", self.handle_screen_ended)):
            self.gui.register_handler(name, handler)
        for msg_type, handler in (("channels", self.panel_channels), ("show", self.panel_show), ("hide", self.panel_hide),
                                  ("providers", self.panel_providers), ("provider.turn", self.panel_turn),
                                  ("own.list", self.panel_own), ("own.add", self.panel_own_add), ("own.remove", self.panel_own_remove),
                                  ("listed", self.panel_listed), ("listed.turn", self.panel_listed_turn),
                                  ("listed.settings", self.panel_listed_settings), ("listed.save", self.panel_listed_save)):
            self.add_event(BUS + msg_type, handler)
        self._listen_to_house()
        self._load_providers()
        media.running(self)
        self._teach()
        self.bus.emit(Message("ovos.local_only.status"))
        self._ask_house("get", {}, self._know_screens)

    def _load_providers(self):
        """The providers installed now; those here already stay as they are."""
        have = installed_providers()
        for name in [n for n in self._providers if n not in have]:
            self._providers.pop(name).shutdown()
        for name, entry in have.items():
            if name in self._providers:
                continue
            try:
                kept = dict(self._get("providers").get(name) or {})
                self._providers[name] = entry.load()(bus=self.bus, settings=kept, changed=self._changed,
                                                     save=lambda n=name, k=kept: self._keep(n, k))
            except Exception as e:  # noqa: BLE001 - one bad provider must not take the television with it
                self.log.error(f"provider {name} can't be loaded: {e}")

    def _is_on(self, name):
        """A provider with terms is off until the user has read them and turned it on."""
        return name in self._get("accepted") if getattr(self._providers[name], "terms", None) else name not in self._get("off")

    def _keep(self, name, settings):
        self._set("providers", {**self._get("providers"), name: dict(settings)})

    def _teach_soon(self):
        """Learning them can take a while on a small device, so whoever changed it gets
        their answer first, and more changes at once are learned together."""
        if self._learn:
            self._learn.cancel()
        self._learn = self._later(LEARN, self._teach)

    def _changed(self):
        """There are other channels than before."""
        self._teach_soon()
        if self._on and not self._film and self._kind(self._channel) != PLAYER:
            self.bus.emit(Message(PAGE + "changed", {"address": self._address}))

    def _kind(self, channel):
        return getattr(self._lineup().get(channel), "kind", None)

    def handle_installed(self, message):
        before = set(self._providers)
        self._load_providers()
        if set(self._providers) != before:
            self._changed()

    def shutdown(self):
        media.running(None)
        for timer in (self._learn, self._closing):
            if timer:
                timer.cancel()
        self._end_house()
        for provider in self._providers.values():
            provider.shutdown()

    def _get(self, key):
        return self.settings.get(key, DEFAULTS[key])

    def _set(self, key, value):
        self.settings[key] = value
        self.settings.store()

    def _country(self):
        """Where the device is, as "DK"."""
        return country(self.location, self.lang)

    def _lineup(self):
        """{"provider/channel": Channel}, in order: what can be seen here, last what the house lends."""
        out = self._own_lineup()
        return {**out, **self._lent_lineup(out)}

    def _own_lineup(self, lang=None):
        """The channels of the providers here, and then the user's own."""
        out, lang = {}, lang or self.lang
        for name, provider in self._providers.items():
            if not self._is_on(name):
                continue
            try:
                for channel in provider.channels(lang, self._listing_country()):
                    wrong = fits(channel)
                    if wrong:
                        self.log.warning(f"channel {channel.id!r} of {name} is left out: {wrong}")
                    else:
                        out[f"{name}/{channel.id}"] = channel
            except Exception as e:  # noqa: BLE001
                self.log.error(f"provider {name} has no channels now: {e}")
        for o in self._get("own"):
            out[f"{OWN}/{o['id']}"] = Channel(o["id"], o["name"], STREAM, self._texts()["screen"]["own"],
                                              "added by the user, who judges it", [norm(o["name"])], o["url"])
        for id_, c in list(self._house.items())[:HOUSE_MOST]:
            out[id_] = Channel(id_.partition("/")[2], c["name"], HOUSE_OWN, c["sender"], "the user's own television", said_as(c["name"]))
        return out

    def _programmes(self, channel, start, end, ask=False):
        """`ask`: somebody waits for this very answer, so another country's TV guide may be fetched for it."""
        name, _, id_ = channel.partition("/")
        if name == OWN or self._local_only:      # a provider may have to ask the net
            return []
        if name == HOUSE_OWN:
            c = self._house.get(channel) or {}
            return [Programme(p["start"], p["title"], p.get("end")) for p in (c.get("now"), c.get("next"))
                    if p and p.get("start") and p["start"] < end and (p.get("end") or end) > start]
        self._refresh_lent()
        told = []
        if name in self._providers and self._is_on(name):
            try:
                told = self._providers[name].programmes(id_, start, end, self.lang)
            except Exception as e:  # noqa: BLE001
                self.log.warning(f"no programme from {name}: {e}")
        return told or self._lent_programmes(channel, start, end) or self._from_listing(channel, start, end, ask)

    def _from_listing(self, channel, start, end, ask=False):
        """A provider may have a channel and not its programmes: the TV guide on the device has those of DR1, and France's has
        those of France 24."""
        c = self._lineup().get(channel)
        if not c or c.kind == FILMS:
            return []
        for name, rows in (self._listing(ask=False) or {}).items():
            if listings.key(name) == listings.key(c.name):
                return [Programme(r[0], r[2], r[1]) for r in listings.on_between(rows, start, end)]
        if not c.listing:
            return []
        rows = self._abroad(c.listing[0], ask).get(listings.key(c.listing[1])) or []
        return [Programme(r[0], r[2], r[1]) for r in listings.on_between(rows, start, end)]

    def _abroad(self, country, ask):
        """{key of a name: programmes} from another country's TV guide, today's and tomorrow's, for the channels here that
        are in it. `ask` False: only what is on the device."""
        file = Path(self.file_system.path) / "abroad.json"
        if self._guides is None:
            try:
                self._guides = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._guides = {}
        wanted = sorted({listings.key(c.listing[1]) for c in self._lineup().values() if c.listing and c.listing[0] == country})
        have = self._guides.get(country) or {}
        fresh = have.get("asked") == wanted and self._now() - have["made"] < STALE
        if ask and not fresh:
            try:
                today = datetime.datetime.fromtimestamp(self._now(), datetime.timezone.utc).date()
                got = listings.fetch(country, "", wanted, today, self._fetch, days=2, before=0)
                found = got["programmes"]
                have = {"asked": wanted, "made": self._now(), "logos": got.get("logos") or {}, "programmes": {listings.key(n): r for n, r in found.items()}}
                self._guides[country] = have
                file.write_text(json.dumps(self._guides, ensure_ascii=False), encoding="utf-8")
            except Exception as e:  # noqa: BLE001 - offline, or no answer
                self.log.warning(f"no TV guide for {country}: {e}")
        return have.get("programmes") or {}

    def _logo(self, name, channel=None):
        """The address of a channel's logo: its provider's, the TV guide's, or that of another country's guide on the device."""
        if self._local_only:                      # it comes from the net
            return ""
        if channel and listings.good_logo(channel.logo):
            return channel.logo
        self._listing(ask=False)
        found = {**self._lent.get("logos", {}), **((self._listed or {}).get("logos") or {})}.get(listings.key(name)) or ""
        if not found and channel and channel.listing:
            self._abroad(channel.listing[0], False)
            found = ((self._guides.get(channel.listing[0]) or {}).get("logos") or {}).get(listings.key(channel.listing[1])) or ""
        return found if listings.good_logo(found) else ""

    # -- texts -----------------------------------------------------------------------

    def _texts(self, lang=None):
        folder = Path(__file__).parent / "locale" / (lang or self.lang)
        return json.loads(((folder if folder.is_dir() else folder.parent / "en-US") / "tv.json").read_text(encoding="utf-8"))

    def _say(self, key, **values):
        self.speak(self._texts()["say"][key].format(**values))

    def _names(self, lineup):
        """{what one can say: channel}"""
        out = {}
        for channel, c in lineup.items():
            for name in [*c.says, norm(c.name)]:
                out.setdefault(name.lower(), channel)
        return out

    def _teach(self):
        """The sentences with a channel's name in them. The names come from the providers and the listings, so these
        can't stand in a file of the skill's: they are written when the channels are known."""
        watch = [n for n in self._names(self._lineup()) if n]
        listed = [norm(n) for n in self._wanted()]
        lang, folder = self.lang, Path(self.file_system.path)
        try:
            lines = json.loads((Path(__file__).parent / "locale" / lang / "sentences.json").read_text(encoding="utf-8"))
        except OSError:
            return
        for name, names, handler in (("watch", watch, self.handle_watch), ("on", listed + watch, self.handle_on)):
            names = list(dict.fromkeys(names))
            # with a room only in one way of saying it: the device has to learn every sentence with every name
            told = lines[name] + ([f"{lines[name][0]} {{place}}"] if name == "watch" else [])
            text = "\n".join(line.replace("{N}", "(" + "|".join(names) + ")") for line in told) if names else ""
            file = folder / f"{lang}.{name}.intent"
            if not names or file.is_file() and file.read_text(encoding="utf-8") == text and name in self._taught:
                continue
            file.write_text(text + "\n", encoding="utf-8")
            topic = self._topic(f"{name}.intent")
            if name in self._taught:
                self.intent_service.remove_intent(f"{name}.intent")
            self.intent_service.register_padatious_intent(topic, str(file), lang)
            if name not in self._taught:
                self._taught.add(name)
                self.add_event(topic, handler, "mycroft.skill.handler", activation=True, is_intent=True)

    @property
    def _taught(self):
        if not hasattr(self, "_taught_"):
            self._taught_ = set()
        return self._taught_

    def _topic(self, intent):
        topic = f"{self.skill_id}:{intent}"
        try:
            from ovos_workshop.skills.ovos import canonical_intent_topic
            return canonical_intent_topic(topic)
        except ImportError:
            return topic

    # -- through OCP -------------------------------------------------------------------

    def _uri(self, tail, url="", room=None):
        """The address for the media player. `tail`: "archive/space", or "archive#film#title"."""
        tail += "" if room is None else f"@{quote(room, safe='')}"
        return f"{url or NOWHERE}{MARK}{tail}" if self._screenless else f"{SCHEME}//{OURS}{tail}"

    @staticmethod
    def _film_tail(name, id_, title):
        return f"{name}#{quote(id_, safe='')}#{quote(title, safe='')}"

    @staticmethod
    def _read(tail):
        """What `_uri` made: (channel, None, room) or (None, (provider, film, title), room). room: None when none was said."""
        tail, at, room = tail.partition("@")
        room = unquote(room) if at else None
        name, film, rest = tail.partition("#")
        id_, _, title = rest.partition("#")
        return (None, (name, unquote(id_), unquote(title)), room) if film else (tail, None, room)

    def find(self, message):
        """"Play UN TV", "play Big Buck Bunny", for media.py: only what is named, never "some music"."""
        self._for(message)
        return list(self._search(message.data.get("phrase") or "")) if not self._local_only else []

    def handle_find(self, message):
        """OCP runs in another process."""
        self.bus.emit(message.response({"found": self.find(message)}))

    def _hit(self, sure, tail, name, sender="", url="", room=None, film=None):
        """`sound`: OCP has to take it for sound. Without a screen here only that is kept for one who has no player, and one who
        has shouldn't begin on the picture: it goes to a screen in the house."""
        return {"uri": self._uri(tail, url, room), "name": name, "sender": sender, "sure": sure, "sound": self._screenless,
                "film": film is not None, "seconds": (film.end or film.start) - film.start if film else 0}

    def _search(self, phrase):
        said, texts = norm(phrase), self._texts()
        said, room = self._cut_room(said)
        room = room or None
        whole = said                              # "the cartoon channel" is a name, "the cartoon jack frost" is a film
        for extra in sorted(texts["film_words"], key=len, reverse=True):
            said = re.sub(rf"^{re.escape(extra)} (?=.)|(?<=.) {re.escape(extra)}$", "", said)
        lineup = self._lineup()
        best = {}
        for name, channel in self._names(lineup).items():
            sure = max(SequenceMatcher(None, x, name).ratio() if len(name) > 3 else float(x == name) for x in {said, whole})
            if sure >= 0.85 and sure > best.get(channel, 0):
                best[channel] = sure
        for channel, sure in best.items():
            c = lineup[channel]
            yield self._hit(round(sure * 100), channel, c.name, c.sender, c.url or c.site, room)
        for sure, id_, c in self._alike(whole, ((id_, c) for id_, c in self._house.items() if id_ not in lineup), "name"):
            yield self._hit(sure, id_, c["name"], c["sender"], room=room)
        for sure, _, x in self._alike(said, ((x["id"], x) for x in self._library), "title"):
            yield self._hit(sure, self._film_tail(HOUSE_OWN, x["id"], x["title"]), x["title"], str(x.get("year") or ""), room=room)
        films = [(name, film) for name, provider in self._providers.items() if self._is_on(name) for film in provider.find(said, self.lang)[:5]]
        films += [(channel.partition("/")[0], film) for channel, film in (self._lent_films(said)[:5] if len(said) > 3 else [])]
        for name, film in films:
            yield self._hit(100 if norm(film.title) == said else 88, self._film_tail(name, film.id, film.title), film.title,
                            film.by or film.licence, film.url, room, film)

    @staticmethod
    def _alike(said, things, key):
        """The up to five of [(id, thing)] whose name is what was said: [(how sure, id, thing)]."""
        found = []
        for id_, x in things:
            name = norm(x[key])
            sure = 1.0 if said in said_as(name) else SequenceMatcher(None, said, name).ratio() if len(name) > 5 else 0
            if said and sure >= 0.88:
                found.append((round(sure * 100), id_, x))
        return sorted(found, key=lambda f: -f[0])[:5]

    def _ask_player(self, channel, room=None):
        """Voice, screen and panel go the same way as "play …": the media player starts it, and asks us for the page."""
        if self._screenless:                      # no player here to ask
            self._send(channel=channel, room=room or "")
            return

        def told(answer):
            if SCHEME in str((answer or {}).get("SEI")):
                self._give_player(channel, room)
            elif room is not None or channel in self._house:      # nothing here can show it, but another screen can
                self._send(channel=channel, room=room or "")
            else:
                self._say("no_screens")
        self._ask_house(SEI, {}, told, NO_PLAYER)

    def _give_player(self, channel, room=None):
        self._given = self._uri(channel, room=room).partition("//")[2]
        entry = self._entry(channel, room)
        message = self._who()[1] or Message("")
        self.bus.emit(message.forward("ovos.common_play.play", {
            "media": entry, "disambiguation": [entry], "playlist": self._beside(channel, room, entry), "announce_end": False}))

    def _entry(self, channel, room=None):
        c = self._lineup().get(channel)
        name, sender = (c.name, c.sender) if c else (self._house[channel]["name"], self._house[channel]["sender"])
        return MediaEntry(uri=self._uri(channel, room=room), title=name, artist=sender, match_confidence=100, skill_id=media.NAME,
                          media_type=MediaType.TV, playback=PlaybackType.VIDEO).as_dict

    def _beside(self, channel, room, entry):
        """The player's playlist: `entry` with the channels around it, round the end too, so "next" is the next channel."""
        lineup = self._lineup()
        away = room is not None or channel in self._house
        ids = [i for i, c in lineup.items() if i == channel or (self._what_to_send(c, i) if away else c.kind != HOUSE_OWN)]
        if channel not in ids:
            return [entry]
        place, most = ids.index(channel), len(ids) - 1
        before, after = min(BESIDE, most // 2), min(BESIDE, most - most // 2)
        return [entry if not i else self._entry(ids[(place + i) % len(ids)], room) for i in range(-before, after + 1)]

    # -- what the screen shows -----------------------------------------------------------

    def handle_wanted(self, message):
        """The screen has one of our addresses, and asks what to show. `at`: so many seconds of it have been seen."""
        address, at = message.data.get("address") or "", message.data.get("at") or 0
        if not address.startswith(OURS):
            return
        self._for(message)
        with self._lock:
            channel, film, room = self._read(address[len(OURS):])
            if self._tuned[0] == address:
                channel = self._tuned[1]
            if self._closing:
                self._closing.cancel()
            away = room is not None or channel in self._house or bool(film) and film[0] == HOUSE_OWN
            if self._away and not away:          # from another screen to this one
                self._come_home()
            self._address = address
            answer = {"error": "local only"} if self._local_only else {"elsewhere": True} if away else \
                self._film_page(film, at) if film else self._channel_page(channel, at)
        self.bus.emit(message.response({"skill_id": self.skill_id, **answer}))
        if "error" in answer:
            return
        if away:
            self._elsewhere(channel, film, room or "")
        elif not film and self._given != address:      # "next", or found by OCP: what is beside it now?
            self._given = address
            self._new_neighbours(channel)

    def _new_neighbours(self, channel):
        entry = {**self._entry(channel), "uri": f"{SCHEME}//{self._address}"}
        self.bus.emit(Message("ovos.common_play.playlist.set", {"tracks": self._beside(channel, None, entry)}))

    def _elsewhere(self, channel, film, room):
        if channel:
            self._send(channel=channel, room=room)
        elif film[0] == HOUSE_OWN:
            self._send(item=film[1], title=film[2], room=room)
        else:
            self._send(film=self._film_called(*film), room=room)

    def _film_called(self, name, id_, title):
        found = self._providers[name].find(norm(title), self.lang) if name in self._providers else []
        return next((f for f in found if f.id == id_), None) or next((f for _, f in self._lent_films(name=name, id_=id_)), None)

    def _film_page(self, film, at):
        found = self._film_called(*film)
        if not found:
            return {"error": "no such film"}
        self._film, self._on = {"film": found, "start": self._now() - at}, True
        if not at:
            self.bus.emit(Message(BUS + "shown", {"film": found.title}))
        return {"html": page("tv.html", self._params({}))}

    def _channel_page(self, channel, at):
        lineup = self._lineup()
        if channel not in lineup:
            return {"error": "no such channel"}
        self._film, self._channel, self._on = None, channel, True
        if not at:
            self.bus.emit(Message(BUS + "shown", {"channel": channel}))
        c = lineup[channel]
        if c.kind != PLAYER:
            return {"html": page("tv.html", self._params(lineup)), "seconds": RENEW}
        # the station's own player, as it is: nothing of ours in it or on top of it
        return self._from_queue(channel, c.queue, at) if c.queue else {"url": c.url}

    def _from_queue(self, channel, queue, at):
        """One of the player's pages after the other. Each time it is loaded takes a while, that isn't seen of it."""
        turn = self._turn
        if turn["channel"] != channel or at < turn["at"] or not at:
            turn = self._turn = {"channel": channel, "place": 0, "seen": 0, "at": 0}
        turn.update(seen=turn["seen"] + max(0, at - turn["at"] - LOADS), at=at)
        address, seconds = queue[turn["place"] % len(queue)]
        if len(queue) == 1:                      # its player begins again itself
            return {"url": address.replace("{at}", str(int(turn["seen"] % seconds)))}
        if turn["seen"] >= seconds - 1:          # the screen counts in whole seconds
            turn.update(place=turn["place"] + 1, seen=0)
            address, seconds = queue[turn["place"] % len(queue)]
        return {"url": address.replace("{at}", str(int(turn["seen"]))), "seconds": seconds - turn["seen"] + LOADS}

    def handle_paused(self, message):
        if message.data.get("address") == self._address:
            self._pause_there()

    def handle_resumed(self, message):
        if message.data.get("address") == self._address:
            self._resume_there()

    def handle_closed(self, message):
        """The player has stopped it, or goes on with something else. When that is ours too, another screen just gets the next."""
        if message.data.get("address") != self._address:
            return
        self._address, self._tuned = None, (None, None)
        if self._given == message.data["address"]:
            self._given = None
        if self._away:
            self._closing = self._later(CLOSED, self._come_home)
        else:
            self._off()

    def _pause_there(self):
        if self._away:
            self._ask_house("pause", {"output": self._away["output"]})
            self._tell_player(PlayerState.PAUSED)

    def _resume_there(self):
        if self._away:
            self._ask_house("resume", {"output": self._away["output"]})
            self._tell_player(PlayerState.PLAYING)

    def _stop_player(self):
        """When it has something of ours."""
        if self._address and not self._screenless:
            self._address = None
            self.bus.emit(Message("ovos.common_play.stop"))

    # -- the television ------------------------------------------------------------------

    def _later(self, seconds, fn):
        timer = threading.Timer(seconds, fn)
        timer.daemon = True
        timer.start()
        return timer

    def _ready(self, lineup):
        if self._local_only:
            self._say("local_only")
        elif not lineup:
            self._say("no_channels")
        else:
            return True
        return False

    def _params(self, lineup):
        """Everything the page needs to run by itself for AHEAD seconds."""
        texts, films, number, channels, now = self._texts(), [], {}, [], self._now()

        def film(f):
            if f.id not in number:
                number[f.id] = len(films)
                films.append({"title": f.title, "by": f.by, "year": f.year, "licence": f.licence, "url": f.url,
                              "subtitles": f.subtitles or None, "mute": f.mute, "seconds": (f.end or 0) - f.start})
            return number[f.id]

        if self._film:
            f = self._film["film"]
            channels = [{"id": "", "number": "", "name": "", "kind": FILMS, "sender": "", "plan": [[self._film["start"], film(f)]]}]
        else:
            for place, (id_, c) in enumerate(((i, c) for i, c in lineup.items() if c.kind != HOUSE_OWN), 1):
                rows = self._programmes(id_, now, now + AHEAD)
                plan = [[p.start, film(p)] for p in rows] if c.kind == FILMS else [[p.start, p.end, p.title] for p in rows]
                channels.append({"id": id_, "number": place, "name": c.name, "kind": c.kind, "sender": c.sender, "plan": plan,
                                 "url": c.url if c.kind == STREAM else "", "languages": c.any_language})
        return {"channels": channels, "films": films, "channel": self._channel, "one": bool(self._film), "card": CARD,
                "text": texts["screen"], "lang": self.lang, "subtitles": bool(self.settings.get("subtitles", True)),
                "hour12": self._hour12()}

    def _off(self):
        """It is no longer on the screen here."""
        if not self._on:
            return False
        self._on, self._film = False, None
        self.bus.emit(Message(BUS + "hidden", {}))
        return True

    def _turn_off(self):
        on = self._off()
        if on:
            self._stop_player()
        return on

    def _zap(self, step):
        lineup = list(self._can_be_seen(self._lineup()))
        if not self._ready(lineup):
            return
        if not self._away:                        # those of the house aren't here
            lineup = [c for c in lineup if c not in self._house] or lineup
        if self._away:                            # the next one that can be sent there
            channels = self._lineup()
            place = lineup.index(self._away["channel"]) if self._away["channel"] in lineup else -step
            for i in range(1, len(lineup) + 1):
                channel = lineup[(place + step * i) % len(lineup)]
                if self._what_to_send(channels[channel], channel):
                    self._send(channel=channel, output=self._away["output"])
                    return
        place = lineup.index(self._channel) if self._channel in lineup else -step
        channel = lineup[(place + step) % len(lineup)]
        self._ask_player(channel)

    # -- on another screen in the house --------------------------------------------------------

    def _know_screens(self, answer):
        screens = [o for o in (answer or {}).get("outputs") or [] if o.get("video")]
        self._screens = list(dict.fromkeys(o["room"] for o in screens if o.get("room")))
        names, (asked, when) = {o["id"]: o.get("name") or "" for o in screens}, self._house_asked
        there = sorted(o["id"] for o in screens if o.get("state") != "unavailable")
        if there and not self._local_only and (there != asked or self._now() - when > HOUSE_STALE):
            self._house_asked = (there, self._now())
            self._ask_house("channels", {}, lambda a: self._know_channels(a, names))
            self._ask_house("library", {}, lambda a: setattr(self, "_library", (a or {}).get("items") or []))

    def _know_channels(self, answer, names):
        """The channels the house's screens have themselves."""
        found = {}
        for c in (answer or {}).get("channels") or []:
            id_ = f"{HOUSE_OWN}/{own.slug(c['name'], {i.partition('/')[2] for i in found})}"
            found[id_] = {**c, "sender": ", ".join(names.get(o, "") for o in c.get("outputs") or [])}
        new = list(found) != list(self._house)
        self._house = found
        if new:
            self._teach_soon()

    def handle_house(self, message):
        """Something changed among the house's outputs. When ours fell silent before the film was over, somebody has turned it off."""
        outputs = message.data.get("outputs") or []
        self._know_screens({"outputs": outputs})
        now = self._now()
        for away in list(self._aways.values()):
            ours = next((o for o in outputs if o.get("id") == away["output"]), None)
            if now > away["since"] + 20 and (away["until"] is None or now < away["until"] - 20) and \
                    (ours is None or ours.get("state") in ("idle", "unavailable")):
                self._again(away["who"], self._come_home, False)

    def _place(self, said):
        """"in the living room" -> "living room"; None: nothing said."""
        said = norm(said)
        for word in sorted(self._texts()["in"], key=len, reverse=True):
            if said.startswith(f"{norm(word)} "):
                return said[len(norm(word)) + 1:]
        return said or None

    def _cut_room(self, said):
        """("big buck bunny i stuen") -> ("big buck bunny", "stuen"), when the house has a screen in that room."""
        words = said.split()
        for i in range(len(words) - 1, 0, -1):
            room = " ".join(words[i:])
            if any(room == norm(r) or room.startswith(norm(r)) and len(room) - len(norm(r)) <= 4 for r in self._screens):
                before = " ".join(words[:i])
                for word in self._texts()["in"]:
                    before = re.sub(rf"(?<=.) {re.escape(word)}$", "", before)
                return before, room
        return said, ""

    def _what_to_send(self, channel, id_):
        """What another screen can fetch itself of a channel: {"uri", "title", …}, or None. A station's own player is a web page,
        which a television can't show; and a film shown without its sound can't be sent, since it would have it there."""
        if channel.kind == HOUSE_OWN:             # when we are on a screen already, only what that one has
            here = not self._away or self._away["output"] in (self._house.get(id_) or {}).get("outputs", [])
            return {"channel": channel.name, "title": channel.name} if here else None
        if channel.kind == STREAM:
            return {"uri": channel.url, "title": channel.name, "artist": channel.sender}
        if channel.kind != FILMS:
            return None
        now = self._now()
        film = next((p for p in self._programmes(id_, now, now + AHEAD) if not p.mute and p.end - now > 30), None)
        return film and {**self._film_to_send(film), "start": max(0, int(now - film.start - CARD))}

    @staticmethod
    def _film_to_send(film):
        return {"uri": film.url, "title": film.title, "artist": film.by, "duration": max(0, (film.end or 0) - film.start - CARD)}

    def _send(self, channel=None, film=None, room="", output="", item="", title=""):
        """Show it on a screen in the house. The screen fetches it itself, as it was here."""
        if self._local_only:
            self._say("local_only")
            return
        lineup = self._lineup()
        if item:
            what = {"item": item, "title": title}
        elif channel in self._house:
            what = {"channel": self._house[channel]["name"], "title": self._house[channel]["name"]}
        else:
            what = self._film_to_send(film) if film and not film.mute else self._what_to_send(lineup[channel], channel) if channel in lineup else None
        if not what:
            if channel in lineup and lineup[channel].kind == PLAYER:
                self._say("player_only", title=lineup[channel].name)
            else:
                self._say("not_there")
            self._stop_player()
            return
        ask = {k: v for k, v in what.items() if v not in ("", 0, None)}
        ask.update({"video": True}, **({"output": output} if output else {"room": room} if room and not self._is_television(room) else {}))
        anywhere, among = not item and "output" not in ask and "room" not in ask, (self._house.get(channel) or {}).get("outputs") or ()

        def answered(answer):
            error = ((answer or {}).get("error") or {}).get("code") if answer else "no_screen"
            if error == "which" and anywhere and not self._screenless:
                self._find_screen(lambda place: self._ask_house("play", {**ask, **place}, said_where), among=among)
                return
            said_where(answer, error)

        def said_where(answer, error=None):
            error = error or (((answer or {}).get("error") or {}).get("code") if answer else "no_screen")
            if error:
                self._stop_player()
                self._say({"which": "which", "not_there": "not_there", "cannot": "not_there"}.get(error, "no_screen" if error in ("no_screen", "no_room") else "screen_failed"))
                return
            first = not output and self._who()[0] not in self._aways
            there = answer.get("output") or {}
            before = self._aways.get(self._who()[0])
            if before and before["output"] != there.get("id"):      # it moves from one room to another
                self._ask_house("stop", {"output": before["output"]})
            now = self._now()
            seconds = what.get("duration") or 0
            self._away = {"output": there.get("id") or "", "name": there.get("name") or there.get("room") or "", "channel": channel,
                          "since": now, "until": now + seconds - what.get("start", 0) if seconds else None, "timer": None, "who": self._who()}
            self._channel = channel if channel in lineup else self._channel
            if self._away["until"]:
                self._film_ends_in(self._away["until"] - now + 5)
            self._tell_player(PlayerState.PLAYING)
            if first:
                self._say("on_screen", title=what["title"], screen=self._away["name"])
            self.bus.emit(Message(BUS + "shown", {"channel": channel, "film": film.title if film else what["title"], "output": self._away["output"]}))
        if anywhere and self._screenless:
            self._find_screen(lambda place: self._ask_house("play", {**ask, **place}, answered), among=among)
        else:
            self._ask_house("play", ask, answered)

    def _film_ends_in(self, seconds):
        who = self._who()
        self._away["timer"] = self._later(seconds, lambda: self._again(who, self._after_film))

    def _is_television(self, room):
        """"… on the television": no room, but the one there is."""
        return norm(room) in {norm(w) for w in self._texts()["television"]}

    def _after_film(self):
        """The film there should be over: the channel goes on with the next, unless the screen was turned off meanwhile."""
        away = self._away
        if not away:
            return
        if not away["channel"]:
            self._come_home(tell=False)
            return

        def answered(answer):
            if self._away is not away:
                return
            state = (answer or {}).get("state")
            if state == "paused":
                self._film_ends_in(60)
            elif state in ("idle", "playing"):
                self._send(channel=away["channel"], output=away["output"])
            else:
                self._come_home(tell=False)
        self._ask_house("state", {"output": away["output"]}, answered)

    def _come_home(self, tell=True):
        """No longer on another screen. `tell`: stop it there."""
        if not self._away:
            return False
        output, self._away = self._away["output"], None
        if tell:
            self._ask_house("stop", {"output": output})
        self._tell_player(PlayerState.STOPPED)
        self._stop_player()
        self.bus.emit(Message(BUS + "hidden", {}))
        return True

    def _answering(self, message):
        """The sentence we are doing something about."""
        self._for(message)
        self._ask_screen()

    def handle_local_only(self, message):
        """Emkay's "local only": nothing may leave the device, so no television."""
        self._local_only = bool(message.data.get("enabled"))
        if self._local_only:
            self._turn_off()
            for away in list(self._aways.values()):
                self._again(away["who"], self._come_home)

    # -- from the screen ----------------------------------------------------------------------

    def handle_screen_channel(self, message):
        """Somebody changed the channel on the screen. The page shows most itself; a station's own player is ours to put up."""
        channel, lineup = (message.data or {}).get("channel"), self._lineup()
        if channel not in lineup:
            return
        if lineup[channel].kind == PLAYER:
            self._for(message)
            self._ask_player(channel)
        elif not self._on:                       # tapped in the TV guide, or among the channels
            self._for(message)
            self._ask_player(channel)
        else:
            self._channel, self._tuned = channel, (self._address, channel)
            self._new_neighbours(channel)

    def handle_screen_subtitles(self, message):
        self.settings["subtitles"] = bool((message.data or {}).get("on"))
        self.settings.store()

    def handle_screen_starts(self, message):
        """A film's title card came up: the announcer says what it is, as on television."""
        d = message.data or {}
        if not self._get("announcer") or not self._on or not d.get("title"):
            return
        said, when = self._announced              # the picture was away a moment, and the card came again
        if said == d["title"] and self._now() - when < SAID:
            return
        self._announced = (d["title"], self._now())
        say = self._texts()["say"]
        text = say["announce"].format(title=d["title"])
        if d.get("year"):
            text = say["announce_year"].format(title=d["title"], year=d["year"])
        self.speak(text)

    def handle_screen_ended(self, message):
        """The film asked for by name is over."""
        if self._film:
            self._turn_off()

    # -- what you can say ------------------------------------------------------------------------

    def _named(self, message, names):
        """The longest of `names` the sentence has in it."""
        return named(message.data.get("utterance"), names)

    def handle_watch(self, message):
        """"Show UN TV"."""
        self._answering(message)
        names = self._names(lineup := self._lineup())
        name = self._named(message, names)
        if self._ready(lineup):
            room = self._place(message.data.get("place"))
            self._ask_player(names[name] if name else self._first(lineup), room)

    def _first(self, lineup):
        """The channel that was on last, else the first."""
        lineup = self._can_be_seen(lineup) or lineup
        return self._channel if self._channel in lineup else next(iter(lineup))

    @intent_handler("start.intent")
    def handle_start(self, message):
        """"Turn on the TV channels"."""
        self._answering(message)
        lineup = self._lineup()
        if self._ready(lineup):
            self._ask_player(self._first(lineup))

    def _where(self, message):
        room = norm(message.data.get("room"))
        return {"room": room} if room and not self._is_television(room) else {}

    @intent_handler("tv_on.intent")
    def handle_tv_on(self, message):
        """"Turn on the TV in the bedroom": the television there. Without one in the house, it is this one."""
        self._answering(message)
        where = self._where(message)

        def answered(answer):
            if answer and answer.get("ok"):
                self._say("tv_on", screen=answer["output"].get("name"))
            elif not where and ((answer or {}).get("error") or {}).get("code") in (None, "no_screen", "cannot"):
                self.handle_start(message)
            else:
                self._screen_error(answer)
        self._ask_television("power", {"on": True, **where}, answered)

    @intent_handler("tv_off.intent")
    def handle_tv_off(self, message):
        self._answering(message)
        where = self._where(message)
        if not where and self._on:
            self._turn_off()
            return

        def answered(answer):
            if answer and answer.get("ok"):
                self._say("tv_off", screen=answer["output"].get("name"))
                self._come_home(tell=False)
            elif not self._come_home():
                self._screen_error(answer)
        self._ask_television("power", {"on": False, **where}, answered)

    @intent_handler("source.intent")
    def handle_source(self, message):
        """"Switch the TV to HDMI 1", "open Netflix on the TV"."""
        self._answering(message)
        source = message.data.get("source") or ""

        def answered(answer):
            if answer and answer.get("ok"):
                self._say("source", source=answer["source"], screen=answer["output"].get("name"))
            elif ((answer or {}).get("error") or {}).get("code") == "no_source":
                self._say("no_source", source=source)
            else:
                self._screen_error(answer)
        self._ask_television("source", {"source": source, **self._where(message)}, answered)

    def _screen_error(self, answer):
        code = ((answer or {}).get("error") or {}).get("code") or "no_screen"
        self._say("which" if code == "which" else "no_screen" if code in ("no_screen", "no_room") else "screen_failed")

    @intent_handler("next.intent")
    def handle_next(self, message):
        self._answering(message)
        self._zap(1)

    @intent_handler("previous.intent")
    def handle_previous(self, message):
        self._answering(message)
        self._zap(-1)

    @intent_handler("list.intent")
    def handle_list(self, message):
        self._answering(message)
        lineup, texts = self._lineup(), self._texts()
        names = [c.name for c in lineup.values()]
        if not names:
            self._say("no_channels")
            return
        self._show_channels(lineup, texts)
        if len(names) > SAY_MOST:
            self._say("list_many", count=len(names), list=self._and(names[:SAY_MOST], texts))
        else:
            self._say("list", list=self._and(names, texts))
        if not self._on and self._listing(ask=False) is None:
            self._later(LOGOS, lambda: self._show_logos(lineup, texts))

    def _show_logos(self, lineup, texts):
        """The TV guide wasn't here: the page again, with the logos and what is on now."""
        if not self._on and self._listing():
            self._show_channels(lineup, texts)

    def _show_channels(self, lineup, texts):
        """All of them on the screen: tap one to see it."""
        if self._on:                              # the television is on: words are enough
            return
        now, rows = self._now(), []
        for id_, c in lineup.items():
            on = next((p for p in self._programmes(id_, now, now + 1) if p.start <= now), None)
            rows.append(f"<section data-channel=\"{html.escape(id_)}\">{self._head(c.name, c)}"
                        + (f"<p class=on>{html.escape(on.title)}</p>" if on else "") + f"<p><i>{html.escape(c.sender)}</i></p></section>")
        self.gui.show_html(page("guide.html", None).replace("<!--HEADING-->", html.escape(texts["screen"]["channels"]))
                           .replace("<!--ROWS-->", "".join(rows)), override_idle=60)

    def _head(self, name, channel=None):
        """A channel's name with its logo, or its first letter."""
        logo = self._logo(name, channel)
        picture = f'<img src="{html.escape(logo)}" alt="" onerror="this.remove()">' if logo else ""
        return f"<h2><span class=logo data-letter=\"{html.escape(name[:1].upper())}\">{picture}</span>{html.escape(name)}</h2>"

    @staticmethod
    def _and(names, texts):
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" {texts['say']['and']} " + names[-1]

    def can_stop(self, message=None) -> bool:
        """ovos-workshop asks before it stops a skill: only while the television is on."""
        if self._screenless:
            return self._has_there(message or dig_for_message())
        return self._on or bool(self._away)

    def stop(self):
        if self._screenless and not self._has_there(dig_for_message()):
            return False
        return self._come_home() or self._turn_off()

    # -- what is on television --------------------------------------------------------------------

    def _hour12(self):
        return self.config_core.get("time_format", "full") == "half"

    def _zone(self):
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(((self.location or {}).get("timezone") or {}).get("code") or "UTC")
        except Exception:  # noqa: BLE001 - no time zones on the device
            return datetime.timezone.utc

    def _clock(self, when):
        return clock(when, self._zone(), self._hour12())

    def _listing_country(self):
        return self._get("country") or self._country()

    def _wanted(self):
        return self._get("listed") or listings.FIRST.get(self._listing_country(), [])

    @staticmethod
    def _fetch(address):
        import requests
        answer = requests.get(address, timeout=60)
        answer.raise_for_status()
        return answer.content

    def _listing(self, ask=True):
        """{channel: programmes}, read again when it is old or for other channels; None: not to be had. `ask` False: only
        what is on the device."""
        asked = [ROWS, self._listing_country(), self._get("xmltv"), self._wanted()]
        file = Path(self.file_system.path) / "listings.json"
        if self._listed is None and file.is_file():
            try:
                self._listed = json.loads(file.read_text(encoding="utf-8"))
            except ValueError:
                pass
        have = self._listed if self._listed and self._listed["asked"] == asked else None
        if have and (not ask or self._now() - have["made"] < STALE):
            return have["programmes"]
        lent = None if asked[2] else self._lent_listing(asked[3])
        if lent:                                  # the house has it: 20 megabytes need not come here too
            return lent
        if ask and not self._local_only and listings.addresses(asked[1], asked[2], datetime.date.today()):
            try:
                today = datetime.datetime.fromtimestamp(self._now(), datetime.timezone.utc).date()
                got = listings.fetch(*asked[1:], today, self._fetch)
                self._listed = {"asked": asked, "made": self._now(), **got}
                file.write_text(json.dumps(self._listed, ensure_ascii=False), encoding="utf-8")
                return got["programmes"]
            except Exception as e:  # noqa: BLE001 - offline, or no answer
                self.log.warning(f"no TV listings: {e}")
        return have["programmes"] if have else None

    def _window(self, utterance):
        """(from, to, spoken day or "") that "tonight", "tomorrow" or "on Friday" is; nothing said: now."""
        return window(utterance, self._texts()["days"], self._now(), self._zone())

    def _programme(self, message, only=None, kind=None):
        """Say what is worth seeing (highlights.py), and show it with everything else that is on. `only`: one channel;
        `kind`: films or sport."""
        programmes = self._listing()
        if programmes is None:
            self._say("no_listings")
            return
        start, end, day = self._window(message.data.get("utterance"))
        if kind and not day:                      # "is there a film on TV?" means the rest of the day
            end = start + 9 * 3600
        texts, now = self._texts(), self._now()
        by_key = {listings.key(n): rows for n, rows in programmes.items()}
        channels = {n: by_key.get(listings.key(n)) or [] for n in ([only] if only else self._wanted())}
        ahead = end if day or kind or not only else start + 4 * 3600
        rows = [(n, found) for n, shown in channels.items() if (found := listings.on_between(shown, start, ahead))]
        if kind:
            told = highlights.best(channels, list(channels), start - 1800, end, kind)
        elif only:
            told = [(only, r) for r in ([r for r in rows[0][1] if r[4] != highlights.NEWS] or rows[0][1])[:3]] if rows else []
        elif day:
            told = highlights.best(channels, list(channels), start, end)
        else:                                     # on now: the best of it, but news too if there is little else
            value = {n: highlights.worth(f[0], highlights.often(channels[n])[f[0][2]], i) for i, (n, f) in enumerate(rows)}
            told = [(n, f[0]) for n, f in sorted(rows, key=lambda x: -value[x[0]])[:4]]
        if not told and not kind:
            told = [(n, f[0]) for n, f in rows[:3]]
        if not told:
            self._say("nothing_on")
            return
        say, parts = texts["say"], []
        for channel, r in told:
            title = r[2] + (f", {texts['kinds'][r[4]]}" if not kind and r[4] in texts["kinds"] else "")
            parts.append(say["is_on"].format(channel=channel, title=title) if r[0] <= now else
                         say["at"].format(time=self._clock(r[0]), title=title) if only else
                         say["channel_at"].format(channel=channel, time=self._clock(r[0]), title=title))
        self._show_programme(day[:1].upper() + day[1:] if day else texts["screen"]["now"], rows, told if not only else [], now, texts)
        self.speak(" ".join(([day[:1].upper() + day[1:] + "."] if day else []) + parts))

    def _show_programme(self, heading, rows, told, now, texts):
        """The whole evening on the screen: what is worth seeing first, then channel by channel, the news in grey."""
        if self._on:                              # the television is on: words are enough
            return

        def line(r, channel=""):
            more = ", ".join(x for x in (channel, texts["kinds"].get(r[4], "") if channel else "", r[6], r[3]) if x)
            style = "on" if r[0] <= now else "news" if r[4] == highlights.NEWS else ""
            return (f"<p{f' class={style}' if style and not channel else ''}><b>{self._clock(r[0])}</b> {html.escape(r[2])}"
                    + (f" <i>{html.escape(more)}</i>" if more else "") + "</p>")
        here = {listings.key(c.name): (id_, c) for id_, c in reversed(self._lineup().items())}      # those one can see: tap them

        def section(name):
            id_, channel = here.get(listings.key(name)) or (None, None)
            return "<section" + (f" data-channel=\"{html.escape(id_)}\"" if id_ else "") + ">" + self._head(name, channel)
        body = "".join(section(n) + "".join(line(r) for r in found[:7]) + "</section>" for n, found in rows)
        best = f"<section class=best><h2>{html.escape(texts['screen']['best'])}</h2>" + "".join(line(r, n) for n, r in told) + "</section>" if told else ""
        source = "" if self._get("xmltv") else listings.CREDIT[listings.SOURCES[self._listing_country()][0]]
        self.gui.show_html(page("guide.html", None).replace("<!--HEADING-->", html.escape(heading)).replace("<!--ROWS-->", best + body)
                           .replace("<!--SOURCE-->", html.escape(source)), override_idle=60)

    @intent_handler("now.intent")
    def handle_now(self, message):
        """"What is on TV tonight?" """
        self._answering(message)
        self._programme(message)

    @intent_handler("films.intent")
    def handle_films(self, message):
        """"Which films are on TV on Friday?" """
        self._answering(message)
        self._programme(message, kind=highlights.FILM)

    @intent_handler("sport.intent")
    def handle_sport(self, message):
        self._answering(message)
        self._programme(message, kind=highlights.SPORT)

    def handle_on(self, message):
        """"What is on DR1 tonight?": a channel of the listings, or one that can be seen here."""
        self._answering(message)
        listed = {norm(n): n for n in self._wanted()}
        name = self._named(message, listed)
        if name:
            self._programme(message, listed[name])
            return
        names = self._names(lineup := self._lineup())
        name = self._named(message, names)
        if not name:
            self._programme(message)
            return
        channel, now, say = names[name], self._now(), self._texts()["say"]
        rows = self._programmes(channel, now, now + AHEAD, ask=True)
        on = next((p for p in rows if p.start <= now and (p.end or now + 1) > now), None)
        after = next((p for p in rows if p.start > now), None)
        parts = [say["is_on"].format(channel=lineup[channel].name, title=on.title)] if on else []
        parts += [say["at"].format(time=self._clock(after.start), title=after.title)] if after else []
        self.speak(" ".join(parts) or say["nothing_on"])

    @intent_handler("when.intent")
    def handle_when(self, message):
        """"When is Barnaby on Friday?" """
        self._answering(message)
        words = strip_days(message.data.get("programme"), self._texts()["days"])
        programmes = self._listing()
        if programmes is None:
            self._say("no_listings")
            return
        answer, _ = self._when(programmes, words, message.data.get("utterance"))
        self.speak(answer or self._texts()["say"]["not_found"].format(title=words))

    def _when(self, programmes, words, utterance, least=0.0):
        """(the answer, how sure), or (None, 0)."""
        texts, days = self._texts(), self._texts()["days"]
        hits = [h for h in listings.search(programmes, words, self._now()) if sure(words, h[0][2]) >= least]
        start, end, day = self._window(utterance)
        if day:                                   # that whole day
            date = datetime.datetime.fromtimestamp(start, self._zone()).date()
            hits = [h for h in hits if datetime.datetime.fromtimestamp(h[0][0], self._zone()).date() == date]
        parts = []
        for r, channel in hits[:2]:
            day = day_said(r[0], days, self._now(), self._zone())
            parts.append(texts["say"]["when"].format(title=r[2], channel=channel, time=f"{day} {self._clock(r[0])}".strip()))
        return (" ".join(parts), max(sure(words, h[0][2]) for h in hits)) if parts else (None, 0)

    @common_query()
    def answer_when(self, phrase, lang):
        """"When is Barnaby?": nobody said television, and it may be about anything. So only when there is such a
        programme, and only from the listings on the device already: others are waiting to answer too."""
        file = Path(__file__).parent / "locale" / self.lang / "sentences.json"
        if not file.is_file():
            return None, 0
        words = asked(phrase, json.loads(file.read_text(encoding="utf-8"))["asked"], self._texts()["days"])
        programmes = self._listing(ask=False) if words else None
        return self._when(programmes, words, phrase, 0.7) if programmes else (None, 0)

    # -- the control panel ----------------------------------------------------------------------------

    def panel_channels(self, message):
        """Every channel, who sends it, and what is on now."""
        items, now = [], self._now()
        for id_, c in self._lineup().items():
            on = next((p for p in self._programmes(id_, now, now + 1) if p.start <= now), None)
            items.append({"id": id_, "name": c.name, "now": on.title if on else "–", "sender": c.sender})
        self.bus.emit(message.response({"items": items, "shown": self._channel if self._on else None}))

    def panel_show(self, message):
        channel = (message.data or {}).get("id")
        if channel not in self._lineup():
            self.bus.emit(message.response({"error": "unknown channel"}))
            return
        self._for(message)
        self._ask_player(channel)
        self.bus.emit(message.response({"shown": channel}))

    def panel_hide(self, message):
        self._for(message)
        self.bus.emit(message.response({"hidden": self._come_home() if self._screenless else self._turn_off()}))

    def panel_providers(self, message):
        items = []
        for name, p in self._providers.items():
            terms, on = getattr(p, "terms", None) or {}, self._is_on(name)
            about = terms.get(self.lang) or terms.get("en-US") or ""
            if about and self._screenless:        # what is accepted here is lent
                about += " " + self._texts()["say"]["lends"]
            items.append({"id": name, "name": getattr(p, "title", "") or name, "about": about,
                          "on": on, "ask": bool(terms) and not on, "can": not terms and not on})
        if house.BROWSER and self._lent["channels"]:
            say, on = self._texts()["say"], LENT not in self._get("off")
            items.append({"id": LENT, "name": say["lent_name"], "about": say["lent_about"], "on": on, "ask": False, "can": not on})
        self.bus.emit(message.response({"items": items}))

    def panel_turn(self, message):
        name = (message.data or {}).get("id")
        if name == LENT and house.BROWSER:
            on = LENT in self._get("off")
            self._set("off", [n for n in self._get("off") if n != LENT] + ([] if on else [LENT]))
            self._changed_channels()
            self.bus.emit(message.response({"on": on}))
            return
        if name not in self._providers:
            self.bus.emit(message.response({"error": "unknown provider"}))
            return
        on, where = not self._is_on(name), "accepted" if getattr(self._providers[name], "terms", None) else "off"
        have = [n for n in self._get(where) if n != name]
        self._set(where, have + [name] if on == (where == "accepted") else have)
        self._changed_channels()
        self.bus.emit(message.response({"on": on}))

    def _changed_channels(self):
        if self._on and not self._film and self._channel not in self._lineup():
            self._turn_off()
        self._changed()

    def panel_own(self, message):
        self.bus.emit(message.response({"items": [{"id": o["id"], "name": o["name"], "url": o["url"]} for o in self._get("own")]}))

    def panel_own_add(self, message):
        """One stream or a list of them. The user says themselves that they may watch them this way."""
        self.bus.emit(message.response(self._add_own(message.data or {})))

    def _add_own(self, data):
        address, name = (data.get("link") or "").strip(), " ".join((data.get("name") or "").split())[:80]
        if not re.match(r"^https://[^\s\"'<>]+$", address):
            return {"error": "tv.own_bad"}
        if data.get("sure") is not True:
            return {"error": "tv.own_must"}
        found = [{"name": name, "url": address}] if own.good(address) and name else []
        if not found:                             # no name, or not a stream by its address: a list?
            if self._local_only:
                return {"error": "tv.own_failed"}
            try:
                text = self._fetch(address).decode("utf-8", "replace")
            except Exception as e:  # noqa: BLE001
                self.log.warning(f"no answer from the list: {type(e).__name__}")     # its address may hold a password
                return {"error": "tv.own_failed"}
            if own.is_list(text):
                found, _ = own.read_list(text)
                if not found:
                    return {"error": "tv.own_none"}
            else:
                return {"error": "tv.own_name" if own.good(address) else "tv.own_bad"}
        have = list(self._get("own"))
        for f in found:
            if f["url"] not in [h["url"] for h in have]:
                have.append({"id": own.slug(f["name"], {h["id"] for h in have}), **f})
        added = len(have) - len(self._get("own"))
        self._set("own", have)
        self._changed()
        return {"added": added}

    def panel_own_remove(self, message):
        gone = (message.data or {}).get("id")
        left = [o for o in self._get("own") if o["id"] != gone]
        self.bus.emit(message.response({"removed": len(left) < len(self._get("own"))}))
        self._set("own", left)
        self._changed_channels()

    def panel_listed(self, message):
        """The channels the listings know, those chosen first."""
        self._listing()
        names = (self._listed or {}).get("names") or (self._lent["names"] if house.BROWSER else [])
        chosen = {listings.key(n) for n in self._wanted()}
        items = [{"id": n, "name": n, "on": listings.key(n) in chosen} for n in dict.fromkeys([*self._wanted(), *names])
                 if n in names or listings.key(n) not in {listings.key(x) for x in names}]
        self.bus.emit(message.response({"items": sorted(items, key=lambda i: not i["on"])}))

    def panel_listed_turn(self, message):
        name, chosen = (message.data or {}).get("id"), list(self._wanted())
        on = listings.key(name) not in {listings.key(c) for c in chosen}
        self._set("listed", chosen + [name] if on else [c for c in chosen if listings.key(c) != listings.key(name)])
        self._teach_soon()
        self.bus.emit(message.response({"on": on}))

    def panel_listed_settings(self, message):
        self.bus.emit(message.response({"country": self._get("country"), "xmltv": self._get("xmltv"), "announcer": self._get("announcer")}))

    def panel_listed_save(self, message):
        d = message.data or {}
        country, address = str(d.get("country") or "").upper(), str(d.get("xmltv") or "").strip()
        if country and country not in listings.SOURCES or address and not address.startswith("https://"):
            self.bus.emit(message.response({"error": "tv.xmltv_bad"}))
            return
        if country != self._get("country"):
            self._set("listed", [])
        self._set("country", country)
        self._set("xmltv", address)
        self._set("announcer", d.get("announcer") is not False)
        self._teach_soon()
        self.bus.emit(message.response({"saved": True}))


def page(name, params):
    text = (Path(__file__).parent / name).read_text(encoding="utf-8")
    if params is None:
        return text
    # "</" would end the script the parameters stand in
    head, rest = text.split("/*PARAMS*/", 1)
    return head + json.dumps(params, ensure_ascii=False).replace("</", "<\\/") + rest.split("/*END*/", 1)[1]
