"""TV listings: what is on ordinary television, on channels one can't watch here too. The programmes come from public
lists on the internet, one for the country, or from an XMLTV file of the user's own. Only the channels the user has
chosen are kept, for some days, on the device. Nothing is sent but the question for the file."""
import datetime
import html
import json
import re

import ovos_broadcast_guide as guide
from ovos_broadcast_guide import key, on_between, search, unpack  # noqa: F401 - the skill asks for them here

from . import highlights

WORLD = "https://cdn.worldwide-tv.dev/epg/{country}/{day}.json"
#: some channels are known for 14 days, and others, as Folketinget, for 7
NORDIC = ("xmltv", "https://smartstream-app.github.io/tv/14.gz", "https://smartstream-app.github.io/tv/7.gz")
#: country -> (kind, address, more addresses). Where no list is known, the user can give one.
SOURCES = {"DK": NORDIC, "NO": NORDIC, "SE": NORDIC}
SOURCES.update({c: ("world", WORLD.replace("{country}", c.lower())) for c in
                ("AR", "AT", "AU", "BE", "BR", "CA", "CH", "CL", "CO", "DE", "EC", "ES", "FR", "IE", "IT", "LU", "MX", "NL",
                 "NZ", "PE", "PL", "PT", "QA", "US", "UY")})
SOURCES["GB"] = ("world", WORLD.replace("{country}", "uk"))
#: whose lists they are, for the page and the README
CREDIT = {"xmltv": "smartstream-app/tv", "world": "worldwide-tv.dev"}
#: the channels most people have, first in the list; what a country starts with
FIRST = {
    "DK": ["DR1", "TV 2 Danmark", "DR2", "DR Ramasjang", "TV3", "Kanal 5", "TV 2 Charlie", "TV 2 News"],
    "NO": ["NRK1", "NRK2", "TV 2 Norge", "TV3 Norge"], "SE": ["SVT1", "SVT2", "TV3 Sverige", "TV4 Sverige"],
    "DE": ["Das Erste", "ZDF", "RTL", "SAT.1", "ProSieben", "VOX", "arte", "KiKA"],
    "NL": ["NPO 1", "NPO 2", "NPO 3", "RTL 4", "SBS6"], "FR": ["TF1", "France 2", "France 3", "M6", "Arte", "France 5"],
    "ES": ["La 1", "La 2", "Antena 3", "Cuatro", "Telecinco", "laSexta"], "IT": ["Rai 1", "Rai 2", "Rai 3", "Canale 5", "Italia 1"],
    "PT": ["RTP1", "RTP2", "SIC", "TVI"], "BR": ["Record", "Band", "TV Cultura"],
    "GB": ["BBC One", "BBC Two", "ITV1", "Channel 4"], "US": ["CBS", "NBC", "PBS"]}
DAYS = 7


def _row(start, end, title, more, categories, about, episode, made, live, premiere, repeat):
    """[start, end, title, episode, kind, star, year]: what is kept of a programme."""
    minutes = (end - start) / 60 if end else 0
    kind = highlights.kind(title, categories, about, minutes, episode)
    year = re.search(r"(?:19|20)\d\d", made) or re.search(r"\b(?:19|20)\d\d\b", about[:80])
    return [start, end, title, more, kind, highlights.star(live, premiere, repeat), year[0] if year and kind == highlights.FILM else ""]


def read_xmltv(blob, wanted=None):
    return guide.read_xmltv(blob, wanted, lambda d: _row(d.start, d.end, d.title, d.subtitle, d.categories, d.about, d.episode,
                                                         d.date, d.live, d.premiere, d.repeat))


def logos(blob, kind):
    """{key of a channel's name: the address of its logo}, as the list has them. In XMLTV the channels come first."""
    if kind == "world":
        return {key(c["name"]): c["logo"] for c in json.loads(unpack(blob))["channels"] if good_logo(c.get("logo"))}
    head, found = bytes(unpack(blob)).partition(b"<programme")[0].decode("utf-8", "replace"), {}
    for channel in re.findall(r"<channel\b.*?</channel>", head, re.S):
        logo = re.search(r"""<icon[^>]*\bsrc=["']([^"']+)""", channel)
        if logo and good_logo(html.unescape(logo[1])):
            for name in re.findall(r"<display-name[^>]*>([^<]+)<", channel):
                found.setdefault(key(html.unescape(name)), html.unescape(logo[1]))
    return found


def good_logo(address):
    return bool(re.match(r"https://[^\s\"'<>]+$", str(address or "")))


def read_world(blob, wanted=None):
    names, found = [], {}
    stamp = lambda t: int(datetime.datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp())  # noqa: E731
    for c in json.loads(unpack(blob))["channels"]:
        names.append(c["name"])
        if wanted and key(c["name"]) in wanted:
            found[c["name"]] = [_row(stamp(p["start"]), stamp(p["stop"]) if p.get("stop") else None, p["title"], p.get("subtitle") or "",
                                     p.get("categories") or [], p.get("desc") or "", bool(p.get("episode") or p.get("episode_ns")),
                                     str(p.get("date") or ""), p.get("live"), p.get("premiere"), p.get("previously_shown"))
                                for p in c["programmes"]]
    return names, found


def addresses(country, own, today, days=DAYS, before=1):
    """[(kind, address)] to read for the coming days."""
    if own:
        return [("xmltv", own)]
    if country not in SOURCES:
        return []
    kind, address, *more = SOURCES[country]
    if "{day}" not in address:
        return [(kind, a) for a in (address, *more)]
    # the day before too: a day is a UTC day, and what is on may have begun before it
    return [(kind, address.replace("{day}", (today + datetime.timedelta(days=d)).isoformat())) for d in range(-before, days)]


def fetch(country, own, wanted, today, get, days=DAYS, before=1):
    """{"names": [...], "programmes": {name: [...]}, "logos": {key of a name: address}}. `get(address)` gives the bytes; a day that isn't there yet is skipped."""
    wanted, names, programmes, pictures, failed = {key(w) for w in wanted}, [], {}, {}, None
    for kind, address in addresses(country, own, today, days, before):
        try:
            blob = get(address)
            more, found = (read_xmltv if kind == "xmltv" else read_world)(blob, wanted)
            if kind == "xmltv" or not pictures:   # each day has the same ones, but not each XMLTV file
                pictures = {**logos(blob, kind), **pictures}
        except Exception as e:  # noqa: BLE001 - one file missing is not all of them
            failed = e
            continue
        names += more
        for name, rows in found.items():
            programmes.setdefault(name, []).extend(rows)
    if not names and failed:
        raise failed
    now = datetime.datetime.combine(today, datetime.time(), datetime.timezone.utc).timestamp()
    for name, rows in programmes.items():
        rows = sorted({(r[0], r[2]): r for r in rows}.values())
        programmes[name] = [r for r in rows if now - 86400 < r[0] < now + (days + 1) * 86400]
    return {"names": list(dict.fromkeys(names)), "programmes": programmes, "logos": pictures}

