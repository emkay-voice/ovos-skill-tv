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

"""The television, and a TV guide one can ask. The channels, their providers and what the user has chosen of them are
ovos-media-provider-tv's, which also finds them for "play …"; more come from the house. Everything plays through OVOS' media
player (OCP), so "pause", "next" and "stop" are the same as for music, and the screen (ovos-video-plugin-browser) asks here what
to show at an address. It also knows what is on ordinary television (listings.py). See README.md.
"""
import datetime
import html
import json
import re
import threading
import time
from pathlib import Path

from ovos_broadcast_guide import asked, clock, day_said, named, norm, strip_days, sure, window
from ovos_bus_client.message import Message, dig_for_message
from ovos_media_provider_tv.behind import about, behind, not_shown
from ovos_media_provider_tv.channels import HOUSE, OURS, OWN, SCHEME, here, read_tail
from ovos_media_provider_tv.own import slug
from ovos_media_provider_tv.panel import entry, play_message
from ovos_media_provider_tv.provider import FILMS, PLAYER, STREAM, Programme
from ovos_utils import classproperty
from ovos_utils.ocp import PlayerState
from ovos_utils.process_utils import RuntimeRequirements
from ovos_workshop.decorators import common_query, intent_handler
from ovos_workshop.skills import OVOSSkill

from . import highlights, house, listings
from .house import SCREENS

BUS = "ovos.tv."
DEFAULTS = {
    "announcer": True,      # says what the film is, when it starts
    "country": "",          # for the listings; empty: where the device is
    "listed": [],           # the channels to know the programmes of; empty: the country's largest
    "xmltv": "",            # an XMLTV address of the user's own
}
#: the page gets what is on this far ahead, and a new page before it runs out (seconds)
AHEAD, RENEW = 12 * 3600, 11 * 3600
#: every film has its title card first (seconds). Providers leave room for it.
CARD = 10
#: a channel's name stands alone on the screen before the picture, never on top of it (seconds)
NAME = 3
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
#: a player needs so long to load; the next in its queue waits for it (seconds)
LOADS = 6
#: the channels of the house's screens are asked for again when they are older than this (seconds)
HOUSE_STALE = 900
#: seconds before new channels' names are learned
LEARN = 1
#: the rows of listings.py as they are now; older ones on the device are read again
ROWS = 4
#: the screen asks for a page, and says what becomes of it
PAGE = "ovos.webplayer."
SEI = "ovos.common_play.SEI.get"
#: so many channels on each side of the one shown are in the player's playlist, for "next" and "previous"
BESIDE = 3
#: one page is gone; if no other of ours comes within this time, it was "stop" (seconds)
CLOSED = 1


class TVSkill(house.HouseMixin, OVOSSkill):

    @classproperty
    def runtime_requirements(self):
        return RuntimeRequirements(
            internet_before_load=False, network_before_load=False,
            requires_internet=True, requires_network=True,
            no_internet_fallback=False, no_network_fallback=False)

    def __init__(self, *args, **kwargs):
        self._now = time.time                    # the tests use their own
        self._tv = here()                        # the channels, and what the user has chosen of them
        self._on = False                         # the television is on, on the screen here
        self._address = None                     # what the media player has of ours: "tv/archive/space"
        self._given = None                       # ... and the one whose neighbours are in its playlist
        self._tuned = (None, None)               # (address, channel): changed on the screen, so it isn't the address' own
        self._channel = None                     # the channel on, or last on: "provider/channel"
        self._film = None                        # one film by its name: {"film": Programme, "start": when}
        self._turn = {"channel": None, "place": 0, "seen": 0, "at": 0}     # in a player's queue: which, and seconds seen of it
        self._announced = ("", 0)
        self._silent = ""                        # the channel said not to be on, since somebody asked for it
        self._closing = None                     # timer: is it "stop", or the next one?
        self._screens = []                       # the rooms with a screen, as the house names them
        self._house = {}                         # {"house/dr1": {"name", "outputs", "now", "next"}}: channels of the house's screens
        self._library = []                       # films and series there: {"id", "title", "kind", "year"}
        self._house_asked = (None, 0)            # for which screens, and when
        self._learn = None                       # timer: the sentences with the channels' names
        self._learning, self._learn_again = False, False
        self._guided = []                        # the channels here whose programmes this country's TV guide has: their names there
        self._lock = threading.RLock()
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
        self.add_event("ovos.common_play.play", self._caught)
        for msg_type in ("ovos.local_only.changed", "ovos.local_only.status.response"):
            self.add_event(msg_type, self.handle_local_only)
        self.add_event(BUS + "changed", self.handle_changed)
        self.add_event(BUS + "told.get", lambda m: self.bus.emit(Message(BUS + "told", self._tv.told)))
        self.add_event(SCREENS + "changed", self.handle_house)
        for name, handler in (("channel", self.handle_screen_channel), ("subtitles", self.handle_screen_subtitles),
                              ("starts", self.handle_screen_starts), ("silent", self.handle_screen_silent), ("ended", self.handle_screen_ended)):
            self.gui.register_handler(name, handler)
        for msg_type, handler in (("channels", self.panel_channels), ("show", self.panel_show), ("hide", self.panel_hide),
                                  ("listed", self.panel_listed), ("listed.turn", self.panel_listed_turn),
                                  ("listed.settings", self.panel_listed_settings), ("listed.save", self.panel_listed_save)):
            self.add_event(BUS + msg_type, handler)
        self._listen_to_house()
        self._tell()
        self._teach()
        self.bus.emit(Message("ovos.local_only.status"))
        self._ask_house("get", {}, self._know_screens)

    def _tell(self):
        """ovos-media-provider-tv finds "play …" too, and needs what only we know: that we are here to show it, and what the
        house has. It may run in another process."""
        told = {"screenless": self._screenless, "rooms": self._screens, "house": self._house, "library": self._library, **self._borrowable()}
        if told != self._tv.told:
            self._tv.told = told
            if not house.BROWSER:
                self.bus.emit(Message(BUS + "told", told))

    def _teach_soon(self):
        """Learning them can take a while on a small device, so whoever changed it gets
        their answer first, and more changes at once are learned together."""
        if self._learn:
            self._learn.cancel()
        self._learn = self._later(LEARN, self._teach)

    def handle_changed(self, message=None):
        """There are other channels than before."""
        self._tv.reread()
        self._tv.load_providers()
        if self._on and not self._film and self._channel not in self._lineup():
            self._turn_off()
        self._teach_soon()
        if self._on and not self._film and self._kind(self._channel) != PLAYER:
            self.bus.emit(Message(PAGE + "changed", {"address": self._address}))

    def _kind(self, channel):
        return getattr(self._lineup().get(channel), "kind", None)

    def shutdown(self):
        self._tv.told = {}
        self.bus.emit(Message(BUS + "told", {}))
        for timer in (self._learn, self._closing):
            if timer:
                timer.cancel()
        self._end_house()

    def _get(self, key):
        return self.settings.get(key, DEFAULTS[key])

    def _set(self, key, value):
        self.settings[key] = value
        self.settings.store()

    def _lineup(self):
        """{"provider/channel": Channel}, in order: what can be seen here, last what the house lends."""
        return self._tv.lineup(self.lang)

    def _programmes(self, channel, start, end, ask=False):
        """`ask`: somebody waits for this very answer, so another country's TV guide may be fetched for it."""
        name, _, id_ = channel.partition("/")
        if name == OWN or self._tv.local_only:      # a provider may have to ask the net
            return []
        if name == HOUSE:
            c = self._house.get(channel) or {}
            return [Programme(p["start"], p["title"], p.get("end")) for p in (c.get("now"), c.get("next"))
                    if p and p.get("start") and p["start"] < end and (p.get("end") or end) > start]
        self._refresh_lent()
        told = []
        if name in self._tv.providers and self._tv.is_on(name):
            try:
                told = self._tv.providers[name].programmes(id_, start, end, self.lang)
            except Exception as e:  # noqa: BLE001
                self.log.warning(f"no programme from {name}: {e}")
        return told or self._lent_programmes(channel, start, end) or self._from_listing(channel, start, end, ask)

    def _from_listing(self, channel, start, end, ask=False):
        """A provider may have a channel and not its programmes: the TV guide on the device has those of DR1, and France's has
        those of France 24."""
        c = self._lineup().get(channel)
        if not c or c.kind == FILMS:
            return []
        ours = bool(c.listing) and c.listing[0] == self._listing_country()
        names = {listings.key(n) for n in (c.name, *(c.listing[1:] if ours else ()))}
        for name, rows in (self._listing(ask=ask and ours) or {}).items():
            if listings.key(name) in names:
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
        if self._tv.local_only:                      # it comes from the net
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

    def _teach(self):
        """Learning takes a while, and the next change may come meanwhile: then once more afterwards, never two at once. The
        older of them would have the last word."""
        with self._lock:
            self._learn_again = True
            if self._learning:
                return
            self._learning = True
        try:
            while self._more_to_learn():
                self._learn_names()
        except Exception:
            self._learning = False
            raise

    def _more_to_learn(self):
        with self._lock:
            self._learning, self._learn_again = self._learn_again, False
            return self._learning

    def _learn_names(self):
        """The sentences with a channel's name in them. The names come from the providers and the listings, so these
        can't stand in a file of the skill's: they are written when the channels are known."""
        lineup = self._lineup()
        self._guided = [c.listing[1] for c in lineup.values() if c.listing and c.listing[0] == self._listing_country()]
        watch = [n for n in self._tv.names(lineup) if n]
        listed = [norm(n) for n in self._wanted()]
        lang, folder = self.lang, Path(self.file_system.path)
        try:
            lines = json.loads((Path(__file__).parent / "locale" / lang / "sentences.json").read_text(encoding="utf-8"))
        except OSError:
            return
        # those we may not show are asked for too, and it is said why
        for name, names, handler in (("watch", watch + list(not_shown(lang)), self.handle_watch), ("on", listed + watch, self.handle_on),
                                     ("behind", watch, self.handle_behind)):
            names = list(dict.fromkeys(names))
            # with a room only in one way of saying it: the device has to learn every sentence with every name
            told = lines[name] + ([f"{lines[name][0]} {{place}}"] if name == "watch" else [])
            text = "\n".join(line.replace("{N}", "(" + "|".join(names) + ")") for line in told) if names else ""
            file = folder / f"{lang}.{name}.intent"
            before = file.read_text(encoding="utf-8") if name in self._taught and file.is_file() else ""
            text = text and text + "\n"
            if before == text:
                continue
            file.write_text(text, encoding="utf-8")
            topic = self._topic(f"{name}.intent")
            if before:
                self.intent_service.remove_intent(f"{name}.intent")
            if not text:                         # the last channel is gone
                continue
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

    def _ask_player(self, channel, room=None):
        """Voice, screen and panel go the same way as "play …": the media player starts it, and asks us for the page."""
        self._silent = ""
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
        self._given = self._tv.uri(channel, room=room).partition("//")[2]
        media = self._entry(channel, room)
        self.bus.emit(play_message(self._who()[1] or Message(""), media, self._beside(channel, room, media)))

    def _entry(self, channel, room=None):
        c = self._lineup().get(channel)
        name, sender = (c.name, c.sender) if c else (self._house[channel]["name"], self._house[channel]["sender"])
        return entry(self._tv.uri(channel, room=room), name, sender)

    def _beside(self, channel, room, media):
        """The player's playlist: `media` with the channels around it, round the end too, so "next" is the next channel."""
        lineup = self._lineup()
        away = room is not None or channel in self._house
        ids = [i for i, c in lineup.items() if i == channel or (self._what_to_send(c, i) if away else c.kind != HOUSE)]
        if channel not in ids:
            return [media]
        place, most = ids.index(channel), len(ids) - 1
        before, after = min(BESIDE, most // 2), min(BESIDE, most - most // 2)
        return [media if not i else self._entry(ids[(place + i) % len(ids)], room) for i in range(-before, after + 1)]

    # -- what the screen shows -----------------------------------------------------------

    def handle_wanted(self, message):
        """The screen has one of our addresses, and asks what to show. `at`: so many seconds of it have been seen."""
        address, at = message.data.get("address") or "", message.data.get("at") or 0
        if not address.startswith(OURS):
            return
        self._for(message)
        with self._lock:
            channel, film, room = read_tail(address[len(OURS):])
            if self._tuned[0] == address:
                channel = self._tuned[1]
            if self._closing:
                self._closing.cancel()
            away = room is not None or channel in self._house or bool(film) and film[0] == HOUSE
            if self._away and not away:          # from another screen to this one
                self._come_home()
            self._address = address
            answer = {"error": "local only"} if self._tv.local_only else {"elsewhere": True} if away else \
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
        media = {**self._entry(channel), "uri": f"{SCHEME}//{self._address}"}
        self.bus.emit(Message("ovos.common_play.playlist.set", {"tracks": self._beside(channel, None, media)}))

    def _elsewhere(self, channel, film, room):
        if channel:
            self._send(channel=channel, room=room)
        elif film[0] == HOUSE:
            self._send(item=film[1], title=film[2], room=room)
        else:
            self._send(film=self._film_called(*film), room=room)

    def _film_called(self, name, id_, title):
        found = self._tv.providers[name].find(norm(title), self.lang) if name in self._tv.providers else []
        return next((f for f in found if f.id == id_), None) or self._lent_film(name, id_)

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
        if at < NAME:
            return {"html": page("tv.html", self._params(lineup, channel)), "seconds": NAME - at}
        # the station's own player, as it is: nothing of ours in it or on top of it
        return self._from_queue(channel, c.queue, at - NAME) if c.queue else {"url": c.url}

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
        if self._tv.local_only:
            self._say("local_only")
        elif not lineup:
            self._say("no_channels")
        else:
            return True
        return False

    def _params(self, lineup, only=None):
        """Everything the page needs to run by itself for AHEAD seconds. `only`: just the name of this one."""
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
            for place, (id_, c) in enumerate(((i, c) for i, c in lineup.items() if c.kind != HOUSE), 1):
                if only and id_ != only:
                    continue
                rows = self._programmes(id_, now, now + AHEAD)
                plan = [[p.start, film(p)] for p in rows] if c.kind == FILMS else [[p.start, p.end, p.title] for p in rows]
                channels.append({"id": id_, "number": place, "name": c.name, "kind": c.kind, "sender": c.sender, "plan": plan,
                                 "url": c.url if c.kind == STREAM else "", "languages": c.any_language, "sometimes": c.sometimes})
        return {"channels": channels, "films": films, "channel": self._channel, "one": bool(self._film), "card": CARD, "name": NAME,
                "only": bool(only),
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
        if there and not self._tv.local_only and (there != asked or self._now() - when > HOUSE_STALE):
            self._house_asked = (there, self._now())
            self._ask_house("channels", {}, lambda a: self._know_channels(a, names))
            self._ask_house("library", {}, self._know_library)
        self._tell()

    def _know_library(self, answer):
        self._library = (answer or {}).get("items") or []
        self._tell()

    def _know_channels(self, answer, names):
        """The channels the house's screens have themselves."""
        found = {}
        for c in (answer or {}).get("channels") or []:
            id_ = f"{HOUSE}/{slug(c['name'], {i.partition('/')[2] for i in found})}"
            found[id_] = {**c, "sender": ", ".join(names.get(o, "") for o in c.get("outputs") or [])}
        new = list(found) != list(self._house)
        self._house = found
        self._tell()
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
        if channel.kind == HOUSE:             # when we are on a screen already, only what that one has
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
        if self._tv.local_only:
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
        self._tv.local_only = bool(message.data.get("enabled"))
        if self._tv.local_only:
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

    def handle_screen_silent(self, message):
        """A channel that only sends now and then has no picture."""
        id_ = (message.data or {}).get("channel")
        c = self._lineup().get(id_)
        if c and self._on and self._silent != id_:         # the page comes again when we have spoken
            self._silent = id_
            self.speak(self._texts()["say"]["off"].format(channel=c.name))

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
        names = self._tv.names(lineup := self._lineup())
        banned = not_shown(self.lang)
        name = self._named(message, [*names, *banned])
        if name in banned:
            self._may_not(banned[name])
        elif self._ready(lineup):
            room = self._place(message.data.get("place"))
            self._ask_player(names[name] if name else self._first(lineup), room)

    def _may_not(self, channel):
        """A channel the law doesn't let us show. What is said also stands on the screen, with the law, and nothing of the channel."""
        if not self._on:
            self._card(channel["title"], channel["say"], channel["law"], channel["link"])
        self.speak(channel["say"])

    def _card(self, heading, *lines):
        self.gui.show_html(page("guide.html", None).replace("<!--HEADING-->", html.escape(heading)).replace(
            "<!--ROWS-->", "<section class=best>" + "".join(f"<p>{html.escape(x)}</p>" for x in lines if x) + "</section>"), override_idle=30)

    def handle_behind(self, message):
        """"Who is behind Al Jazeera?": who owns it and who pays for it, as its provider has looked it up."""
        self._answering(message)
        names = self._tv.names(lineup := self._lineup())
        name = self._named(message, names)
        if not name:
            return
        c = lineup[names[name]]
        told = behind(c, self.lang)
        if not told:
            self._say("behind_unknown", channel=c.name)
            return
        if not self._on:
            self._card(c.name, *re.split(r"(?<=\.) (?=\S+: )", told), c.behind_source)
        self._say("behind", channel=c.name, told=told)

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
        return self._get("country") or self._tv.country(self.lang)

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
        asked = [ROWS, self._listing_country(), self._get("xmltv"), list(dict.fromkeys([*self._wanted(), *self._guided]))]
        file = Path(self.file_system.path) / "listings.json"
        if self._listed is None and file.is_file():
            try:
                self._listed = json.loads(file.read_text(encoding="utf-8"))
            except ValueError:
                pass
        have = self._listed if self._listed and self._listed["asked"] == asked else None
        if have and (not ask or self._now() - have["made"] < STALE):
            return have["programmes"]
        lent = None if asked[2] else self._lent_listing(self._wanted())
        if lent:                                  # the house has it: 20 megabytes need not come here too
            return lent
        if ask and not self._tv.local_only and listings.addresses(asked[1], asked[2], datetime.date.today()):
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
        names = self._tv.names(lineup := self._lineup())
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
        """Every channel, who sends it, and what is on now. This and the next two ovos-media-provider-tv leaves to us."""
        items, now, says = [], self._now(), self._texts()["say"]["on_now"]
        for id_, c in self._lineup().items():
            on = next((p for p in self._programmes(id_, now, now + 1) if p.start <= now), None)
            items.append({"id": id_, "name": c.name, "now": says.format(now=on.title) if on else "", "about": about(c, self.lang)})
        self.bus.emit(message.response({"items": items}))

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
