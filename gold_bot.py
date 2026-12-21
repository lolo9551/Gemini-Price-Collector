import asyncio
import json
import import asyncio
import json
import logging
import os
import re
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

import requests
from bs4 import BeautifulSoup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("gold_bot")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
}

SOURCES: Dict[str, str] = {
    "goldbullioneg": "https://goldbullioneg.com/",
    "msagold": "https://msagold.com/",
    "gold_era": "https://gold-era.eg/",
}

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
GRAMS_PER_TROY_OZ = 31.1034768
DEFAULT_OUTPUT_PATH = Path("prices.json")
MAX_PAIR_DIFF_RATIO = 0.05  # 5% max allowed gap when only 2 sources succeed
OUTLIER_BAND_RATIO = 0.04   # 4% band around median for 3+ sources


@dataclass
class QuoteResult:
    source: str
    url: str
    karat_21: Optional[float]
    ok: bool
    error: Optional[str] = None


def normalize_text(raw: str) -> str:
    cleaned = raw.translate(ARABIC_DIGITS).replace(",", " ")
    return " ".join(cleaned.split())


def debug_snippets(html: str, name: str) -> None:
    soup = BeautifulSoup(html, "html.parser")
    text = normalize_text(soup.get_text(" ", strip=True))
    idx = text.find("21")
    if idx == -1:
        logger.info("[%s] snippet around 21: NO_21 (len=%d)", name, len(text))
        return
    start = max(0, idx - 90)
    end = min(len(text), idx + 140)
    logger.info("[%s] snippet around 21: %s", name, text[start:end])


def extract_price_in_range(text: str, low: float = 2000.0, high: float = 15000.0) -> Optional[float]:
    for match in re.finditer(r"\d{4,5}(?:\.\d+)?", text):
        val = float(match.group(0))
        if low <= val <= high:
            return val
    return None


def parse_msagold(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")
    for row in soup.select("table tr"):
        cells = [normalize_text(c.get_text(" ", strip=True)) for c in row.select("th, td")]
        if not cells:
            continue
        joined = " ".join(cells)
        if "21" in joined and "جنيه" not in joined:
            # Columns: Type | Sell Price | Buy Price
            for cell in cells[1:]:
                val = extract_price_in_range(cell)
                if val is not None:
                    return val
    return None


def parse_table_or_text_21k(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")

    for row in soup.select("table tr"):
        cells = [normalize_text(c.get_text(" ", strip=True)) for c in row.select("th, td")]
        if not cells:
            continue
        joined = " ".join(cells)
        if re.search(r"\b21\b", joined) and "جنيه" not in joined:
            for cell in cells[1:]:
                val = extract_price_in_range(cell)
                if val is not None:
                    return val

    text = normalize_text(soup.get_text(" ", strip=True))
    patterns = [
        r"(?:البيع|بيع)[^\d]{0,25}(?:عيار\s*)?21[^\d]{0,25}(\d{4,5}(?:\.\d+)?)",
        r"(?:عيار\s*)?21(?:\s*\(?\s*جرام\s*\)?)?[^\d]{0,25}(\d{4,5}(?:\.\d+)?)",
        r"21\s*k[^\d]{0,25}(\d{4,5}(?:\.\d+)?)",
    ]
    for pat in patterns:
        for match in re.finditer(pat, text, flags=re.IGNORECASE):
            val = float(match.group(1))
            if 2000.0 <= val <= 15000.0:
                return val
    return None


ADAPTERS: Dict[str, Callable[[str], Optional[float]]] = {
    "goldbullioneg": parse_table_or_text_21k,
    "msagold": parse_msagold,
    "gold_era": parse_table_or_text_21k,
}


def fetch_source(name: str, url: str) -> QuoteResult:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        debug_snippets(resp.text, name)
        parser = ADAPTERS[name]
        price = parser(resp.text)
        if price is None:
            return QuoteResult(name, url, None, False, "karat_21_not_found_in_html")
        logger.info("[%s] extracted 21K = %.2f", name, price)
        return QuoteResult(name, url, price, True, None)
    except Exception as exc:
        logger.warning("[%s] fetch error: %s", name, exc)
        return QuoteResult(name, url, None, False, str(exc)[:140])


async def _fetch_elamana_async() -> Optional[float]:
    api_id = os.getenv("TG_API_ID")
    api_hash = os.getenv("TG_API_HASH")
    session_str = os.getenv("TG_SESSION")
    if not (api_id and api_hash and session_str):
        return None

    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        logger.warning("[elamana_telegram] telethon not installed")
        return None

    async with TelegramClient(StringSession(session_str), int(api_id), api_hash) as client:
        async for msg in client.iter_messages("elamanaAm", limit=15):
            if not msg.text:
                continue
            text = normalize_text(msg.text)
            match = re.search(r"البيع\s*:?\s*عيار\s*21[^\d]*(\d{4,5}(?:\.\d+)?)", text)
            if match:
                val = float(match.group(1))
                if 2000.0 <= val <= 15000.0:
                    return val
            fallback = re.search(r"عيار\s*21[^\d]*(\d{4,5}(?:\.\d+)?)", text)
            if fallback:
                val = float(fallback.group(1))
                if 2000.0 <= val <= 15000.0:
                    return val
    return None


def fetch_elamana_telegram() -> QuoteResult:
    url = "https://t.me/elamanaAm"
    if not (os.getenv("TG_API_ID") and os.getenv("TG_API_HASH") and os.getenv("TG_SESSION")):
        return QuoteResult("elamana_telegram", url, None, False, "secrets_not_configured")
    try:
        price = asyncio.run(_fetch_elamana_async())
        if price is None:
            return QuoteResult("elamana_telegram", url, None, False, "karat_21_not_found_in_tg")
        logger.info("[elamana_telegram] extracted 21K = %.2f", price)
        return QuoteResult("elamana_telegram", url, price, True, None)
    except Exception as exc:
        return QuoteResult("elamana_telegram", url, None, False, str(exc)[:140])


def fetch_global_ref_21() -> Optional[float]:
    api_key = os.getenv("GOLDAPI_KEY")
    if not api_key:
        return None
    try:
        resp = requests.get(
            "https://www.goldapi.io/api/XAU/EGP",
            headers={"x-access-token": api_key, "Content-Type": "application/json"},
            timeout=15,
        )
        resp.raise_for_status()
        payload = resp.json()
        price_24 = float(payload["price_gram_24k"])
        return round(price_24 * (21.0 / 24.0), 2)
    except Exception as exc:
        logger.warning("[global_ref] fetch failed: %s", exc)
        return None


def load_previous_prices(output_path: Path = DEFAULT_OUTPUT_PATH) -> Optional[Dict[str, float]]:
    if not output_path.exists():
        return None
    try:
        data = json.loads(output_path.read_text(encoding="utf-8"))
        prices = data.get("prices")
        if isinstance(prices, dict) and "21" in prices:
            return prices
    except Exception:
        return None
    return None


def build_karat_prices(k21: float) -> Dict[str, float]:
    k24 = k21 * (24.0 / 21.0)
    return {
        "24": round(k24, 2),
        "22": round(k24 * (22.0 / 24.0), 2),
        "21": round(k21, 2),
        "18": round(k24 * (18.0 / 24.0), 2),
        "14": round(k24 * (14.0 / 24.0), 2),
        "gold_pound_8g_21": round(k21 * 8.0, 2),
        "ounce_24_gram_equiv": round(k24 * GRAMS_PER_TROY_OZ, 2),
    }


def compute_index(results: List[QuoteResult], output_path: Path = DEFAULT_OUTPUT_PATH) -> dict:
    valid = [r for r in results if r.ok and r.karat_21 is not None]
    sources_ok = len(valid)
    sources_total = len(results)
    global_ref_21 = fetch_global_ref_21()

    debug_quotes = [
        {
            "source": r.source,
            "url": r.url,
            "karat_21": r.karat_21,
            "ok": r.ok,
            "error": r.error,
        }
        for r in results
    ]

    values = [r.karat_21 for r in valid if r.karat_21 is not None]
    final_21: Optional[float] = None
    mode = "local_trimmed_mean"

    if len(values) >= 3:
        med = statistics.median(values)
        inliers = [v for v in values if abs(v - med) / med <= OUTLIER_BAND_RATIO]
        chosen = inliers if inliers else [med]
        final_21 = round(statistics.mean(chosen), 2)
    elif len(values) == 2:
        a, b = values[0], values[1]
        mid = (a + b) / 2.0
        if abs(a - b) / mid <= MAX_PAIR_DIFF_RATIO:
            final_21 = round(mid, 2)
            mode = "local_pair_mean"
        else:
            logger.warning("Pair spread too wide: %.2f vs %.2f", a, b)

    if final_21 is None:
        prev = load_previous_prices(output_path)
        if prev is not None:
            prices = prev
            final_21 = float(prev["21"])
            mode = "cached_fallback"
        elif global_ref_21 is not None:
            prices = build_karat_prices(global_ref_21)
            final_21 = global_ref_21
            mode = "global_ref_fallback"
        else:
            raise RuntimeError("No reliable gold price obtained from sources or cache")
    else:
        prices = build_karat_prices(final_21)

    spread_pct = None
    if global_ref_21 and global_ref_21 > 0:
        spread_pct = round(((final_21 - global_ref_21) / global_ref_21) * 100.0, 2)

    return {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "indicative_only": True,
        "source_mode": mode,
        "sources_ok": sources_ok,
        "sources_total": sources_total,
        "global_ref_21": global_ref_21,
        "spread_pct": spread_pct,
        "prices": prices,
        "debug_quotes": debug_quotes,
    }


def run_bot(output_path: str = "prices.json", **kwargs) -> None:
    target = Path(output_path)
    results = [fetch_source(name, url) for name, url in SOURCES.items()]
    results.append(fetch_elamana_telegram())
    payload = compute_index(results, output_path=target)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    logger.info(
        "Wrote %s | mode=%s | ok=%d/%d | 21K=%.2f",
        target,
        payload["source_mode"],
        payload["sources_ok"],
        payload["sources_total"],
        payload["prices"]["21"],
    )


if __name__ == "__main__":
    run_bot()ogging
import os
import re
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

import requests
from bs4 import BeautifulSoup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("gold_bot")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
}

SOURCES: Dict[str, str] = {
    "goldbullioneg": "https://goldbullioneg.com/",
    "msagold": "https://msagold.com/",
    "gold_era": "https://gold-era.eg/",
}

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
GRAMS_PER_TROY_OZ = 31.1034768
OUTPUT_PATH = Path("prices.json")
MAX_PAIR_DIFF_RATIO = 0.05  # 5% max allowed gap when only 2 sources succeed
OUTLIER_BAND_RATIO = 0.04   # 4% band around median for 3+ sources


@dataclass
class QuoteResult:
    source: str
    url: str
    karat_21: Optional[float]
    ok: bool
    error: Optional[str] = None


def normalize_text(raw: str) -> str:
    cleaned = raw.translate(ARABIC_DIGITS).replace(",", " ")
    return " ".join(cleaned.split())


def debug_snippets(html: str, name: str) -> None:
    soup = BeautifulSoup(html, "html.parser")
    text = normalize_text(soup.get_text(" ", strip=True))
    idx = text.find("21")
    if idx == -1:
        logger.info("[%s] snippet around 21: NO_21 (len=%d)", name, len(text))
        return
    start = max(0, idx - 90)
    end = min(len(text), idx + 140)
    logger.info("[%s] snippet around 21: %s", name, text[start:end])


def extract_price_in_range(text: str, low: float = 2000.0, high: float = 15000.0) -> Optional[float]:
    for match in re.finditer(r"\d{4,5}(?:\.\d+)?", text):
        val = float(match.group(0))
        if low <= val <= high:
            return val
    return None


def parse_msagold(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")
    for row in soup.select("table tr"):
        cells = [normalize_text(c.get_text(" ", strip=True)) for c in row.select("th, td")]
        if not cells:
            continue
        joined = " ".join(cells)
        if "21" in joined and "جنيه" not in joined:
            # Columns: Type | Sell Price | Buy Price
            for cell in cells[1:]:
                val = extract_price_in_range(cell)
                if val is not None:
                    return val
    return None


def parse_table_or_text_21k(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")

    for row in soup.select("table tr"):
        cells = [normalize_text(c.get_text(" ", strip=True)) for c in row.select("th, td")]
        if not cells:
            continue
        joined = " ".join(cells)
        if re.search(r"\b21\b", joined) and "جنيه" not in joined:
            for cell in cells[1:]:
                val = extract_price_in_range(cell)
                if val is not None:
                    return val

    text = normalize_text(soup.get_text(" ", strip=True))
    patterns = [
        r"(?:البيع|بيع)[^\d]{0,25}(?:عيار\s*)?21[^\d]{0,25}(\d{4,5}(?:\.\d+)?)",
        r"(?:عيار\s*)?21(?:\s*\(?\s*جرام\s*\)?)?[^\d]{0,25}(\d{4,5}(?:\.\d+)?)",
        r"21\s*k[^\d]{0,25}(\d{4,5}(?:\.\d+)?)",
    ]
    for pat in patterns:
        for match in re.finditer(pat, text, flags=re.IGNORECASE):
            val = float(match.group(1))
            if 2000.0 <= val <= 15000.0:
                return val
    return None


ADAPTERS: Dict[str, Callable[[str], Optional[float]]] = {
    "goldbullioneg": parse_table_or_text_21k,
    "msagold": parse_msagold,
    "gold_era": parse_table_or_text_21k,
}


def fetch_source(name: str, url: str) -> QuoteResult:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        debug_snippets(resp.text, name)
        parser = ADAPTERS[name]
        price = parser(resp.text)
        if price is None:
            return QuoteResult(name, url, None, False, "karat_21_not_found_in_html")
        logger.info("[%s] extracted 21K = %.2f", name, price)
        return QuoteResult(name, url, price, True, None)
    except Exception as exc:
        logger.warning("[%s] fetch error: %s", name, exc)
        return QuoteResult(name, url, None, False, str(exc)[:140])


async def _fetch_elamana_async() -> Optional[float]:
    api_id = os.getenv("TG_API_ID")
    api_hash = os.getenv("TG_API_HASH")
    session_str = os.getenv("TG_SESSION")
    if not (api_id and api_hash and session_str):
        return None

    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        logger.warning("[elamana_telegram] telethon not installed")
        return None

    async with TelegramClient(StringSession(session_str), int(api_id), api_hash) as client:
        async for msg in client.iter_messages("elamanaAm", limit=15):
            if not msg.text:
                continue
            text = normalize_text(msg.text)
            match = re.search(r"البيع\s*:?\s*عيار\s*21[^\d]*(\d{4,5}(?:\.\d+)?)", text)
            if match:
                val = float(match.group(1))
                if 2000.0 <= val <= 15000.0:
                    return val
            fallback = re.search(r"عيار\s*21[^\d]*(\d{4,5}(?:\.\d+)?)", text)
            if fallback:
                val = float(fallback.group(1))
                if 2000.0 <= val <= 15000.0:
                    return val
    return None


def fetch_elamana_telegram() -> QuoteResult:
    url = "https://t.me/elamanaAm"
    if not (os.getenv("TG_API_ID") and os.getenv("TG_API_HASH") and os.getenv("TG_SESSION")):
        return QuoteResult("elamana_telegram", url, None, False, "secrets_not_configured")
    try:
        price = asyncio.run(_fetch_elamana_async())
        if price is None:
            return QuoteResult("elamana_telegram", url, None, False, "karat_21_not_found_in_tg")
        logger.info("[elamana_telegram] extracted 21K = %.2f", price)
        return QuoteResult("elamana_telegram", url, price, True, None)
    except Exception as exc:
        return QuoteResult("elamana_telegram", url, None, False, str(exc)[:140])


def fetch_global_ref_21() -> Optional[float]:
    api_key = os.getenv("GOLDAPI_KEY")
    if not api_key:
        return None
    try:
        resp = requests.get(
            "https://www.goldapi.io/api/XAU/EGP",
            headers={"x-access-token": api_key, "Content-Type": "application/json"},
            timeout=15,
        )
        resp.raise_for_status()
        payload = resp.json()
        price_24 = float(payload["price_gram_24k"])
        return round(price_24 * (21.0 / 24.0), 2)
    except Exception as exc:
        logger.warning("[global_ref] fetch failed: %s", exc)
        return None


def load_previous_prices() -> Optional[Dict[str, float]]:
    if not OUTPUT_PATH.exists():
        return None
    try:
        data = json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
        prices = data.get("prices")
        if isinstance(prices, dict) and "21" in prices:
            return prices
    except Exception:
        return None
    return None


def build_karat_prices(k21: float) -> Dict[str, float]:
    k24 = k21 * (24.0 / 21.0)
    return {
        "24": round(k24, 2),
        "22": round(k24 * (22.0 / 24.0), 2),
        "21": round(k21, 2),
        "18": round(k24 * (18.0 / 24.0), 2),
        "14": round(k24 * (14.0 / 24.0), 2),
        "gold_pound_8g_21": round(k21 * 8.0, 2),
        "ounce_24_gram_equiv": round(k24 * GRAMS_PER_TROY_OZ, 2),
    }


def compute_index(results: List[QuoteResult]) -> dict:
    valid = [r for r in results if r.ok and r.karat_21 is not None]
    sources_ok = len(valid)
    sources_total = len(results)
    global_ref_21 = fetch_global_ref_21()

    debug_quotes = [
        {
            "source": r.source,
            "url": r.url,
            "karat_21": r.karat_21,
            "ok": r.ok,
            "error": r.error,
        }
        for r in results
    ]

    values = [r.karat_21 for r in valid if r.karat_21 is not None]
    final_21: Optional[float] = None
    mode = "local_trimmed_mean"

    if len(values) >= 3:
        med = statistics.median(values)
        inliers = [v for v in values if abs(v - med) / med <= OUTLIER_BAND_RATIO]
        chosen = inliers if inliers else [med]
        final_21 = round(statistics.mean(chosen), 2)
    elif len(values) == 2:
        a, b = values[0], values[1]
        mid = (a + b) / 2.0
        if abs(a - b) / mid <= MAX_PAIR_DIFF_RATIO:
            final_21 = round(mid, 2)
            mode = "local_pair_mean"
        else:
            logger.warning("Pair spread too wide: %.2f vs %.2f", a, b)

    if final_21 is None:
        prev = load_previous_prices()
        if prev is not None:
            prices = prev
            final_21 = float(prev["21"])
            mode = "cached_fallback"
        elif global_ref_21 is not None:
            prices = build_karat_prices(global_ref_21)
            final_21 = global_ref_21
            mode = "global_ref_fallback"
        else:
            raise RuntimeError("No reliable gold price obtained from sources or cache")
    else:
        prices = build_karat_prices(final_21)

    spread_pct = None
    if global_ref_21 and global_ref_21 > 0:
        spread_pct = round(((final_21 - global_ref_21) / global_ref_21) * 100.0, 2)

    return {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "indicative_only": True,
        "source_mode": mode,
        "sources_ok": sources_ok,
        "sources_total": sources_total,
        "global_ref_21": global_ref_21,
        "spread_pct": spread_pct,
        "prices": prices,
        "debug_quotes": debug_quotes,
    }


def run_bot() -> None:
    results = [fetch_source(name, url) for name, url in SOURCES.items()]
    results.append(fetch_elamana_telegram())
    payload = compute_index(results)
    OUTPUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    logger.info(
        "Wrote %s | mode=%s | ok=%d/%d | 21K=%.2f",
        OUTPUT_PATH,
        payload["source_mode"],
        payload["sources_ok"],
        payload["sources_total"],
        payload["prices"]["21"],
    )


if __name__ == "__main__":
    run_bot()
