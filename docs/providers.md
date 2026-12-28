# Making a provider

A provider is a Python package with an entry point in `ovos.tv.provider`. Call it `ovos-tv-provider-<name>`, so the
control panel finds its page, if it has one.

```toml
[project.entry-points."ovos.tv.provider"]
village = "ovos_tv_provider_village:VillageProvider"
```

```python
from ovos_skill_tv.provider import STREAM, Channel, Programme, TVProvider


class VillageProvider(TVProvider):
    name = "village"             # the same as the entry point
    title = "Our village"        # shown in the control panel

    def channels(self, lang, country):
        return [Channel(id="square", name="The square", kind=STREAM, says=["the square", "square tv"],
                        url="https://tv.example.org/square.m3u8", site="https://tv.example.org",
                        sender="The village television", why="Our own channel, free for everybody to show")]

    def programmes(self, channel, start, end, lang):
        return [Programme(start=start, end=end, title="The market")]
```

- **`sender` and `why` are required.** A channel without them is left out. Write who sends it, and on what ground it may be
  shown outside the station's own page: a licence, terms that allow it, the station's own offer to embed it.
- **`terms`** on the provider, `{"en-US": "…", "da-DK": "…"}`, when the station keeps its rights, sets conditions, or says nothing
  clear. The provider is then off until the user has read it in the control panel and turned it on. When a station says no, don't make it.
- **Only what the station shows everybody:** no key taken from an app, no way around a login, a country limit or copy protection.
- **`says`** is what one can call the channel, in the language asked for, in small letters. They become sentences like
  "show the square".
- **Times** are seconds since 1970 (UTC). `end` may be `None` when it isn't known.

| `kind` | What it is | Needs |
|---|---|---|
| `FILMS` | films after each other by the clock | `programmes` with `url` (H.264 MP4), `id` and `end`, without holes; leave 10 seconds (`CARD`) for the title card before each |
| `STREAM` | a live stream | `url` to an HLS playlist other pages may read (CORS) |
| `PLAYER` | the station's own player | `url` to the page the station offers for embedding |

No programmes of your own? Give back `[]`, and a channel of the same name in the TV guide lends its. A channel people watch from
other countries can say whose guide it is in: `listing=("FR", "France 24 English")`. That guide is fetched when somebody asks what is
on the channel, at most once a day.

**A logo.** The TV guide has those of ordinary channels, found by the channel's name (or by `listing`). Another channel can give its own:
`logo="https://…/logo.png"`, best one that is seen on a dark ground. Without one its first letter is shown.

**A player with one page for each video,** as PeerTube has: give the channel a `queue`, and they are shown one after the other and round
again. Each is the address and how many seconds it lasts; `{at}` in the address becomes the second to go on from, after somebody
has spoken: `queue=(("https://videos.example.org/embed/abc?start={at}", 634), …)`. `url` is needed too, as for every player. The
television goes by the clock, since it can't see into the player. A queue of one isn't shown again: let its player begin again itself.

`find(words, lang)` gives films by name, so "play …" finds them. Give back only what was really named.
`settings` is a dict that is kept; call `save()` after a change, and `changed()` when there are other channels than before.
The whole contract is in [provider.py](../provider.py).

## In a house

A provider that is turned on in Emkay Home is lent to the house's Emkays: its channels and programmes, not its settings. `terms` should
therefore be true for that too. The panel says it below them. A channel of the kind `player` can't be shown on another screen; if the
source has a stream it allows others to show, use that.
