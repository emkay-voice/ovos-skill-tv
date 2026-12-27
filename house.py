"""The television and the house.

- **In the house** (Emkay Home, or any OpenVoiceOS without a screen) there is nothing to show a picture on, so it goes to
  one of the house's screens: in the room that was said, else where the one asking is, else the only one there is, else
  we ask. Several can have something on at once, each the one they asked for.
- **It lends** its channels and what is on them to the Emkays in a browser (ovos-PHAL-plugin-peers), which can't read every
  source themselves. Terms accepted in the house are accepted for what it lends.
"""
import itertools
import json
import sys
import threading
from pathlib import Path

from ovos_broadcast_guide import norm
from ovos_bus_client.message import Message
from ovos_bus_client.session import SessionManager
from ovos_bus_names import add_event_both
from ovos_utils.ocp import MediaEntry, PlaybackType, PlayerState

from . import listings
from .provider import FILMS, PLAYER, Channel, Programme, fits

BROWSER = sys.platform == "emscripten"
#: the house's screens and speakers: ovos-PHAL-plugin-media-output, on the device or lent by the house
SCREENS = "ovos.media.output."
#: which room somebody asking stands in: ovos-PHAL-plugin-home
ROOM = "ovos.home.site.get"
#: what the skill in the house is asked by the one on an Emkay (lent by ovos-PHAL-plugin-peers)
GUIDE = "ovos.tv.guide."
#: sites that say nothing about where somebody is
NOWHERE_SITES = ("", "emkay", "unknown", "default")
#: seconds the house may take to answer; a television can be slow
HOUSE_ANSWERS = 14
#: ... and to say which room somebody is in
ROOM_ANSWERS = 2
#: a sentence has been dealt with; it comes at once (seconds)
HANDLED, HANDLED_WITHIN = "ovos.utterance.handled", 2
#: what goes between two devices must stay small: the programmes of so many channels in one message
PORTION = 4
#: so far ahead the programmes of a lent channel are told: of films, which are many, and of the rest (seconds)
FILMS_AHEAD, REST_AHEAD = 24 * 3600, 7 * 24 * 3600
#: they are asked for again when they are older than this (seconds)
LENT_STALE = 4 * 3600
#: "off" in the settings: this Emkay doesn't show the house's channels
LENT = "@house"
#: the skill's own channels that aren't lent: an address the user added may hold a password, and a screen's own come another way
NOT_LENT = ("own/", "house/")
PRIVATE = "tv_ours"


class HouseMixin:
    """The part of TVSkill that knows of the house."""

    def _begin_house(self):
        self._screenless = False                 # nothing to show a picture on here
        self._at = threading.local()             # who is asking, in this thread: .key and .message
        self._aways = {}                         # what is on other screens: {who asked: {"output", "name", "channel", "until", "timer", …}}
        self._asks = {}                          # questions to the house, still open: {number: (kind, then, timer, who asked)}
        self._numbers = itertools.count(1)
        self._lent = {"made": 0, "channels": [], "programmes": {}, "listed": {}, "names": []}     # what the house told
        self._to_ask = []
        self._lending = threading.Lock()
        self._played = (None, 0)                 # what OCP gave us last, and when: with a player of its own it comes twice
        self._titles = {}                        # what OCP found here lately: {address: title}

    def _listen_to_house(self):
        self.add_event("gui.status.request.response", self.handle_screen_status)
        self.add_event("mycroft.gui.connected", lambda m: setattr(self, "_screenless", False))
        self.add_event(ROOM + ".response", lambda m: self._answered_by_house(ROOM, m))
        for kind in ("get", "play", "state", "stop", "pause", "resume", "power", "source", "channels", "library"):
            self.add_event(SCREENS + kind + ".response", lambda m, k=kind: self._answered_by_house(k, m))
        for kind, handler in (("pause", self.on_pause), ("resume", self.on_resume), ("stop", self._come_home),
                              ("next", lambda: self._zap(1)), ("previous", lambda: self._zap(-1))):
            self.add_event(f"ovos.common_play.{kind}", lambda m, h=handler: self._from_player(m, h))
            # what OCP says to one it knows no player of
            add_event_both(self, f"mycroft.audio.service.{'prev' if kind == 'previous' else kind}", lambda m, h=handler: self._from_player(m, h))
        for kind, handler, told in (("channels", self.handle_lend_channels, self.handle_lent_channels),
                                    ("programmes", self.handle_lend_programmes, self.handle_lent_programmes),
                                    ("listed", self.handle_lend_listed, self.handle_lent_listed)):
            self.add_event(GUIDE + kind, handler)
            self.add_event(GUIDE + kind + ".response", told)
        add_event_both(self, "mycroft.audio.service.play", self.handle_nobody_plays)
        self._ask_screen()
        if BROWSER:
            try:
                self._lent.update(json.loads(self._lent_file().read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
            self.add_event("ovos.peers.changed", lambda m: self._later(1, self._ask_lender))
            self._later(1, self._ask_lender)

    def _end_house(self):
        for timer in [a["timer"] for a in self._aways.values() if a.get("timer")] + [ask[2] for ask in self._asks.values()]:
            timer.cancel()

    # -- is there a screen here? -----------------------------------------------------------------

    def _ask_screen(self):
        """Emkay in a browser is a screen. Elsewhere we ask, each time, for the next: a screen may start after we did."""
        if not BROWSER:
            self.bus.emit(Message("gui.status.request", {}, {"skill_id": self.skill_id}))

    def handle_screen_status(self, message):
        if not BROWSER and "connected" in (message.data or {}):
            self._screenless = message.data["connected"] is False

    # -- who is asking ---------------------------------------------------------------------------

    def _for(self, message):
        """From here on, in this thread, it is about this one. With a screen of our own there is only one."""
        session = (getattr(message, "context", None) or {}).get("session")
        session = session if isinstance(session, dict) else {}
        site = str(session.get("site_id") or "")
        self._at.message = message
        self._at.key = "" if not self._screenless else site if site not in NOWHERE_SITES else str(session.get("session_id") or "")

    def _who(self):
        return getattr(self._at, "key", ""), getattr(self._at, "message", None)

    def _again(self, who, then, *args):
        """Go on with what somebody asked, in another thread. Speaking finds the way back to them by their message, which
        has to be an argument of a function we are in."""
        self._at.key, self._at.message = who
        if who[1] is None:
            return then(*args)
        return self._answer(who[1], then, args)

    @staticmethod
    def _answer(message, then, args):
        return then(*args)

    def _session(self):
        message = self._who()[1]
        session = ((getattr(message, "context", None) or {}).get("session")) if message else None
        return {"session": session} if isinstance(session, dict) else {}

    # -- what is on other screens ----------------------------------------------------------------

    def _whose(self):
        """Theirs; or the only one there is, so "next channel" works from the other end of the room."""
        key = self._who()[0]
        return key if key in self._aways or len(self._aways) != 1 else next(iter(self._aways))

    @property
    def _away(self):
        """What the one asking has on another screen: {"output", "name", "channel", "until", …} or None."""
        return self._aways.get(self._whose())

    @_away.setter
    def _away(self, away):
        if away is None:
            gone = self._aways.pop(self._whose(), None)
            if gone and gone.get("timer"):
                gone["timer"].cancel()
            return
        for key in [k for k, a in self._aways.items() if a["output"] == away["output"]] + [self._who()[0]]:     # one thing on a screen
            old = self._aways.pop(key, None)
            if old and old.get("timer"):
                old["timer"].cancel()
        self._aways[self._who()[0]] = away

    @property
    def _next_there(self):
        """The timer: the film there is over, and the channel goes on with the next."""
        return (self._away or {}).get("timer")

    def _has_there(self, message):
        """The one asking has something on one of the house's screens, themselves: "stop" in another room isn't about it."""
        self._for(message)
        return self._who()[0] in self._aways

    def _from_player(self, message, handler):
        """"Pause" to the media player, for somebody whose picture is on one of the house's screens."""
        if self._screenless and not message.context.get(PRIVATE) and self._has_there(message) and not self._away.get("other"):
            handler()

    def _tell_player(self, state):
        """The house's pipeline hears "pause" and "resume" only while something plays for the one asking."""
        if self._screenless and self._session():
            self.bus.emit(Message("ovos.common_play.status.response", {"player_state": state}, {**self._session(), "skill_id": self.skill_id}))

    def _caught(self, message):
        """In the house OCP finds what to play, and sends it to the Emkay that asked, which can't play a skill's picture. It
        is told to leave it, and the picture goes to one of the house's screens. True when we have no screen here."""
        if not self._screenless:
            return False
        media = message.data.get("media") or {}
        if media.get("skill_id") == self.skill_id:
            self.bus.emit(Message("ovos.common_play.stop", {}, {**message.context, PRIVATE: True}))
            self._played = (media.get("uri"), self._now())
            self._when_handled(message, lambda: self._play_there(message, media))
        elif self._has_there(message):           # "pause" is about what they hear now
            self._away["other"] = True
        return True

    def _found(self, entries):
        """What OCP finds, for one without a screen: it throws away all that a skill plays itself when the one asking has no
        player (the house itself, a voice device of Home Assistant's), so each is there as sound too, a little less sure."""
        for entry in entries:
            yield entry
            if self._screenless:
                if len(self._titles) > 200:
                    self._titles.clear()
                self._titles[entry.uri] = entry.title
                yield MediaEntry(uri=entry.uri, title=entry.title, artist=entry.artist, skill_id=self.skill_id, media_type=entry.media_type,
                                 match_confidence=max(1, entry.match_confidence - 1), playback=PlaybackType.AUDIO, length=entry.length,
                                 skill_icon=entry.skill_icon)

    def handle_nobody_plays(self, message):
        """OCP knows no player where one is talking, and gives the address to the audio service."""
        tracks = (message.data or {}).get("tracks") or (message.data or {}).get("uris") or []
        uri = next(iter([tracks] if isinstance(tracks, str) else tracks), "")
        uri = uri if isinstance(uri, str) else next(iter(uri or []), "")
        if not self._screenless or uri not in self._titles or self._played[0] == uri and self._now() - self._played[1] < 2:
            return                                # not ours, or the same under its other name
        self._played = (uri, self._now())
        self.bus.emit(Message("mycroft.audio.service.stop", {}, {**message.context, PRIVATE: True}))       # if there is one after all
        self._when_handled(message, lambda: self._play_there(message, {"uri": uri, "title": self._titles.get(uri)}))

    def _when_handled(self, message, then):
        """When OCP is done with the sentence. We may have a question, and what the end of a sentence says of the session goes
        for the next one: a question asked before it would be forgotten, and its answer taken for something else."""
        done, session = threading.Event(), (message.context.get("session") or {}).get("session_id")

        def go(m=None):
            if m is not None and ((m.context or {}).get("session") or {}).get("session_id") != session or done.is_set():
                return
            done.set()
            self.bus.remove(HANDLED, go)
            timer.cancel()
            then()
        timer = self._later(HANDLED_WITHIN, go)
        self.bus.on(HANDLED, go)

    def _play_there(self, message, media):
        self._for(message)
        self._play({"uri": media.get("uri") or "", "title": media.get("title") or media.get("track") or ""})

    # -- asking the house ------------------------------------------------------------------------

    def _ask_house(self, kind, data, then=None, wait=HOUSE_ANSWERS, context=None):
        """Ask the house's screens and speakers, or `kind` when it is a whole message type. The answer comes to `then`, None
        if there is none. It isn't waited for: in a browser nothing else would run."""
        number, who = next(self._numbers), self._who()

        def give_up():
            self._asks.pop(number, None)
            if then:
                self._again(who, then, None)
        self._asks[number] = (kind, then, self._later(wait, give_up), who)
        self.bus.emit(Message(kind if "." in kind else SCREENS + kind, data, {**(context or {}), "skill_id": self.skill_id, "tv_ask": number}))

    def _answered_by_house(self, kind, message):
        _, then, timer, who = self._asks.pop((message.context or {}).get("tv_ask"), (None, None, None, None))
        if timer:
            timer.cancel()
        if then:
            self._again(who, then, message.data or {})

    def _my_room(self, then):
        """The room the one asking stands in, or "". The house knows it by their site; an Emkay that borrows the home
        doesn't know its own, and the house fills it in."""
        site = str(((self._session().get("session")) or {}).get("site_id") or "unknown")
        self._ask_house(ROOM, {"site_id": site}, lambda a: then(str((a or {}).get("room") or "")), ROOM_ANSWERS, self._session())

    def _find_screen(self, then, good=lambda o: o.get("video"), among=()):
        """No room was said: `then` gets {"room"} or {"output"}. The only one there is; else where the one asking is; else we
        ask. Speaks itself when there is none. `good`: which screens will do; `among`: only these."""
        def screens(answer):
            found = [o for o in (answer or {}).get("outputs") or [] if good(o) and (not among or o["id"] in among)]
            there, places = [o for o in found if o.get("state") != "unavailable"] or found, {}
            for o in there:
                places.setdefault(norm(o["room"]) if o.get("room") else o["id"], o)
            if not there:
                self._say("no_screens")
            elif len(places) == 1:
                then(self._place_of(there[0]))
            else:
                self._my_room(lambda room: then(self._place_of(places[norm(room)])) if room and norm(room) in places
                              else self._ask_which(list(places.values()), then))
        self._ask_house("get", {}, screens)

    @staticmethod
    def _place_of(output):
        return {"room": output["room"]} if output.get("room") else {"output": output["id"]}

    def _ask_which(self, outputs, then):
        if BROWSER:                              # one thread: what is said has to say it all
            self._say("which")
            return
        texts, names = self._texts(), {(o.get("room") or o.get("name") or o["id"]): o for o in outputs}
        *first, last = names
        listed = f"{', '.join(first)} {texts['say']['or']} {last}"
        message = self._who()[1]
        session = SessionManager.get(message)
        if hasattr(session, "add_converse_handler"):      # it may be OCP that brought us here, and no sentence of ours: then the
            session.add_converse_handler(self.skill_id)   # answer would go elsewhere
            message.context["session"] = session.serialize()
        # the message as an argument: the answer comes from the one we asked. Not waiting for the end of our own words: an
        # Emkay elsewhere may not say when that is, and an answer typed meanwhile counts too
        said = norm(self.get_response(texts["say"]["which_of"].format(list=listed), num_retries=0, message=message, wait=False) or "")
        if not said:
            return
        for name in sorted(names, key=len, reverse=True):
            # "stuen" is the room "Stue": as it begins, with at most four letters more
            if any(w == norm(name) or w.startswith(norm(name)) and len(w) - len(norm(name)) <= 4
                   for w in (" ".join(said.split()[i:]) for i in range(len(said.split())))):
                then(self._place_of(names[name]))
                return
        self._say("no_screen")

    def _ask_television(self, kind, data, then):
        """Power and input. The house picks the television itself, unless there are more and no room was said."""
        def answered(answer):
            if ((answer or {}).get("error") or {}).get("code") == "which":
                self._find_screen(lambda place: self._ask_house(kind, {**data, **place}, then),
                                  lambda o: (o.get("tv") or o.get("video")) and kind in (o.get("can") or []))
            else:
                then(answer)
        self._ask_house(kind, data, answered)

    # -- lending, in the house ---------------------------------------------------------------------

    def _lendable(self, lang):
        return {id_: c for id_, c in self._own_lineup(lang).items() if not id_.startswith(NOT_LENT)}

    def handle_lend_channels(self, message):
        """An Emkay asks which channels there are (or peers, whether anybody answers). In a browser nobody does, so there
        it is the house that is asked. Only what is turned on here: with terms, that is what somebody here has accepted."""
        if BROWSER:
            return
        lang = str((message.data or {}).get("lang") or self.lang)
        self.bus.emit(message.response({"channels": [
            {"id": id_, "name": c.name, "kind": c.kind, "sender": c.sender, "why": c.why, "says": c.says, "url": c.url, "site": c.site,
             "any_language": c.any_language, "queue": [list(q) for q in c.queue]} for id_, c in self._lendable(lang).items()],
            "listed": list(self._wanted()), "names": (self._listed or {}).get("names") or []}))

    def handle_lend_programmes(self, message):
        """... and what a few of them show: {"channel": [[start, end, title]]}, or for films {"films", "plan": [[start, end, film]]}."""
        if BROWSER:
            return
        data = message.data or {}
        lineup, out, now = self._lendable(str(data.get("lang") or self.lang)), {}, self._now()
        with self._lending:                      # several Emkays may ask at once, and the TV guide is fetched only once
            self._listing()
        for id_ in [i for i in data.get("channels") or [] if i in lineup][:PORTION]:
            if lineup[id_].kind == FILMS:
                films, plan = {}, []
                for p in self._programmes(id_, now, now + FILMS_AHEAD):
                    films[p.id] = {k: v for k, v in (("title", p.title), ("url", p.url), ("by", p.by), ("year", p.year), ("about", p.about),
                                                    ("licence", p.licence), ("subtitles", p.subtitles), ("mute", p.mute)) if v}
                    plan.append([p.start, p.end, p.id])
                out[id_] = {"films": films, "plan": plan}
            else:
                out[id_] = [[p.start, p.end, p.title] for p in self._programmes(id_, now, now + REST_AHEAD, ask=True)]
        self.bus.emit(message.response({"programmes": out}))

    def handle_lend_listed(self, message):
        """... and what is on one of the TV guide's channels, which has too much for an Emkay to read itself."""
        if BROWSER:
            return
        name, since = str((message.data or {}).get("name") or ""), self._now() - 3600
        with self._lending:
            programmes = self._listing() or {}
        rows = next((rows for n, rows in programmes.items() if listings.key(n) == listings.key(name)), None)
        self.bus.emit(message.response({"name": name, "rows": rows and [r for r in rows if (r[1] or r[0] + 3600) > since]}))

    # -- borrowing, on an Emkay in a browser -----------------------------------------------------------

    def _lent_file(self):
        return Path(self.file_system.path) / "lent.json"

    def _ask_lender(self):
        if BROWSER and not self._local_only and LENT not in self._get("off"):
            self.bus.emit(Message(GUIDE + "channels", {"lang": self.lang}, {"skill_id": self.skill_id}))

    def handle_lent_channels(self, message):
        """The house's channels: remember them, and ask what is on them, a few at a time."""
        channels = (message.data or {}).get("channels")
        if not BROWSER or channels is None:
            return
        before = [c["id"] for c in self._lent["channels"]]
        ids, listed = [c["id"] for c in channels], message.data.get("listed") or []
        self._lent = {"made": self._now(), "channels": channels, "names": message.data.get("names") or [],
                      "programmes": {i: r for i, r in self._lent["programmes"].items() if i in ids},
                      "listed": {n: r for n, r in self._lent["listed"].items() if n in listed}}
        films = [c["id"] for c in channels if c["kind"] == FILMS]
        rest = [i for i in ids if i not in films]
        wanted = {listings.key(n) for n in self._wanted()}
        self._to_ask = [("programmes", {"channels": [i], "lang": self.lang}) for i in films] \
            + [("programmes", {"channels": rest[i:i + PORTION], "lang": self.lang}) for i in range(0, len(rest), PORTION)] \
            + [("listed", {"name": n}) for n in listed if listings.key(n) in wanted]
        self._ask_more()
        if ids != before:
            self._teach_soon()

    def _ask_more(self):
        if self._to_ask:
            kind, data = self._to_ask.pop(0)
            self.bus.emit(Message(GUIDE + kind, data, {"skill_id": self.skill_id}))
            return
        try:
            self._lent_file().write_text(json.dumps(self._lent, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def handle_lent_programmes(self, message):
        if not BROWSER:
            return
        told = (message.data or {}).get("programmes") or {}      # none, or an error: on with the next
        new = [i for i, rows in told.items() if isinstance(rows, dict) and i not in self._lent["programmes"]]
        self._lent["programmes"].update(told)
        self._ask_more()
        if new:                                  # a channel of films is there once we know its films
            self._teach_soon()

    def handle_lent_listed(self, message):
        if BROWSER:
            if (message.data or {}).get("rows"):
                self._lent["listed"][message.data["name"]] = message.data["rows"]
            self._ask_more()

    def _lent_lineup(self, have):
        """The house's channels that aren't here already, by id or by name. One of films needs its films."""
        if not BROWSER or LENT in self._get("off"):
            return {}
        out, names = {}, {norm(c.name) for c in have.values()}
        for c in self._lent["channels"]:
            if c["id"] in have or norm(c["name"]) in names or c["id"].partition("/")[0] in self._get("off") or c["kind"] == FILMS and not self._has_films(c["id"]):
                continue
            channel = Channel(**{k: v for k, v in c.items() if k in Channel.__dataclass_fields__ and k != "queue"},
                              queue=tuple((a, s) for a, s in c.get("queue") or []))
            channel.id = c["id"].partition("/")[2]
            if not fits(channel):
                out[c["id"]] = channel
        return out

    def _lent_programmes(self, id_, start, end):
        rows = self._lent["programmes"].get(id_) or []
        if isinstance(rows, dict):
            return [Programme(start=s, end=e, id=f, **rows["films"][f]) for s, e, f in rows["plan"] if s < end and e > start]
        return [Programme(s, t, e) for s, e, t in rows if s < end and (e or s + 1) > start]

    def _has_films(self, id_):
        rows = self._lent["programmes"].get(id_)
        return isinstance(rows, dict) and any(end > self._now() for _, end, _ in reversed(rows["plan"]))

    def _lent_films(self, words="", name="", id_=""):
        """[(channel, film)]: the house's films by their name, or the one with this id. Only those found are made."""
        found = {}
        for channel, rows in self._lent["programmes"].items() if BROWSER and LENT not in self._get("off") else []:
            if isinstance(rows, dict) and (not name or channel.startswith(f"{name}/")):
                for film, about in rows["films"].items():
                    if film not in found and (film == id_ or words and words in norm(about["title"])):
                        start, end = next(((s, e) for s, e, f in rows["plan"] if f == film), (0, 0))
                        found[film] = (channel, Programme(start=start, end=end, id=film, **about))
        return sorted(found.values(), key=lambda f: norm(f[1].title) != words)

    def _refresh_lent(self):
        """Nobody waits for it: the next question has it."""
        if BROWSER and self._lent["channels"] and self._now() - self._lent["made"] > LENT_STALE and not self._to_ask:
            self._lent["made"] = self._now()     # and not once more for every question meanwhile
            self._ask_lender()

    def _lent_listing(self, wanted):
        """{channel: rows} of the TV guide, when the house has all of those wanted here."""
        if not BROWSER or LENT in self._get("off") or not self._lent["listed"]:
            return None
        by_key = {listings.key(n): r for n, r in self._lent["listed"].items()}
        return {n: by_key[listings.key(n)] for n in wanted} if all(listings.key(n) in by_key for n in wanted) else None

    # -- what can be shown elsewhere -----------------------------------------------------------------

    def _can_be_seen(self, lineup):
        """Without a screen here: only what another screen can fetch itself."""
        return {i: c for i, c in lineup.items() if c.kind != PLAYER} if self._screenless else lineup
