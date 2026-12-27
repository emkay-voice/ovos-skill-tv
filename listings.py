"""TV listings: what is on ordinary television, on channels one can't watch here too. The programmes come from public
lists on the internet, one for the country, or from an XMLTV file of the user's own. Only the channels the user has
chosen are kept, for some days, on the device. Nothing is sent but the question for the file."""
import datetime
import gzip
import html
import json
import re

from . import highlights

WORLD = "https://cdn.worldwide-tv.dev/epg/{country}/{day}.json"
#: country -> (kind, address). Where no list is known, the user can give one.
SOURCES = {"DK": ("xmltv", "https://smartstream-app.github.io/tv/14.gz"),
           "NO": ("xmltv", "https://smartstream-app.github.io/tv/14.gz"),
           "SE": ("xmltv", "https://smartstream-app.github.io/tv/14.gz")}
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
#: a file of a user's own may be this big, unpacked (bytes)
MOST = 60_000_000


def key(name):
    """"TV 2 Danmark" and "tv2 danmark" are the same."""
    return re.sub(r"[\W_]+", "", (name or "").lower())


def unpack(blob):
    if blob[:2] != b"\x1f\x8b":
        return blob
    import io
    with gzip.GzipFile(fileobj=io.BytesIO(blob)) as f:
        out = f.read(MOST + 1)
    if len(out) > MOST:
        raise ValueError("the file is too big")
    return out


def _seconds(stamp):
    """"20261227193000 +0100" """
    m = re.match(r"(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)?\s*(?:([+-])(\d\d)(\d\d))?", stamp)
    when = datetime.datetime(*[int(x or 0) for x in m.groups()[:6]], tzinfo=datetime.timezone.utc).timestamp()
    if m[7]:
        when -= (1 if m[7] == "+" else -1) * (int(m[8]) * 3600 + int(m[9]) * 60)
    return int(when)


def _text(xml):
    return " ".join(html.unescape(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", xml, flags=re.S)).split())


def _row(start, end, title, more, categories, about, episode, made, live, premiere, repeat):
    """[start, end, title, episode, kind, star, year]: what is kept of a programme."""
    minutes = (end - start) / 60 if end else 0
    kind = highlights.kind(title, categories, about, minutes, episode)
    year = re.search(r"(?:19|20)\d\d", made) or re.search(r"\b(?:19|20)\d\d\b", about[:80])
    return [start, end, title, more, kind, highlights.star(live, premiere, repeat), year[0] if year and kind == highlights.FILM else ""]


def read_xmltv(blob, wanted=None):
    """(names, programmes): every channel's name, and {name: [_row(…)]} of those in `wanted` (as key())."""
    text = unpack(blob).decode("utf-8", "replace")
    ids, names = {}, []
    for m in re.finditer(r"<channel\s[^>]*?id=(\"|')(.*?)\1[^>]*>(.*?)</channel>", text, re.S):
        name = re.search(r"<display-name[^>]*>(.*?)</display-name>", m[3], re.S)
        ids[m[2]] = _text(name[1]) if name else m[2]
        names.append(ids[m[2]])
    keep = {i: n for i, n in ids.items() if wanted and key(n) in wanted}
    found = {}
    for m in re.finditer(r"<programme\s([^>]*)>(.*?)</programme>", text, re.S) if keep else ():
        attributes = dict((a, v) for a, _, v in re.findall(r"(\w+)=(\"|')(.*?)\2", m[1]))
        name = keep.get(attributes.get("channel"))
        title = re.search(r"<title[^>]*>(.*?)</title>", m[2], re.S)
        if name and title and attributes.get("start"):
            part = lambda tag: [_text(x) for x in re.findall(rf"<{tag}[^>]*>(.*?)</{tag}>", m[2], re.S)]  # noqa: E731, B023
            more, about, made = part("sub-title"), part("desc"), part("date")
            found.setdefault(name, []).append(_row(
                _seconds(attributes["start"]), _seconds(attributes["stop"]) if attributes.get("stop") else None, _text(title[1]),
                more[0] if more else "", part("category"), about[0] if about else "", "<episode-num" in m[2], made[0] if made else "",
                "<live" in m[2], "<premiere" in m[2], "<previously-shown" in m[2]))
    return list(dict.fromkeys(names)), found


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


def addresses(country, own, today, days=DAYS):
    """[(kind, address)] to read for the coming days."""
    if own:
        return [("xmltv", own)]
    if country not in SOURCES:
        return []
    kind, address = SOURCES[country]
    if "{day}" not in address:
        return [(kind, address)]
    # the day before too: a day is a UTC day, and what is on may have begun before it
    return [(kind, address.replace("{day}", (today + datetime.timedelta(days=d)).isoformat())) for d in range(-1, days)]


def fetch(country, own, wanted, today, get, days=DAYS):
    """{"names": [...], "programmes": {name: [...]}}. `get(address)` gives the bytes; a day that isn't there yet is skipped."""
    wanted, names, programmes, failed = {key(w) for w in wanted}, [], {}, None
    for kind, address in addresses(country, own, today, days):
        try:
            more, found = (read_xmltv if kind == "xmltv" else read_world)(get(address), wanted)
        except Exception as e:  # noqa: BLE001 - one day missing is not all of them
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
    return {"names": list(dict.fromkeys(names)), "programmes": programmes}


def on_between(rows, start, end):
    """The programmes on from `start` to `end`."""
    out = []
    for i, r in enumerate(rows):
        stop = r[1] or (rows[i + 1][0] if i + 1 < len(rows) else r[0] + 3600)
        if stop > start and r[0] < end:
            out.append(r)
    return out


def search(programmes, words, after):
    """[(row, channel)] whose title has all the words, soonest first; the titles most like the words win."""
    want = re.findall(r"\w+", words.lower())
    hits = []
    for channel, rows in programmes.items():
        for r in rows:
            title = re.findall(r"\w+", r[2].lower())
            if want and (r[1] or r[0] + 3600) > after and all(any(t == w or len(w) > 3 and t.startswith(w) for t in title) for w in want):
                hits.append((len(title) - len(want), r, channel))
    if not hits:
        return []
    exact = min(h[0] for h in hits)
    return sorted(((r, c) for extra, r, c in hits if extra <= max(exact, 2)), key=lambda x: x[0][0])
