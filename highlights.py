"""What is worth saying of an evening's television: films, sport, series and big shows before news, weather and
fill-in. The lists' own categories are used where there are any, in whatever language they come; Danish DR, among
others, has none, and there the title, the length and the first words of the description have to do."""
import re

FILM, SPORT, SERIES, SHOW, DOCUMENTARY, CHILDREN, NEWS, OTHER = \
    "film", "sport", "series", "show", "documentary", "children", "news", ""
#: what can be asked for and told, best first
KINDS = (FILM, SPORT, SHOW, SERIES, DOCUMENTARY)
_WORTH = {FILM: 5, SPORT: 4.5, SHOW: 4, SERIES: 3, DOCUMENTARY: 2.5, OTHER: 1.5, CHILDREN: 0, NEWS: 0}
#: less than this isn't told
ENOUGH = 2


def _any(words):
    return re.compile(r"\b(?:" + words + r")", re.I)


# in this order: the first that fits is the kind
_CATEGORIES = (
    (DOCUMENTARY, _any(r"news & documentary")),
    (NEWS, _any(r"nyhed|nyheter|news\b|nachricht|journal\b|notici|notíci|telegiornale|nieuws|informativ|information\b|météo|meteo|weather|wetter|"
                r"vejr|shopping|consumer|off air|religio|community|public affairs|magazine d.information|teleshop|regionalprogram")),
    (CHILDREN, _any(r"børn|barn|child|kinder|jeunesse|infantil|dessin anim|série d.animation|bambini|ragazzi|kids|zeichentrick")),
    (FILM, _any(r"film\b|films\b|movie|spielfilm|cinéma|cine\b|película|filme\b|speelfilm|spillefilm|téléfilm|long métrage")),
    (SPORT, _any(r"sport|deporte|esport|desporto|football|fußball|fodbold|soccer|tennis|basket|hockey|motorsport")),
    (SERIES, _any(r"seri[ea]|séri|sèrie|sitcom|soap|krimi|crime|drama|drame|policier|telenovela|comedy|comédie|komedie")),
    (SHOW, _any(r"underholdning|entertainment|show|unterhaltung|divertissement|entreten|intratt|amusement|underhåll|quiz|game ?show|jeu\b|"
                r"reality|téléréalité|concurso|variety|musi[ck]|musique|música")),
    (DOCUMENTARY, _any(r"dok|doc|fakta|natur|wissen|histor|geschichte|découverte|kultur|cultur")),
    (NEWS, _any(r"aktualitet|actualit|actua\b|magasin|magazin|talk")))
_NEWS = _any(r"tv ?avisen|tva\b|\d* ?news\b|.*\bnews\b|nyhed|nyheter|tagesschau|tagesthemen|heute\b|journal\b|le 20h|jt\b|tg ?\d|telediario|"
             r"telenot|informativ|jornal|(?:nos )?journaal|rapport$|aktuellt$|dagsrevyen|kveldsnytt|gaur egun|vejret|weather|wetter|météo|meteo|"
             r"el tiempo|sign ?off|teleshop|paid program|infomercial|off air|sendeschluss|regional|sendepause|to be announced|programme? indét")
_SPORT = _any(r"håndbold|handball|fodbold|fotboll|superliga|champions league|premier league|(?:vm|em|wm) i[n]?\b|vinterstudio|skihop|formel 1|la liga")
# "Britisk drama fra 2019.", "Romantic comedy from 1999"
_MADE = re.compile(r"^[^.!?]{0,60}?\b([\w-]+)\s+(?:fra|från|frå|aus|from|uit|de|del|di|von)\s+((?:19|20)\d\d)\b", re.I)
_FICTION = _any(r"\w*(?:film|drama|komedie|comedy|thriller|western|gyser|horror|krimi|action|eventyr|adventure|romance|musical|satire)$")
_FACTS = _any(r"\w*(?:dokumentar\w*|program|documentary|portræt)$")


def kind(title, categories=(), about="", minutes=0, episode=False):
    said = ", ".join(categories or ())
    if _NEWS.match(title or ""):
        return NEWS
    for name, words in _CATEGORIES:
        if said and words.search(said):
            # a long "drama" or "comedy" that is no episode is a film
            return FILM if name == SERIES and minutes >= 80 and not episode and not re.search(r"seri|séri|sèrie", said, re.I) else name
    made = _MADE.match(about or "")
    if made and _FACTS.match(made[1]):
        return DOCUMENTARY
    if made and _FICTION.match(made[1]):
        return FILM if minutes >= 70 and not episode else SERIES
    if _SPORT.search(title or ""):
        return SPORT
    return SERIES if episode and minutes >= 25 else OTHER


def star(live=False, premiere=False, repeat=False):
    return 2 if premiere else 1 if live else -1 if repeat else 0


def often(rows):
    """{title: on how many days} of a channel's week."""
    days = {}
    for r in rows:
        days.setdefault(r[2], set()).add(r[0] // 86400)
    return {title: len(d) for title, d in days.items()}


def worth(row, days=1, place=0):
    """How much a programme is worth telling. `days`: on how many days of the week; `place`: the channel's in the user's order."""
    what, good = row[4], row[5]
    minutes = ((row[1] or row[0] + 1800) - row[0]) / 60
    out = _WORTH.get(what, 1)
    if what == NEWS:                             # a live event once a week is no ordinary news: the King's speech
        out = 3.5 if good >= 1 and days == 1 and not _NEWS.match(row[2]) and minutes >= 10 else 0
        return max(0, out - 0.1 * place)
    if what == SPORT:                            # the match, not the magazine about it
        out += 1 if good >= 1 or minutes >= 90 else -2 if minutes < 45 else 0
    elif good > 0:
        out += 1
    elif good < 0:
        out -= 0.5
    if days >= 4:                                # on every day
        out -= 2
    if minutes < 25:
        out -= 2
    return max(0, out - 0.1 * place)


def best(programmes, channels, start, end, only=None, most=4):
    """[(channel, row)] by the clock: the best that begin from `start` to `end`. `only`: one kind."""
    found = []
    for place, channel in enumerate(channels):
        rows = programmes.get(channel) or []
        days = often(rows)
        for r in rows:
            if start <= r[0] < end and (not only or r[4] == only):
                value = worth(r, days[r[2]], place) - (0.7 if r[0] >= end - 5400 else 0)       # late
                if value >= (0.5 if only else ENOUGH):
                    found.append((value, channel, r))
    out = []
    while found and len(out) < most:             # the best, then the best beside it: not four films, not one channel
        def left(x):
            return x[0] - (0 if only else 0.8 * sum(r[4] == x[2][4] for _, r in out) + sum(c == x[1] for c, _ in out))
        _, channel, row = max(found, key=left)
        out.append((channel, row))
        found = [x for x in found if x[2][2].lower() != row[2].lower()]
    return sorted(out, key=lambda x: x[1][0])
