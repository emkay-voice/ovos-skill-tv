# <img src='https://raw.githubusercontent.com/emkay-voice/ovos-skill-tv/main/icon.png' card_color='#1565C0' width='50' height='50' style='vertical-align:bottom'/> TV

A television without channels, and a TV guide you can ask. The channels come from *providers* you install, or from
addresses you add yourself. Made for [Emkay](https://emkay.ai), works on any OpenVoiceOS with [a screen that can show it](#the-screen), or with one [in the house](#in-a-house-without-a-screen).

This is an alpha.

## Examples

- "Turn on the TV channels", "next channel", "previous channel"
- "Show UN TV", "switch to the space channel"
- "Play Big Buck Bunny" – one film from the start, when a provider has it
- "Which TV channels are there?"
- "What is on TV?", "what is on TV tonight?", "what is on DR1 tomorrow?"
- "Which films are on TV on Friday?", "is there any sport on TV tonight?"
- "When is Barnaby on TV?", "when is Barnaby on Friday?"
- "Pause", "continue", "stop"
- "Show the space channel in the living room", "play Big Buck Bunny on the TV" – [on another screen](#on-another-screen-in-the-house)
- "Turn on the TV in the living room", "switch the TV to HDMI 1", "open Netflix on the TV"

## Copyright

This skill does not come with any streams. It is the television, not the programmes:

- **A provider** says for each channel who sends it and why it may be shown. A channel that doesn't is left out.
- **What you add yourself** is yours to judge. You need to have the right to watch it that way – the page asks you to say so.
  Not everything with an address is free to use: many lists on the net hold channels that were never meant to be passed
  on. We don't link to such lists.
- **Ordinary television** is in the TV guide. It can only be watched here when there is a provider for it, or on a screen that has it.

## Providers

| | |
|---|---|
| [ovos-tv-provider-archive](https://github.com/emkay-voice/ovos-tv-provider-archive) | old films and cartoons from the Internet Archive, chosen by hand and free to show |
| [ovos-tv-provider-public](https://github.com/emkay-voice/ovos-tv-provider-public) | the United Nations' and the European Union's own television |
| [ovos-tv-provider-dr](https://github.com/emkay-voice/ovos-tv-provider-dr) | DR1, DR2 and DR Ramasjang, live, in Denmark; you turn it on yourself |
| [ovos-tv-provider-dk-regions](https://github.com/emkay-voice/ovos-tv-provider-dk-regions) | TV 2 Fyn, TV2 Bornholm, Kosmopol, tvSyd and TV2 Østjylland, live, in Denmark; you turn it on yourself |
| [ovos-tv-provider-youtube](https://github.com/emkay-voice/ovos-tv-provider-youtube) | YouTube channels you follow, in YouTube's own player |
| [ovos-tv-provider-peertube](https://github.com/emkay-voice/ovos-tv-provider-peertube) | channels and playlists you follow on any PeerTube server, in the server's own player |
| [ovos-tv-provider-twitch](https://github.com/emkay-voice/ovos-tv-provider-twitch) | Twitch channels you follow, live, in Twitch's own player; you turn it on yourself |

Each source has its own terms, and that is why each is a package of its own. One with something to accept is **off until you turn it
on**: the control panel shows its terms first, and you judge yourself whether it is all right for you.

Install one of the others, and its channels are there at once. Turn a provider off again in the control panel. To make one:
[docs/providers.md](https://github.com/emkay-voice/ovos-skill-tv/blob/main/docs/providers.md).

## Your own channels

In the control panel (Television → your own channels): the address of one stream (HLS, `https://….m3u8`) and a name, or
the address of a list (M3U) from your own television provider. A browser can only play a stream whose station allows
other pages to read it; if one stays black, that is mostly why. The addresses stay in the skill's settings on the device.

## The screen

The picture is shown by ovos-media, OpenVoiceOS' media service, with
[ovos-video-plugin-browser](https://github.com/emkay-voice/ovos-video-plugin-browser): the screen in a browser. Emkay has both. On
another OpenVoiceOS you install that plugin and turn it on, as its README says. A device that can't show the picture says so, and plays
nothing.

## On another screen in the house

With [ovos-PHAL-plugin-media-output](https://github.com/emkay-voice/ovos-PHAL-plugin-media-output) on the device, or lent by an Emkay
Home, the picture can go to a screen in a room:

| Screen | Plugin |
|---|---|
| Kodi (LibreELEC, OSMC, CoreELEC, a PC) | [ovos-media-output-plugin-kodi](https://github.com/emkay-voice/ovos-media-output-plugin-kodi) |
| Chromecast, and televisions with one built in | [ovos-media-output-plugin-cast](https://github.com/emkay-voice/ovos-media-output-plugin-cast) |
| what Home Assistant knows (Sony, LG, Samsung, Android TV, Apple TV …) | [ovos-media-output-plugin-ha](https://github.com/emkay-voice/ovos-media-output-plugin-ha) |

The screen fetches the film or the stream itself. "Pause", "next channel" and "stop" then mean what is on over there, and a channel of
films goes on with the next one. Not everything can be sent: a station's own player (UN TV, YouTube) is a web page, and a film we show
without its sound would have it there.

**Channels and films a screen has itself.** A Kodi with a tuner, Tvheadend or IPTV has real television, and maybe your own films.
"Show DR1", "what is on DR1?" and "play Matador" find them, and they are shown on that Kodi – only there. "Show …" knows the
first 25 channels, "play …" all of them.

A television Home Assistant knows can also be turned on and off, and its input or app chosen. Which screens take a picture
depends on their integration; many can only be turned on and off.

## In a house without a screen

[Emkay Home](https://github.com/emkay-voice/emkay-home), or any OpenVoiceOS with no screen of its own, runs the skill too. The
picture then goes to one of the house's screens:

1. in the room you said: "show the space channel in the living room";
2. else where you are, when the house knows which room your device is in and there is a screen;
3. else on the only screen there is;
4. else it asks: "In which room: living room or bedroom?" No answer: it does nothing.

Several people can have something on at once. "Next channel", "pause" and "stop" are about what *you* put on.

A channel that can only be seen in the station's own player can't be shown this way, since that is a web page, and it says so.

**The house lends its channels** to the Emkays that think for themselves, with
[ovos-PHAL-plugin-peers](https://github.com/emkay-voice/ovos-PHAL-plugin-peers): the channels, what is on them and the TV guide, so a phone
doesn't have to fetch it all. The picture still comes straight from the station.

- Only providers that are turned on in the house are lent. Terms you accept in the house cover what the house lends.
- Your own channels are never lent, as an address may hold a password.
- On an Emkay, "The house's channels" can be turned off in the control panel. A provider without terms that is turned off there stays off.

## The TV guide

"When is Barnaby?" could as well be about a birthday, so a question that doesn't say "TV" is answered through OpenVoiceOS' common
query, and only when there is a programme of that name.

What is on ordinary television is read from a public list for your country when you ask, kept on the device for the
channels you have chosen, and read again after 20 hours. Nothing is passed on.

| Where | From |
|---|---|
| Denmark, Norway, Sweden | [smartstream-app/tv](https://github.com/smartstream-app/tv) (XMLTV) |
| most of Western Europe, the Americas, Australia, New Zealand … | [worldwide-tv-logos/epg](https://github.com/worldwide-tv-logos/epg) |
| anywhere | an XMLTV address of your own, for instance from your television provider |

Neither of the two lists says under which licence it may be used, and both are made by volunteers: they can have
mistakes, or stop. The country is where the device is, or the one you choose in the control panel, where you also
choose the channels. For the start there are some of the country's largest.

A channel from abroad that can be watched here, as France 24 in English, is in its own country's list. Ask "what is on France 24
English?", and today's and tomorrow's are fetched, once a day at most (about 1-3 MB).

**What is worth seeing.** Asked about an evening, it tells up to four things: films, matches, big shows and series before
news, weather and what is on every day (`highlights.py`). It goes by the lists' own categories, by the length and by what is live or
new; where a channel has no categories (DR), by the title and the first words of the description. So it can guess wrong. When
the television is off, the screen shows the same first and then everything else, channel by channel.

## Without the control panel

The settings are in `~/.config/mycroft/skills/ovos-skill-tv.emkay-voice/settings.json`:

| Setting | Default | What it does |
|---|---|---|
| `country` | `""` | Whose TV guide, as `"DK"`. Empty: where the device is |
| `listed` | `[]` | The channels to know the programmes of, by their names in the guide. Empty: some of the country's largest |
| `xmltv` | `""` | The address of your own TV guide (XMLTV), starting with `https://`. It is then used instead |
| `announcer` | `true` | Say what a film is when it starts |
| `subtitles` | `true` | Show subtitles when a film has them |
| `own` | `[]` | Your own channels: `{"id": …, "name": …, "url": …}`. `id` is a short name of your own, different for each, `name` is what you say, and `url` starts with `https://` and is a stream (`.m3u8`) |
| `off` | `[]` | Providers that are turned off, by name |
| `accepted` | `[]` | Providers with terms that you have read and accept, by name. They are off until they stand here |
| `providers` | `{}` | Each provider's own settings, by its name |

For example, the Swedish TV guide, and no words before a film:

```json
{
  "country": "SE",
  "announcer": false
}
```

OpenVoiceOS makes the file the first time the skill runs: add your lines inside its `{ }` and keep the rest. Restart OpenVoiceOS afterwards.

**Providers.** Their names are `archive`, `public`, `youtube`, `peertube`, `twitch`, `dr` and `dk-regions`. Those without terms
are on when they are installed: write the name in `off` to turn one off. The others have something to accept first, so how to
turn them on stands in their own READMEs, next to the terms:
[dr](https://github.com/emkay-voice/ovos-tv-provider-dr#without-the-control-panel),
[dk-regions](https://github.com/emkay-voice/ovos-tv-provider-dk-regions#without-the-control-panel) and
[twitch](https://github.com/emkay-voice/ovos-tv-provider-twitch#without-the-control-panel). The settings that go in `providers`
are in [archive](https://github.com/emkay-voice/ovos-tv-provider-archive#without-the-control-panel),
[youtube](https://github.com/emkay-voice/ovos-tv-provider-youtube#without-the-control-panel),
[peertube](https://github.com/emkay-voice/ovos-tv-provider-peertube#without-the-control-panel) and
[twitch](https://github.com/emkay-voice/ovos-tv-provider-twitch#without-the-control-panel).

Your own channels are yours to judge: see [Copyright](#copyright).

## How it works

**Through the media player.** Everything plays through OVOS' own media player (OCP), so "pause", "next" and "stop" work as
they do for music, and only one thing plays at a time. "Play …" is found by a small media provider in this package (`media.py`). OCP
gets a video at an address of ours, such as `webplayer//tv/archive/space`, and the screen asks this skill what to show there. "Next" is
the next channel.

**It steps aside when you talk.** The picture leaves the screen and goes quiet, so you can hear and be heard, and comes back
afterwards – after another skill's page too, when that has been there its time. A channel has gone on meanwhile; a film you asked for
has waited.

**Three kinds of channel**: *films* that follow each other by the clock, a *stream*, and a station's *own player*, which is shown
exactly as the station made it, with nothing on top. On that one, change channel by voice. A player that has one page for
each video gets them one after the other, and goes on where it was when you have spoken.

**The announcer** says what a film is when it starts. Turn it off in the control panel.

## Privacy

The picture comes straight from the station to the screen, so the station sees the device's internet address. The TV
guide's list is fetched from its own site, which sees that a device in your country asks, but not for which channels. When you ask about a channel from abroad, it sees
which country's list is fetched. The channels' logos are fetched from where the list says they are, when they are shown. Nothing is fetched until you ask. When Emkay keeps to the device ("local only"), the television stays off.

## Languages

Catalan, Danish, Dutch, English, French, Galician, German, Italian, Norwegian (bokmål), Portuguese (Brazil and Portugal),
Spanish, Swedish and Basque. Everything except English and Danish is machine translated and not checked by native
speakers – corrections are very welcome.

## Category

**Entertainment**

## Tags

#television #tvguide #epg #xmltv #video #emkay

## Questions and ideas

Ask, share an idea or show what you made in [Store & Skills](https://github.com/orgs/emkay-voice/discussions/categories/store-skills) in Emkay's discussions – reading needs no account. Something that doesn't work goes in this repo's [issues](https://github.com/emkay-voice/ovos-skill-tv/issues).

## License

Apache-2.0. Made by [emkay-voice](https://github.com/emkay-voice), maintained by Andreas Lorensen. That is the skill; the
programmes belong to those who made them.
