"""The user's own channels: the address of one stream, or of a list of them (M3U) from their own television provider.
Whether they may be watched this way is for the user to judge; nothing here knows any address."""
import re

#: at most this many channels from one list
MOST = 300


def good(address):
    """An address a page may play from: https, and HLS by its name."""
    return bool(re.match(r"^https://[^\s\"'<>]+$", address or "")) and ".m3u8" in address.lower()


def is_list(text):
    """A list of channels, not a stream: both are M3U files."""
    return text.lstrip("\ufeff \r\n").startswith("#EXTM3U") and "#EXT-X-" not in text and "#EXTINF" in text


def read_list(text):
    """([{"name", "url"}], how many were left out because a page can't play them)"""
    found, left, name = [], 0, ""
    for line in text.replace("\r", "").split("\n"):
        line = line.strip()
        if line.startswith("#EXTINF"):
            name = line.rsplit(",", 1)[-1].strip()
        elif line and not line.startswith("#"):
            if name and good(line) and len(found) < MOST:
                found.append({"name": name[:80], "url": line})
            else:
                left += 1
            name = ""
    return found, left


def slug(name, taken):
    """An id for a name, not used before."""
    base = re.sub(r"[^\w]+", "-", name.lower()).strip("-") or "channel"
    out, n = base, 2
    while out in taken:
        out, n = f"{base}-{n}", n + 1
    return out
