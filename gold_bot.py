import json
import logging
import re
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("gold_bot")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; IndicativeGoldIndexBot/1.0; +https://example.com/bot-info)",
    "Accept-Language": "ar,en;q=0.9",
}

SOURCES = {
    "goldbullioneg": "https://goldbullioneg.com/%d8%a3%d8%b3%d8%b9%d8%a7%d8%b1-%d8%a7%d9%84%d8%b0%d9%87%d8%a8/",
    "msagold": "https://msagold.com/gold-price-today.html",
    "gold_era": "https://gold-era.eg/gold-price/",
}


@dataclass
class QuoteResult:
    source: str
    url: str
    karat_21: Optional[float]
    ok: bool
    error: Optional[str] = None


def parse_number(text: str) -> Optional[float]:
    """استخراج رقم عشري أو صحيح من نص عربي/إنجليزي (مثل '4,125.50 جنيه')."""
    if not text:
        return None
    # تحويل الأرقام العربية الشرقية إلى إنجليزية
    arabic_digits = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
    cleaned = text.translate(arabic_digits).replace(",", "")
    match = re.search(r"(\d+(?:\.\d+)?)", cleaned)
    if not match:
        return None
    val = float(match.group(1))
    # نطاق منطقي مبدئي لسعر جرام عيار 21 بالجنيه لتفادي أرقام الأونصة أو الأوزان
    if 1000 <= val <= 25000:
        return val
    return None


def fetch_html(url: str, timeout: int = 15) -> str:
    resp = requests.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def check_robots_hint(url: str) -> None:
    """تنبيه إرشادي فقط لفحص وجود Disallow عام في robots.txt."""
    parsed = urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        r = requests.get(robots_url, headers=HEADERS, timeout=8)
        if r.status_code == 200 and "Disallow: /" in r.text:
            logger.warning("robots.txt for %s contains broad Disallow rules; review ToS.", parsed.netloc)
    except Exception:
        pass


def extract_karat_21_from_tables(soup: BeautifulSoup) -> Optional[float]:
    """محوّل عام يبحث في جداول/صفوف الصفحة عن عيار 21 وسعره."""
    for row in soup.find_all(["tr", "div", "li"]):
        row_text = " ".join(row.get_text(" ", strip=True).split())
        if not row_text:
            continue
        if ("21" in row_text or "٢١" in row_text) and ("عيار" in row_text or "21k" in row_text.lower() or "k21" in row_text.lower()):
            # ابحث عن أرقام داخل الخلايا
            cells = row.find_all(["td", "th", "span", "p", "div"])
            candidates = []
            for cell in cells:
                num = parse_number(cell.get_text(" ", strip=True))
                if num is not None:
                    candidates.append(num)
            if candidates:
                # غالباً أول رقم منطقي بعد اسم العيار هو سعر البيع/الشراء
                return candidates[0]
    return None


# --- محولات خاصة بكل موقع (قابل للتخصيص بعد التجربة) ---

def parse_goldbullioneg(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")
    return extract_karat_21_from_tables(soup)


def parse_msagold(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")
    return extract_karat_21_from_tables(soup)


def parse_gold_era(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")
    return extract_karat_21_from_tables(soup)


ADAPTERS: Dict[str, Callable[[str], Optional[float]]] = {
    "goldbullioneg": parse_goldbullioneg,
    "msagold": parse_msagold,
    "gold_era": parse_gold_era,
}


def fetch_global_xau_egp_ounce(api_key: Optional[str] = None) -> Optional[float]:
    """
    مثال لجلب سعر الأونصة XAU/EGP من API رسمي.
    أبقِه None أثناء الاختبار المحلي إذا لم تضبط مفتاحك بعد.
    """
    if not api_key:
        return None
    try:
        r = requests.get(
            "https://www.goldapi.io/api/XAU/EGP",
            headers={"x-access-token": api_key, "Content-Type": "application/json"},
            timeout=12,
        )
        r.raise_for_status()
        data = r.json()
        price = data.get("price")
        return float(price) if price else None
    except Exception as exc:
        logger.warning("Global XAU/EGP fetch failed: %s", exc)
        return None


def calculate_karat_prices(gram_21: float) -> Dict[str, float]:
    gram_24 = gram_21 * (24 / 21)
    return {
        "24": round(gram_24, 1),
        "22": round(gram_24 * (22 / 24), 1),
        "21": round(gram_21, 1),
        "18": round(gram_24 * (18 / 24), 1),
        "14": round(gram_24 * (14 / 24), 1),
        "gold_pound_8g_21": round(gram_21 * 8, 0),
    }


def compute_index(
    results: List[QuoteResult],
    global_ounce_egp: Optional[float] = None,
    previous_json: Optional[Dict] = None,
) -> Dict:
    valid_quotes = [r.karat_21 for r in results if r.ok and r.karat_21 is not None]

    global_gram_21 = None
    if global_ounce_egp and global_ounce_egp > 0:
        global_gram_21 = (global_ounce_egp / 31.1034768) * (21 / 24)
        # فلترة أولية ضد المرجع العالمي (هامش واسع 30% لمراعاة فروق السوق)
        valid_quotes = [
            q for q in valid_quotes
            if abs(q - global_gram_21) / global_gram_21 <= 0.30
        ]

    source_mode = "local_median_index"
    final_21: Optional[float] = None

    if len(valid_quotes) >= 2:
        med = statistics.median(valid_quotes)
        cleaned = [q for q in valid_quotes if abs(q - med) / med <= 0.03]
        final_21 = statistics.mean(cleaned) if len(cleaned) >= 2 else med
        source_mode = "local_trimmed_mean"
    elif len(valid_quotes) == 1:
        final_21 = valid_quotes[0]
        source_mode = "single_source_fallback"
    elif previous_json and "prices" in previous_json and "21" in previous_json["prices"]:
        final_21 = float(previous_json["prices"]["21"])
        source_mode = "cached_fallback"
    elif global_gram_21:
        final_21 = global_gram_21
        source_mode = "global_reference_fallback"
    else:
        raise RuntimeError("No valid gold price obtained from any source or fallback.")

    spread_pct = None
    if global_gram_21:
        spread_pct = round(((final_21 - global_gram_21) / global_gram_21) * 100, 2)

    return {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "currency": "EGP",
        "indicative_only": True,
        "source_mode": source_mode,
        "sources_ok": len(valid_quotes),
        "sources_total": len(results),
        "global_ref_21": round(global_gram_21, 1) if global_gram_21 else None,
        "spread_pct": spread_pct,
        "prices": calculate_karat_prices(final_21),
        "debug_quotes": [
            {"source": r.source, "karat_21": r.karat_21, "ok": r.ok, "error": r.error}
            for r in results
        ],
    }


def run_bot(output_path: str = "prices.json", goldapi_key: Optional[str] = None) -> Dict:
    previous_json = None
    try:
        with open(output_path, "r", encoding="utf-8") as f:
            previous_json = json.load(f)
    except Exception:
        pass

    results: List[QuoteResult] = []
    for name, url in SOURCES.items():
        check_robots_hint(url)
        try:
            html = fetch_html(url)
            price_21 = ADAPTERS[name](html)
            if price_21 is None:
                results.append(QuoteResult(name, url, None, False, "karat_21_not_found_in_html"))
                logger.warning("[%s] Could not parse karat 21 (maybe JS-rendered or layout changed)", name)
            else:
                results.append(QuoteResult(name, url, price_21, True))
                logger.info("[%s] Extracted 21K = %.2f EGP", name, price_21)
        except Exception as exc:
            results.append(QuoteResult(name, url, None, False, str(exc)))
            logger.warning("[%s] Fetch error: %s", name, exc)

    global_ounce = fetch_global_xau_egp_ounce(goldapi_key)
    payload = compute_index(results, global_ounce_egp=global_ounce, previous_json=previous_json)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    logger.info("Saved %s (mode=%s, 21K=%s)", output_path, payload["source_mode"], payload["prices"]["21"])
    return payload


if __name__ == "__main__":
    run_bot(output_path="prices.json", goldapi_key=None)