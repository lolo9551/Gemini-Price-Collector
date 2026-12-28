"""Prices from Facebook and from two apps, through a phone. A phone takes pictures of the newest price post of two Facebook pages and of
the price pages of two apps, and puts them in Google Drive; this file reads them there. The bots themselves never open Facebook, because
its robots.txt closes it to robots.

  "Gold page"            the card of gold2today, the same source as Sahm Misr on Telegram
  "Gold page" > "Yousif" the price post of Yousif
  "Gold page" > "Sagha Online" and "Gold page" > "souqeldahb": two pictures a round of each app, "... gold.jpg" and "... silver.jpg"
The phone looks at all of them every 30 minutes from 9 in the morning to 11 at night (Cairo time), and every two hours at night.

The secret GDRIVE_KEY (Settings > Secrets and variables > Actions) holds the whole key file of a Google service account, and the
folder "Gold page" is shared with the e-mail address of that account, as a viewer. Without the secret nothing here runs.
The same file is used by both bots. Each picture is opened only once: "known" remembers what stood in it.
"""
import base64, hashlib, json, os, subprocess, tempfile, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import app_pictures

TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE_URL = "https://www.googleapis.com/drive/v3/files"
FOLDER = "Gold page"
PAGES = {                              # the folder inside it, how many pictures back, when the phone counts as silent, how to read a picture
    "gold2today": (None, 6, timedelta(minutes=90), lambda read, data, taken: read(data, card=True, seen=taken)),
    "yousif": ("Yousif", 12, timedelta(hours=15), lambda read, data, taken: read(data, yousif=True, seen=taken)),
    "sagha gold": ("Sagha Online", 12, timedelta(minutes=90), lambda read, data, taken: app_pictures.prices(data, "sagha", "gold", taken)),
    "sagha silver": ("Sagha Online", 12, timedelta(minutes=90), lambda read, data, taken: app_pictures.prices(data, "sagha", "silver", taken)),
    "souq gold": ("souqeldahb", 12, timedelta(minutes=90), lambda read, data, taken: app_pictures.prices(data, "souq", "gold", taken)),
    "souq silver": ("souqeldahb", 12, timedelta(minutes=90), lambda read, data, taken: app_pictures.prices(data, "souq", "silver", taken)),
}
NIGHT = timedelta(minutes=165)         # the phone is not silent before this, from 11 at night to 10 in the morning
MOST = 5                               # new pictures opened for one page in one run


class Trouble(ValueError):
    """A problem in plain words, without names, numbers or addresses: the log of a public repository is public."""


def ready():
    return bool(os.environ.get("GDRIVE_KEY", "").strip())


def ask(url, data=None, headers=None, most=8_000_000):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers or {}), timeout=15) as reply:
            return reply.read(most)
    except urllib.error.HTTPError as e:
        why = e.read(4000).decode("utf-8", "replace")
        if "accessNotConfigured" in why or "SERVICE_DISABLED" in why:
            raise Trouble("the Google Drive API is not switched on in the Google project") from None
        if "invalid_grant" in why or "invalid_client" in why or e.code == 401:
            raise Trouble("Google does not accept the key in GDRIVE_KEY") from None
        raise Trouble(f"Google Drive refused (error {e.code})") from None
    except OSError:
        raise Trouble("Google Drive did not answer") from None


def token():
    """A pass for one hour, only to look at files. The key never touches the disk: openssl reads it from its input."""
    try:
        key = json.loads(os.environ["GDRIVE_KEY"], strict=False)
        mail, secret = key["client_email"], key["private_key"]
    except (ValueError, KeyError, TypeError):
        raise Trouble("the secret GDRIVE_KEY is not the whole key file") from None
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=")
    now = int(time.time())
    claim = {"iss": mail, "scope": "https://www.googleapis.com/auth/drive.readonly", "aud": "https://oauth2.googleapis.com/token", "iat": now - 30, "exp": now + 3000}
    words = b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + b64(json.dumps(claim).encode())
    with tempfile.NamedTemporaryFile() as f:
        f.write(words)
        f.flush()
        done = subprocess.run(["openssl", "dgst", "-sha256", "-sign", "/dev/stdin", f.name], input=secret.encode(), capture_output=True)
    if done.returncode or not done.stdout:
        raise Trouble("the secret GDRIVE_KEY holds a damaged key")
    form = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": (words + b"." + b64(done.stdout)).decode()})
    return json.loads(ask(TOKEN_URL, form.encode()))["access_token"]


def metal_of(name):
    """An app has a picture for each metal, a Facebook page only gold: "sagha silver" is silver."""
    return "silver" if name.endswith(" silver") else "gold"


def find(pass_, what, count=1, end=""):
    """The newest files that fit: [(when it came, id)]. end: only files whose name ends like this."""
    query = urllib.parse.urlencode({"q": what + " and trashed = false", "orderBy": "createdTime desc", "pageSize": count * 2 if end else count, "fields": "files(id,name,createdTime)",
                                    "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"})
    files = json.loads(ask(f"{DRIVE_URL}?{query}", headers={"Authorization": "Bearer " + pass_}))["files"]
    return [(datetime.fromisoformat(f["createdTime"].replace("Z", "+00:00")), f["id"]) for f in files if f["name"].endswith(end)][:count]


def folder(pass_, name, inside=None):
    found = find(pass_, f"name = '{name}' and mimeType = 'application/vnd.google-apps.folder'" + (f" and '{inside}' in parents" if inside else ""))
    if not found:
        raise Trouble(f"the folder {name} is not shared with the e-mail address in the key")
    return found[0][1]


def moved(row):
    """The souqeldahb app can change a price and leave the time above it as it was (28 Dec 2026: other silver prices under last night's
    time). Then the price counts from the first picture that showed it. row: (when taken, what stood in it), oldest first. "shown" keeps
    the time that the app itself wrote."""
    last = None
    for taken, got in row:
        if not got or not got.get("at"):
            continue
        shown = got.get("shown", got["at"])
        if last and last.get("shown", last["at"]) == shown:
            if (last["pay"], last["get"]) != (got["pay"], got["get"]):
                got.update(at=taken.isoformat(), shown=shown)
            elif "shown" in last:
                got.update(at=last["at"], shown=shown)
        last = got


def page(pass_, where, name, read, known, now):
    """{pay, get, k, at, seen}: the newest price of one page. at: the time on the card, or worked out from the age that Facebook shows
    ("6h"): each picture in a row with this price narrows it down. Where no time can be read, a price counts from the first picture in a
    row that showed it. seen: when the newest readable picture was taken."""
    inside, back, silent, how = PAGES[name]
    if not 10 <= now.astimezone(ZoneInfo("Africa/Cairo")).hour < 23:
        silent = max(silent, NIGHT)
    pictures = find(pass_, f"'{folder(pass_, inside, where) if inside else where}' in parents and mimeType contains 'image/'", back, f" {metal_of(name)}.jpg" if " " in name else "")
    if not pictures:
        raise Trouble("the phone has sent no picture yet")
    if now - pictures[0][0] > silent:
        raise Trouble(f"the phone has sent no new picture for {(now - pictures[0][0]).total_seconds() / 3600:.0f} hours")
    memory, price, opened, posted = known.setdefault(name, {}), None, 0, None
    keys = {file: hashlib.sha256(file.encode()).hexdigest()[:16] for _, file in pictures}
    for taken, file in pictures:
        if keys[file] not in memory or (memory[keys[file]] and not memory[keys[file]].get("at") and "posted" not in memory[keys[file]]):   # or read before ages were
            if opened == MOST:
                break
            opened += 1
            data = ask(f"{DRIVE_URL}/{file}?alt=media&supportsAllDrives=true", headers={"Authorization": "Bearer " + pass_})
            got = dict(how(read, data, taken).get(metal_of(name)) or {})
            if got.get("at"):
                got["at"] = got["at"].isoformat()
            if not got.get("at"):
                got.pop("at", None)
                if got:
                    got.setdefault("posted", None)       # opened once, and no time could be read
            if got.get("posted"):
                got["posted"] = [t.isoformat() for t in got["posted"]]
            memory[keys[file]] = got
        if name.startswith("souq"):
            moved([(t, memory.get(keys[f])) for t, f in reversed(pictures)])
        got = memory[keys[file]]
        if not got:                          # no price table in it, or cut off
            continue
        span = [datetime.fromisoformat(t) for t in got.get("posted") or []]
        if price is None:
            price = {**{k: v for k, v in got.items() if k not in ("posted", "shown")}, "seen": taken, "at": datetime.fromisoformat(got["at"]) if got.get("at") else None}
            if price["at"]:
                break
            first, posted = taken, span
        elif (got["pay"], got["get"]) != (price["pay"], price["get"]):
            break
        elif span and posted and max(span[0], posted[0]) > min(span[1], posted[1]) + timedelta(minutes=2):
            break                            # the same price in an older post
        else:
            first = taken
            posted = [max(span[0], posted[0]), min(span[1], posted[1])] if span and posted else posted or span
    for old in set(memory) - set(keys.values()):
        del memory[old]
    if price is None:
        raise Trouble("no price could be read in the last pictures of the phone")
    if now - price["seen"] > silent:
        raise Trouble("the last pictures of the phone show no whole price table")
    price["at"] = price["at"] or (posted[0] + (posted[1] - posted[0]) / 2 if posted else first)
    return price


def prices(read, known, now=None, only=None):
    """{page: (price or None, the problem in plain words)}. It never stops a bot. only: the pages that this bot needs."""
    now, out, wanted = now or datetime.now(timezone.utc), {}, only or list(PAGES)
    try:
        pass_ = token()
        where = folder(pass_, FOLDER)
    except Exception as e:
        why = str(e) if isinstance(e, Trouble) else f"the phone's pictures could not be read ({type(e).__name__})"
        return {name: (None, why) for name in wanted}
    for name in wanted:
        try:
            out[name] = page(pass_, where, name, read, known, now), ""
        except Exception as e:
            out[name] = None, str(e) if isinstance(e, Trouble) else f"the phone's pictures could not be read ({type(e).__name__})"
    return out
