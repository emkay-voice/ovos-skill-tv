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

"""The skill's channels and films, for OCP: "play UN TV", "play Big Buck Bunny".

OCP loads this MediaProvider (opm.media.provider) and asks it. The skill knows them, so it is asked in turn: directly when it
runs in the same process, else over the bus. This is the only place that speaks mediavocab: a channel is a Work (TV), and its
address a Release that goes on and on (StreamMode.CONTINUOUS); a film is a MOVIE, ON_DEMAND.
"""
import threading
import uuid
import weakref
from typing import ClassVar

from mediavocab import MediaType, Release, StreamMode, Work
from ovos_bus_client.message import Message
from ovos_plugin_manager.templates.media_provider import MediaProvider
from ovos_utils.ocp import MediaType as OCPMediaType

from . import house

NAME = "tv"
FIND = "ovos.tv.find"
#: seconds: for the skill's answer over the bus. A film is looked for on the net
ANSWER = 5

_skill = None                    # the skill in this process, as long as it lives
_bus, _lock = None, threading.Lock()


def running(skill):
    """The skill has started here, or stopped (None)."""
    global _skill
    _skill = weakref.ref(skill) if skill is not None else None


def _client():
    """OCP keeps no bus for its providers."""
    global _bus
    with _lock:
        if _bus is None:
            from ovos_bus_client import MessageBusClient
            bus = MessageBusClient()
            bus.run_in_thread()
            if not bus.connected_event.wait(ANSWER):
                bus.close()
                return None
            _bus = bus
        return _bus


def _ask(question):
    """The skill's answer from another process. Two searches at once have the same reply, so each knows its own."""
    bus = _client()
    if bus is None:
        return []
    question.context["asked"] = mine = uuid.uuid4().hex
    done, got = threading.Event(), []

    def answered(reply):
        if (reply.context or {}).get("asked") == mine:
            got.append(reply)
            done.set()
    bus.on(FIND + ".response", answered)
    try:
        bus.emit(question)
        done.wait(ANSWER)
    finally:
        bus.remove(FIND + ".response", answered)
    return got[0].data.get("found") or [] if got else []


def _find(phrase, lang, session_id):
    question = Message(FIND, {"phrase": phrase, "lang": lang}, {"session": {"session_id": session_id or "default", "lang": lang}})
    skill = _skill() if _skill else None
    return skill.find(question) if skill else [] if house.BROWSER else _ask(question)


def _release(found, kind=None, less=0.0):
    """What the skill found, in mediavocab. `extra`: the name that OCP shows under the title."""
    kind = kind or (MediaType.MOVIE if found["film"] else MediaType.TV)
    work = Work(title=found["name"], media_type=kind, extra={"artist": found["sender"]}, runtime=found["seconds"] or None)
    return Release(work=work, uri=found["uri"], platform=NAME, match_confidence=found["sure"] / 100 - less,
                   stream_mode=StreamMode.ON_DEMAND if found["film"] else StreamMode.CONTINUOUS)


class TVMediaProvider(MediaProvider):
    """A channel or a film by its name. Anything else, "some music", is for others."""
    name: ClassVar[str] = NAME
    #: OCP's own VIDEO has no counterpart in mediavocab, and is taken as it is
    SERVED_MEDIA: ClassVar[set] = {MediaType.TV, MediaType.MOVIE, MediaType.SHORT_FILM, MediaType.EPISODIC_SERIES, OCPMediaType.VIDEO}

    def search(self, signals, lang="en-us", *, supported_playback_types=None, blocked_genres=None, region=None, session_id=None):
        ours = signals.medium in (None, MediaType.GENERIC, *self.SERVED_MEDIA) and signals.title
        out = []
        for found in _find(signals.title, lang, session_id) if ours else []:
            if found["sound"]:                   # see TVSkill._hit: OCP makes a picture of TV and sound of RADIO
                out += [_release(found, MediaType.RADIO), _release(found, less=0.01)]
            elif not supported_playback_types or "video" in supported_playback_types:
                out.append(_release(found))
        return out
