import asyncio
import json
import logging
import os
import re
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree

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
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
}

SOURCES: Dict[str, str] = {
    "goldbullioneg": "https://goldbullioneg.com/",
    "msagold": "https://msagold.com/",
    "gold_era": "https://gold-era.eg/gold-price/",
}

COMMON_PRICE_PATHS = [
    "/gold-price/",
    "/gold-prices/",
    "/prices/",
    "/gold/",
    "/wp-json/wp/v2/pages",
]

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
GRAMS_PER_TROY_OZ = 31.1034768
DEFAULT_OUTPUT_PATH = Path("prices.json")
MAX_PAIR_DIFF_RATIO = 0.05
OUTLIER_BAND_RATIO = 0.04
DEBUG_SNIPPETS = os.getenv("DEBUG_SNIPPETS", "1").strip().lower() in {"1", "true", "yes"}


@dataclass
class QuoteResult:
    source: str
    url: str
    karat_21: Optional[float]
    ok: bool
    error: Optional[str] = None


def normalize_text(raw: str) -> str:
    cleaned = raw.translate(ARABIC_DIGITS).replace(",", "")
    return " ".join(cleaned.split())


def is_valid_21k(val: float) -> bool:
    return 2000.0 <= val <= 15000.0


def extract_price_in_range(text: str, low: float = 2000.0, high: float = 15000.0) -> Optional[float]:
    for match in re.finditer(r"\d{4,5}(?:\.\d+)?", text):
        val = float(match.group(0))
        if low <= val <= high:
            return val
    return None


def debug_snippets(html: str, name: str) -> None:
    if not DEBUG_SNIPPETS:
        return
    soup = BeautifulSoup(html, "html.parser")
    text = normalize_text(soup.get_text(" ", strip=True))
    idx = text.find("21")
    if idx == -1:
        logger.info("[%s] snippet around 21: NO_21 (len=%d)", name, len(text))
        return
    start = max(0, idx - 90)
    end = min(len(text), idx + 150)
    logger.info("[%s] snippet around 21: %s", name, text[start:end])


def parse_msagold(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")

    for row in soup.select("table tr"):
        cells = [normalize_text(c.get_text(" ", strip=True)) for c in row.select("th, td")]
        if not cells:
            continue
        joined = " ".join(cells)
        if "21" in joined and "جنيه" not in joined and "ديسمبر" not in joined and "2026" not in joined:
            for cell in cells[1:]:
                val = extract_price_in_range(cell)
                if val is not None:
                    return val

    text = normalize_text(soup.get_text(" ", strip=True))
    patterns = [
        r"عيار\s*21\s*\(\s*جرام\s*\)\s*(\d{4,5}(?:\.\d+)?)",
        r"عيار\s*21\s*[^\d]{0,20}(\d{4,5}(?:\.\d+)?)",
    ]
    for pat in patterns:
        for match in re.finditer(pat, text):
            val = float(match.group(1))
            if is_valid_21k(val):
                return val
    return None


def parse_table_or_text_21k(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")

    for row in soup.select("table tr"):
        cells = [normalize_text(c.get_text(" ", strip=True)) for c in row.select("th, td")]
        if not cells:
            continue
        joined = " ".join(cells).lower()
        if (
            ("21" in joined and "pound" not in joined and "جنيه" not in joined and "ounce" not in joined)
            and ("gold" in joined or "عيار" in joined or "21k" in joined or re.search(r"\b21\b", joined))
        ):
            for cell in cells[1:]:
                val = extract_price_in_range(cell)
                if val is not None:
                    return val

    text = normalize_text(soup.get_text(" ", strip=True))
    patterns = [
        r"(?:local\s*gold|عيار)\s*21[^\d]{0,30}(\d{4,5}(?:\.\d+)?)",
        r"(?:البيع|بيع)[^\d]{0,25}(?:عيار\s*)?21[^\d]{0,25}(\d{4,5}(?:\.\d+)?)",
        r"(?:عيار\s*)?21(?:\s*\(?\s*جرام\s*\)?)?[^\d]{0,25}(\d{4,5}(?:\.\d+)?)",
        r"21\s*k[^\d]{0,25}(\d{4,5}(?:\.\d+)?)",
    ]
    for pat in patterns:
        for match in re.finditer(pat, text, flags=re.IGNORECASE):
            val = float(match.group(1))
            if is_valid_21k(val):
                return val
    return None


def _search_json_for_21k(obj: Any, hint: str = "") -> Optional[float]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            k_norm = str(k).lower()
            next_hint = f"{hint}.{k_norm}"
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                if any(tok in next_hint for tok in ("21", "k21", "karat_21", "local_21", "gold21")) and is_valid_21k(float(v)):
                    return float(v)
            if isinstance(v, str):
                v_clean = v.replace(",", "").strip()
                if any(tok in next_hint for tok in ("21", "k21", "karat_21", "local_21", "gold21")):
                    val = extract_price_in_range(v_clean)
                    if val is not None:
                        return val
            found = _search_json_for_21k(v, next_hint)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _search_json_for_21k(item, hint)
            if found is not None:
                return found
    return None


def parse_embedded_json_21k(html: str) -> Optional[float]:
    soup = BeautifulSoup(html, "html.parser")

    # 1) Script tags with JSON payloads (LD+JSON, Next/Nuxt, app state)
    for script in soup.select("script"):
        script_type = (script.get("type") or "").lower()
        script_id = (script.get("id") or "").lower()
        raw = (script.string or script.text or "").strip()
        if not raw:
            continue
        if "json" in script_type or any(tok in script_id for tok in ("next", "nuxt", "state", "data")):
            try:
                parsed = json.loads(raw)
                val = _search_json_for_21k(parsed, script_id or script_type)
                if val is not None:
                    return val
            except Exception:
                pass

        # Regex scan inside inline JS for 21k / local gold 21 objects
        for pat in (
            r'["\']?(?:local_?gold_?21|karat_?21|gold_?21|k21|21k)["\']?\s*[:=]\s*["\']?(\d{4,5}(?:\.\d+)?)',
            r'21\s*(?:karat|k|عيار)[^}\n]{0,80}?(?:sell|price|buy|بيع)[^:\d]{0,15}(\d{4,5}(?:\.\d+)?)',
        ):
            m = re.search(pat, raw, flags=re.IGNORECASE)
            if m:
                val = float(m.group(1))
                if is_valid_21k(val):
                    return val

    # 2) Data attributes on DOM elements
    for el in soup.find_all(True):
        for attr, val in el.attrs.items():
            if not attr.startswith("data-"):
                continue
            attr_l = attr.lower()
            if "21" in attr_l or "price" in attr_l or "gold" in attr_l:
                num = extract_price_in_range(str(val))
                if num is not None and ("21" in attr_l or "karat" in attr_l):
                    return num

    return None


def _discover_api_endpoints(session: requests.Session, base_url: str, html: str) -> List[str]:
    parsed = urlparse(base_url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    candidates: List[str] = []
    seen = set()

    def add_url(u: str) -> None:
        clean = u.split("#", 1)[0].strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            candidates.append(clean)

    for path in COMMON_PRICE_PATHS:
        add_url(urljoin(root + "/", path.lstrip("/")))

    # Check sitemap.xml for price/gold URLs
    try:
        sm_resp = session.get(urljoin(root, "/sitemap.xml"), timeout=10)
        if sm_resp.ok and "<urlset" in sm_resp.text:
            root_xml = ElementTree.fromstring(sm_resp.text)
            for loc in root_xml.iter():
                if loc.tag.endswith("loc") and loc.text:
                    loc_l = loc.text.lower()
                    if any(k in loc_l for k in ("price", "gold", "rate", "karat")):
                        add_url(loc.text)
    except Exception:
        pass

    # Inspect JS bundles referenced on page for API routes
    soup = BeautifulSoup(html, "html.parser")
    script_urls = []
    for s in soup.select("script[src]"):
        src = urljoin(base_url, s["src"])
        if urlparse(src).netloc == parsed.netloc:
            script_urls.append(src)

    for js_url in script_urls[:6]:
        try:
            js_resp = session.get(js_url, timeout=12)
            if not js_resp.ok:
                continue
            for m in re.finditer(r"""["']((?:/|https?://[^"']+)(?:api|wp-json|gold|price|rate)[^"']{0,80})["']""", js_resp.text, re.I):
                route = m.group(1)
                if route.startswith("http"):
                    if urlparse(route).netloc == parsed.netloc:
                        add_url(route)
                else:
                    add_url(urljoin(root + "/", route.lstrip("/")))
        except Exception:
            continue

    return candidates[:14]


def try_gold_era_alternative(session: requests.Session, url: str) -> Tuple[Optional[float], str]:
    try:
        resp = session.get(url, timeout=20, allow_redirects=True)
        html = resp.text
        debug_snippets(html, "gold_era")

        # Attempt 1: embedded JSON / DOM attributes
        price = parse_embedded_json_21k(html)
        if price is not None:
            return price, resp.url

        # Attempt 2: standard table/text parser on final URL
        price = parse_table_or_text_21k(html)
        if price is not None:
            return price, resp.url

        # Attempt 3: API / sitemap / JS bundle discovery
        for endpoint in _discover_api_endpoints(session, resp.url, html):
            try:
                ep_resp = session.get(
                    endpoint,
                    headers={**HEADERS, "Referer": resp.url, "X-Requested-With": "XMLHttpRequest"},
                    timeout=12,
                )
                if not ep_resp.ok:
                    continue
                ctype = (ep_resp.headers.get("Content-Type") or "").lower()
                if "json" in ctype or ep_resp.text.lstrip().startswith(("{", "[")):
                    payload = ep_resp.json()
                    val = _search_json_for_21k(payload, endpoint)
                    if val is not None:
                        return val, endpoint
                else:
                    val = parse_embedded_json_21k(ep_resp.text) or parse_table_or_text_21k(ep_resp.text)
                    if val is not None:
                        return val, endpoint
            except Exception:
                continue

        return None, resp.url
    except Exception as exc:
        logger.warning("[gold_era] alternative fetch error: %s", exc)
        return None, url


ADAPTERS: Dict[str, Callable[[str], Optional[float]]] = {
    "goldbullioneg": parse_table_or_text_21k,
    "msagold": parse_msagold,
}


def fetch_source(name: str, url: str) -> QuoteResult:
    session = requests.Session()
    session.headers.update(HEADERS)

    if name == "gold_era":
        price, used_url = try_gold_era_alternative(session, url)
        if price is not None:
            logger.info("[gold_era] extracted 21K = %.2f from %s", price, used_url)
            return QuoteResult(name, used_url, price, True, None)
        return QuoteResult(name, used_url, None, False, "js_or_waf_blocked_no_api_found")

    parser = ADAPTERS[name]
    try:
        resp = session.get(url, timeout=20, allow_redirects=True)
        resp.raise_for_status()
        debug_snippets(resp.text, name)
        price = parser(resp.text)
        if price is None:
            return QuoteResult(name, resp.url, None, False, "karat_21_not_found_in_html")
        logger.info("[%s] extracted 21K = %.2f from %s", name, price, resp.url)
        return QuoteResult(name, resp.url, price, True, None)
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
                if is_valid_21k(val):
                    return val
            fallback = re.search(r"عيار\s*21[^\d]*(\d{4,5}(?:\.\d+)?)", text)
            if fallback:
                val = float(fallback.group(1))
                if is_valid_21k(val):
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
    elif len(values) == 1:
        live_val = values[0]
        prev = load_previous_prices(output_path)
        if prev is not None and abs(live_val - float(prev["21"])) / float(prev["21"]) > MAX_PAIR_DIFF_RATIO:
            final_21 = round(live_val, 2)
            mode = "single_source_live"
        elif prev is None:
            final_21 = round(live_val, 2)
            mode = "single_source_live"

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
    run_bot()
