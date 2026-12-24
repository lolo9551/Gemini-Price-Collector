"""Reads the 21K price of a shop's page: the row of عيار 21, and only when 24K and 18K fit it.
Copied unchanged from collector.py of gold-test, so that both bots read the same page in the same way."""
import html, re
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
