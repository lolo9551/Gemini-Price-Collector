"""Telegram posts that hold only the last digits of the price: "610/630" is 5,610 / 5,630 for 21K, what the shop pays and what it asks.
The thousands are those that bring the price nearest to a price that is already known (last). The same file is used by both bots.

  Reda Lazurde (t.me/redalazurde)     a public channel, gold and often silver: "610/630 دهب 76/77 فضه سام"
  Amr Al Ghayati (t.me/Amr_ALGhayati) the public group of the owner of MSA Gold ("founder of Amr Alghayati jewelry & M.S.A"). It is only the
                                      BACKUP of MSA Gold, for a run in which msagold.com could not be read: one shop, one price.
A group has no page with its newest posts, but each message has a public page of its own, and their numbers have no gaps. So newest() looks
for the highest number, from a number that is known. Only messages written as the group itself are read, not those of its members.
"""
import html, re
from datetime import datetime, timedelta, timezone

GROUP = "Amr_ALGhayati"
KNOWN = 69676                          # a message of 27 Dec 2026, to start from
OWNER = "عمرو الغياتي"
OLD = timedelta(hours=12)              # an older price is no backup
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


def message(download, number):
    """(time, text) of one message of the group; the text is "" when a member wrote it. None: there is no such message."""
    page = download(f"https://t.me/{GROUP}/{number}?embed=1&mode=tme")
    when = re.search(r'<time[^>]*\bdatetime="([^"]+)"', page)
    if not when:
        if "tgme_widget_message_error" in page:
            return None
        raise ValueError("the message page looks different")
    author = re.search(r'(?s)<div class="[^"]*tgme_widget_message_author[^"]*"[^>]*>(.*?)</div>', page)
    author = clean(author[1]) if author else ""
    text = re.search(r'(?s)<div class="[^"]*js-message_text[^"]*"[^>]*>(.*?)</div>', page)
    own = OWNER in author and not re.search(r"\bin\b", author)
    return datetime.fromisoformat(when[1]).astimezone(timezone.utc), clean(text[1]) if text and own else ""


def newest(download, known=KNOWN):
    """The number of the newest message: bigger and bigger steps, then halves."""
    there = lambda n: any(message(download, i) for i in (n, n + 1))
    step = 8
    while step < 50000 and there(known + step):
        known, step = known + step, step * 2
    end = known + step
    while end - known > 1:
        middle = (known + end) // 2
        known, end = (middle, end) if there(middle) else (known, middle)
    return known + 1 if message(download, known + 1) else known


def group_price(download, last, now, known=KNOWN):
    """({"pay", "get", "at"} or None, the number of the newest message)."""
    top = newest(download, max(known, KNOWN))
    for number in range(top, top - 15, -1):
        found = message(download, number)
        if not found:
            continue
        if now - found[0] > OLD:
            break
        pair = gold(found[1], last)
        if pair:
            return {"pay": float(pair[1]), "get": float(pair[0]) if pair[0] < pair[1] else None, "at": found[0]}, top
    return None, top
