"""Two kinds of Telegram source. The same file is used by both bots.

Posts that hold only the last digits of the price: "610/630" is 5,610 / 5,630 for 21K, what the shop pays and what it asks. The thousands
are those that bring the price nearest to a price that is already known (last).

  Reda Lazurde (t.me/redalazurde)     a public channel, gold and often silver: "610/630 دهب 76/77 فضه سام"
  Amr Al Ghayati (t.me/Amr_ALGhayati) the public group of the owner of MSA Gold ("founder of Amr Alghayati jewelry & M.S.A"). A source of
                                      its own, left out when it is equal to MSA Gold, and the backup of MSA Gold when msagold.com cannot be read.
Public groups: Amr Al Ghayati, and El Amana (t.me/elamanaAm), which writes a full price list. A group has no page with its newest posts, but
each message has a public page of its own, and their numbers have almost no gaps. So newest() looks for the highest number, from a number that
is known. At Amr Al Ghayati only messages written as the group itself are read; at El Amana only its admins can write.
"""
import html, re
from datetime import datetime, timedelta, timezone

GROUPS = {                             # name in t.me/..., a message of 26 Dec 2026 to start from, who must have written it
    "alghayati": ("Amr_ALGhayati", 69676, "عمرو الغياتي"),
    "elamana": ("elamanaAm", 21996, None),
}
BACKUP = timedelta(hours=12)           # an older price is no backup for MSA Gold
OLD = timedelta(days=3)                # older posts are not read at all
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")
PAIR = re.compile(r"(?<![\d./])(\d{3,4}) ?/ ?(\d{3,4})(?![\d/]|\.\d)")
SILVER = re.compile(r"(?<![\d./])(\d{2,3}(?:\.\d{1,2})?) ?/ ?(\d{2,3}(?:\.\d{1,2})?) ?فض")


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).translate(DIGITS).strip()


def gold(text, last):
    """(get, pay) of 21K, or None. A post with another number of pairs or with a long text is not a price post."""
    pairs = PAIR.findall(text)
    if len(pairs) != 1 or not last or len(text) > 60:
        return None
    near = lambda n, to: int(n) if len(n) == 4 else min((int(n) + 1000 * t for t in range(1, 31)), key=lambda p: abs(p - to))
    pay = near(pairs[0][1], last)
    get, pay = sorted((near(pairs[0][0], pay), pay))
    return (get, pay) if pay / get - 1 <= 0.03 and abs(pay / last - 1) <= 0.08 else None


def silver(text):
    """(get, pay) of silver 999 ("سام"), or None. A slip like "77.77.5" or "77/77.590" is left out."""
    m = SILVER.search(text) if len(text) <= 60 else None
    if not m:
        return None
    get, pay = sorted((float(m[1]), float(m[2])))
    return (get, pay) if pay / get - 1 <= 0.08 else None


def amana(text):
    """{24: [ask, pay], 21: [...], 18: [ask]} of El Amana's price list, or {}. "البيع" is what the shop asks, "الشراء" what it pays."""
    text = clean(text)
    if "محل الامان" not in text:
        return {}
    k = {}
    for karat, value in re.findall(r"(?:البيع|الشراء) ?: ?عيار ?(24|21)\D{0,15}(\d{4,5}(?:\.\d{1,2})?)(?!\d)", text):
        k.setdefault(int(karat), []).append(float(value))
    other = re.search(r"عيار ?18\D{0,15}(\d{4,5}(?:\.\d{1,2})?)(?!\d)", text)
    if other:
        k[18] = [float(other[1])]
    if len(k.get(21, [])) != 2 or max(k[21]) / min(k[21]) - 1 > 0.03:
        return {}
    ask = max(k[21])                   # a slip in another karat (24K at 6,780 for 6,680) leaves out that karat only
    return {n: v for n, v in k.items() if n == 21 or all(0.96 < p * 21 / n / ask < 1.01 for p in v) and abs(max(v) * 21 / n / ask - 1) < 0.01}


def message(download, name, number):
    """(time, text) of one message of a group; the text is "" when a member wrote it. None: there is no such message."""
    group, _, owner = GROUPS[name]
    page = download(f"https://t.me/{group}/{number}?embed=1&mode=tme")
    when = re.search(r'<time[^>]*\bdatetime="([^"]+)"', page)
    if not when:
        if "tgme_widget_message_error" in page:
            return None
        raise ValueError("the message page looks different")
    author = re.search(r'(?s)<div class="[^"]*tgme_widget_message_author[^"]*"[^>]*>(.*?)</div>', page)
    author = clean(author[1]) if author else ""
    text = re.search(r'(?s)<div class="[^"]*js-message_text[^"]*"[^>]*>(.*?)</div>', page)
    own = not owner or owner in author and not re.search(r"\bin\b", author)
    return datetime.fromisoformat(when[1]).astimezone(timezone.utc), clean(text[1]) if text and own else ""


def newest(download, name, known=0):
    """The number of the newest message: bigger and bigger steps, then halves."""
    there = lambda n: any(message(download, name, i) for i in (n, n + 1))
    known = max(known, GROUPS[name][1])
    if not there(known + 1):
        return known
    step = 8
    while step < 50000 and there(known + step):
        known, step = known + step, step * 2
    end = known + step
    while end - known > 1:
        middle = (known + end) // 2
        known, end = (middle, end) if there(middle) else (known, middle)
    return known + 1 if message(download, name, known + 1) else known


def group_price(download, name, last, now, known=0, old=OLD):
    """({"k": {21: [...], ...}, "at"} or None, the number of the newest message)."""
    top = newest(download, name, known)
    for number in range(top, top - 15, -1):
        found = message(download, name, number)
        if not found:
            continue
        if now - found[0] > old:
            break
        k = amana(found[1]) if name == "elamana" else {21: [float(p) for p in reversed(pair)]} if (pair := gold(found[1], last)) else {}
        if k:
            return {"k": k, "at": found[0]}, top
    return None, top
