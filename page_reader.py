"""Reads the 21K price of a shop's page: the row of عيار 21, and only when 24K and 18K fit it.
Copied unchanged from collector.py of gold-test, so that both bots read the same page in the same way."""
import html, json, re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")
LIMITS = {                        # sensible range, distance from the middle, buy-sell gap
    "gold":   {"low": 2000, "high": 30000, "far": 0.015, "gap": 0.03, "digits": 0},
    "silver": {"low": 20,   "high": 1000,  "far": 0.04,  "gap": 0.08, "digits": 2},
}
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.", "٬\u200e\u200f\u202a\u202b\u202c\u2066\u2067\u2068\u2069\u0640")
MONTHS = {m: i for i, names in enumerate([
    "يناير", "فبراير", "مارس", "ابريل", "مايو", "يونيو يونيه", "يوليو يوليه",
    "اغسطس", "سبتمبر", "اكتوبر", "نوفمبر", "ديسمبر"], 1) for m in names.split()}
NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"


def clean(text):
    """Arabic digits to 0-9, one form of alef, single spaces."""
    text = html.unescape(text).translate(DIGITS)
    text = re.sub("[أإآ]", "ا", text)
    return re.sub(r"\s+", " ", text).strip()


def to_text(page):
    page = re.sub(r"(?is)<(script|style|noscript|template)\b.*?</\1>", " ", page)
    page = re.sub(r"(?s)<!--.*?-->", "", page)
    return clean(re.sub(r"<[^>]+>", " ", page))


def number(s):
    return float(s.replace(",", ""))


def in_range(metal, value):
    return LIMITS[metal]["low"] <= value <= LIMITS[metal]["high"]


def page_time(text):
    """The 'last update' time that a price page shows, as UTC."""
    m = re.search(r"اخر تحديث.{0,40}?(\d{1,2}) (\w+),? (20\d\d).{0,12}?(\d{1,2}):(\d\d) ?([صم])", text)
    if not m or m[2] not in MONTHS:
        return None
    hour = int(m[4]) % 12 + (12 if m[6] == "م" else 0)
    local = datetime(int(m[3]), MONTHS[m[2]], int(m[1]), hour, int(m[5]), tzinfo=CAIRO)
    return local.astimezone(timezone.utc)


def after_label(text, label, metal):
    """The prices that follow a label such as 'عيار 21', up to the next label."""
    best = []
    for m in re.finditer(label + r"(?![\d.])", text):
        part = re.split(r"عيار|جنيه ذهب|الجنيه الذهب|اوقية|الاونصة|الاوقية", text[m.end():m.end() + 220])[0]
        found = [number(n) for n in re.findall(NUM, part)]
        found = [n for n in found if in_range(metal, n)][:2]
        if len(found) == 2 and max(found) / min(found) - 1 <= LIMITS[metal]["gap"]:
            return found
        best = best or found[:1]             # one price, or a year beside a price
    return best


def two_sides(prices):
    """The higher price is always what you pay, the lower what you get."""
    if not prices:
        return None
    pay, get = max(prices), min(prices)
    return {"pay": pay, "get": get if get < pay else None}


def agrees(g21, prices, karat):
    """24K and 18K must fit 21K. If they do not, the page was misread."""
    return not prices or abs(max(prices) * 21 / karat / max(g21) - 1) < 0.01


def read_site(text):
    start = text.find("اخر تحديث لاسعار الذهب")     # Masrawy: skip the news above its table
    text = text[max(start, 0):]
    g21 = after_label(text, r"عيار 21", "gold")
    if not g21:
        return {}
    for k in (24, 18):
        if not agrees(g21, after_label(text, r"عيار %d" % k, "gold"), k):
            raise ValueError("the karats do not fit each other")
    return {"gold": two_sides(g21), "at": page_time(text)}


def karats(price, k):
    """Keeps what a page shows for each karat beside its 21K price, for the log of all karats (karats.py): {"24": [pay, get], ...}.
    get is None where only one price is shown. Nothing is calculated."""
    return dict(price, k={str(n): [max(k[n]), min(k[n]) if min(k[n]) < max(k[n]) else None] for n in (24, 21, 18) if k.get(n)})


ENGLISH = {          # how the page writes one karat, its time, and the form of that time
    "gramz":   (r"Local - %dK ({n}) EGP ({n}) EGP", r"Last Update: ?(\w{3} \d{1,2}, 20\d\d, \d{1,2}:\d\d [AP]M)", "%b %d, %Y, %I:%M %p"),
}


def read_english(kind, text):
    row, clock, form = ENGLISH[kind]
    when, k = re.search(clock, text), {}
    for karat in (24, 21, 18):
        m = re.search(row.replace("{n}", NUM).replace("%d", str(karat)), text)
        if m:
            k[karat] = [number(m[1]), number(m[2])]
    if not when or 21 not in k or not all(in_range("gold", x) for x in k[21]):
        return {}
    if max(k[21]) / min(k[21]) - 1 > LIMITS["gold"]["gap"] or not all(agrees(k[21], v, n) for n, v in k.items()):
        raise ValueError("the karats do not fit each other")
    clock = re.sub(r"\b00:(\d\d) ?([AP]M)", r"12:\1 \2", re.sub(r" [^\w\s,:/-] ?", " ", " ".join(when.groups())))   # Dahab Zaman writes 00:01 PM at noon
    at = datetime.strptime(clock, form).replace(tzinfo=CAIRO)
    return {"gold": karats(two_sides(k[21]), k), "at": at.astimezone(timezone.utc)}


def read_kmk(page):
    """KMK Gold: the page's code has each karat with its time, and the table shows the same prices. Both must agree."""
    k, at = {}, None
    for karat, buy, sell, when in re.findall(r'"karat":"(\d\d)K","buyPrice":([\d.]+),"sellPrice":([\d.]+),(?:(?!"karat").){0,300}?"updatedAt":"(20[^"]+)"', page, re.S):
        k[int(karat)] = [float(buy), float(sell)]
        at = when if karat == "21" else at
    if 21 not in k or not all(in_range("gold", x) for x in k[21]):
        return {}
    shown = re.search(rf"21K Gold 21K(?:(?!18K Gold).){{0,60}}?Customer buys ({NUM}) Customer sells ({NUM})", to_text(page))
    if not shown or [number(x) for x in shown.groups()] != k[21]:
        raise ValueError("the table and the page's code do not say the same")
    if max(k[21]) / min(k[21]) - 1 > LIMITS["gold"]["gap"] or not all(agrees(k[21], v, n) for n, v in k.items()):
        raise ValueError("the karats do not fit each other")
    return {"gold": karats(two_sides(k[21]), k), "at": datetime.fromisoformat(at).astimezone(timezone.utc)}


def read_swissgold(page):
    """The 21K coin of 8 g in the page's code, less the "Premium over spot" that the page shows: (45,616 - 416) / 8 = 5,650. What you pay only."""
    for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        item = json.loads(block)
        if not isinstance(item, dict) or item.get("@type") != "Product":
            continue
        offer, weight = item.get("offers") or {}, item.get("weight") or {}
        extra = re.search(rf"Premium over spot ({NUM}) EGP", to_text(page))
        if not extra or not offer.get("price"):
            return {}
        if (item.get("material"), weight.get("value"), weight.get("unitCode"), offer.get("priceCurrency")) != ("Gold 21K", 8, "GRM", "EGP"):
            raise ValueError("this is no longer the 21K coin of 8 g")
        gram = round((float(offer["price"]) - number(extra[1])) / 8, 2)
        return {"gold": karats({"pay": gram, "get": None}, {21: [gram]})} if in_range("gold", gram) else {}
    return {}


def read_souq(page):
    """Souq El Dahb: the prices in the page's code (LAST_PRICES), with the time of the last change. The table that a visitor sees must say the same."""
    found = re.search(r"var LAST_PRICES = (\{.*?\});", page, re.S)
    if not found:
        return {}
    data = json.loads(found[1])
    if (data.get("currency"), data.get("unit")) != ("EGP", "جرام"):
        raise ValueError("the prices are no longer pounds for a gram")
    k = {int(x["karat"]): [round(float(x[side]), 2) for side in ("buy", "sell") if x.get(side)] for x in data["karats"] if x.get("karat") in (24, 21, 18)}
    if not k.get(21) or not all(in_range("gold", x) for x in k[21]):
        return {}
    shown = re.search(rf"عيار 21 ({NUM}) ({NUM})", to_text(page))
    if not shown or sorted(number(x) for x in shown.groups()) != sorted(k[21]):
        raise ValueError("the table and the page's code do not say the same")
    if max(k[21]) / min(k[21]) - 1 > LIMITS["gold"]["gap"] or not all(agrees(k[21], v, n) for n, v in k.items()):
        raise ValueError("the karats do not fit each other")
    return {"gold": karats(two_sides(k[21]), k), "at": datetime.fromisoformat(data["updated_at"]).astimezone(timezone.utc)}


def read_gold(kind, page):
    """{pay, get, k, at} of one of the pages that both bots read. at is None where the page shows no time."""
    text = to_text(page)
    got = read_kmk(page) if kind == "kmk" else read_swissgold(page) if kind == "swissgold" else read_souq(page) if kind == "souq" else read_english(kind, text) if kind in ENGLISH else read_site(text)
    return {**got["gold"], "at": got.get("at")} if got.get("gold") else None
