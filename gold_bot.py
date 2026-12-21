import asyncio
import json
import logging
import os
import re
import statistics
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageEnhance, ImageOps
import pytesseract

try:
    from playwright.async_api import async_playwright
except Exception:  # pragma: no cover
    async_playwright = None

try:
    from telethon import TelegramClient
    from telethon.sessions import StringSession
except Exception:  # pragma: no cover
    TelegramClient = None
    StringSession = None

GOLDBULLION_URL = "https://goldbullioneg.com/"
MSAGOLD_URL = "https://msagold.com/"
GOLD_ERA_URL = "https://gold-era.eg/gold-price/"
ELAMANA_TG_URL = "https://t.me/elamanaAm"
ELAMANA_TG_PREVIEW_URL = "https://t.me/s/elamanaAm"
ELAMANA_TG_ENTITY = "elamanaAm"

OUTPUT_PATH = Path("prices.json")
SHOT_PATH = Path("/tmp/gold_era_table.png")
TG_SHOT_PATH = Path("/tmp/elamana_tg.jpg")
TG_PREVIEW_SHOT_PATH = Path("/tmp/elamana_preview.png")

MAX_CACHE_AGE_HOURS = 48.0
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("gold_bot")


def _normalize_digits(text: str) -> str:
    return text.translate(ARABIC_DIGITS) if text else ""


def _clean_num(raw: str) -> float | None:
    if not raw:
        return None
    s = _normalize_digits(raw).replace(",", "").replace("٬", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _strip_contact_noise(text: str) -> str:
    cleaned = re.sub(r"https?://\S+|t\.me/\S+|www\.\S+", " ", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:\+?20[\s-]?)?0?1[0125]\d[\s-]?\d{3}[\s-]?\d{4}", " ", cleaned)
    cleaned = re.sub(r"\b\d{7,15}\b", " ", cleaned)
    cleaned = re.sub(r"[\u200b-\u200f\u202a-\u202e\u064b-\u065f\u0670]", " ", cleaned)
    return cleaned


def _is_ad_only_message(text: str) -> bool:
    norm = _normalize_digits(text).lower()
    has_price_signal = any(k in norm for k in ("البيع", "الشراء", "عيار", "sell", "buy", "21k", "24k"))
    if has_price_signal:
        return False
    return "view group" in norm or "مجوهرات الأمانة" in norm


def _is_plausible_21k(val: float | None, anchor_vals: list[float] | None = None, max_rel_diff: float = 0.06) -> bool:
    if val is None or not (1500.0 <= val <= 25000.0):
        return False
    if anchor_vals:
        anchor = statistics.median(anchor_vals)
        if anchor > 0 and abs(val - anchor) / anchor > max_rel_diff:
            return False
    return True


def _extract_21k_from_segment(segment: str) -> float | None:
    if not segment:
        return None
    s = re.sub(r"\s+", " ", _strip_contact_noise(_normalize_digits(segment))).strip()

    sell_patterns = [
        r"(?:البيع|بيع|sell)\s*[:：]?\s*(?:local\s*gold\s*)?عيار\s*21\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(?:local\s*gold\s*)?عيار\s*21\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(?:local\s*gold\s*21|21\s*[kK]|21k|c21)\D{0,45}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)\D{0,30}(?:local\s*gold\s*21|عيار\s*21|21\s*[kK]|21k)",
    ]
    for pat in sell_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val = _clean_num(m.group(1))
            if _is_plausible_21k(val):
                return round(val, 2)

    buy_patterns = [
        r"(?:الشراء|شراء|buy)\s*[:：]?\s*(?:local\s*gold\s*)?عيار\s*21\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
    ]
    for pat in buy_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val = _clean_num(m.group(1))
            if _is_plausible_21k(val):
                return round(val, 2)

    k24_patterns = [
        r"(?:البيع|بيع|sell|الشراء|شراء|buy)?\s*[:：]?\s*(?:local\s*gold\s*)?(?:عيار\s*24|24\s*[kK]|24k)\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
    ]
    for pat in k24_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val24 = _clean_num(m.group(1))
            if val24 is not None and 2000.0 <= val24 <= 30000.0:
                derived = round(val24 * (21.0 / 24.0), 2)
                if _is_plausible_21k(derived):
                    return derived

    return None


def _extract_21k_from_text(text: str) -> float | None:
    if not text or _is_ad_only_message(text):
        return None

    cleaned_text = _strip_contact_noise(text)

    for line in cleaned_text.splitlines():
        norm_line = _normalize_digits(line)
        if any(k in norm_line.lower() for k in ("21", "24", "عيار", "sell", "buy", "egp", "جنيه")):
            val = _extract_21k_from_segment(line)
            if val is not None:
                return val

    return _extract_21k_from_segment(cleaned_text)


def _extract_internal_24_to_21_ratio_val(text: str) -> float | None:
    """إذا ذكرت رسالة تليجرام سعر عيار 24 وسعر 21 معاً وتحققت النسبة الداخلية (~1.1428)، نعيد سعر 21."""
    if not text:
        return None
    norm = re.sub(r"\s+", " ", _strip_contact_noise(_normalize_digits(text)))

    m21 = re.search(r"عيار\s*21\D{0,25}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)", norm)
    m24 = re.search(r"عيار\s*24\D{0,25}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)", norm)
    if not (m21 and m24):
        return None

    v21 = _clean_num(m21.group(1))
    v24 = _clean_num(m24.group(1))
    if v21 and v24 and v21 > 0:
        ratio = v24 / v21
        if 1.11 <= ratio <= 1.18 and _is_plausible_21k(v21):
            return round(v21, 2)
    return None


def _normalize_tg_to_21k_with_anchor(
    tg_val: float | None,
    anchor_vals: list[float],
    rel_tol: float = 0.06,
) -> tuple[float | None, str | None, str | None]:
    if tg_val is None or not (1500.0 <= tg_val <= 25000.0):
        return None, None, "invalid_range"

    if not anchor_vals:
        return None, None, "unanchored_rejected"

    anchor = statistics.median(anchor_vals)
    if anchor <= 0:
        return None, None, "invalid_anchor"

    # 1) تطابق مباشر كعيار 21 (يعمل لأي مستوى سعري مستقبلي)
    if abs(tg_val - anchor) / anchor <= rel_tol:
        return round(tg_val, 2), "direct_21k", None

    # 2) احتمال التباس عيار 24: نختبر هل (tg_val * 21/24) يطابق المرجع النسبي
    as_21_from_24 = tg_val * (21.0 / 24.0)
    if abs(as_21_from_24 - anchor) / anchor <= rel_tol:
        return round(as_21_from_24, 2), "derived_from_24k", None

    # 3) احتمال التباس عيار 18
    as_21_from_18 = tg_val * (21.0 / 18.0)
    if abs(as_21_from_18 - anchor) / anchor <= rel_tol:
        return round(as_21_from_18, 2), "derived_from_18k", None

    return None, None, "outlier_rejected"


def _fetch_html(url: str, timeout: int = 18, retries: int = 2) -> str:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Safari/537.36"
                    ),
                    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(1.2 * (attempt + 1))
    raise last_exc or RuntimeError(f"failed to fetch {url}")


def _strip_tags(html: str) -> str:
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def fetch_goldbullioneg() -> dict[str, Any]:
    try:
        html = _fetch_html(GOLDBULLION_URL)
        text = _strip_tags(html)
        val = _extract_21k_from_text(text)
        if val is not None:
            logger.info("[goldbullioneg] extracted 21K = %.2f from %s", val, GOLDBULLION_URL)
            return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": val, "ok": True, "error": None}
        return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        logger.warning("[goldbullioneg] fetch error: %s", exc)
        return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": str(exc)}


def fetch_msagold() -> dict[str, Any]:
    try:
        html = _fetch_html(MSAGOLD_URL)
        text = _strip_tags(html)
        val = _extract_21k_from_text(text)
        if val is not None:
            logger.info("[msagold] extracted 21K = %.2f from %s", val, MSAGOLD_URL)
            return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": val, "ok": True, "error": None}
        return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        logger.warning("[msagold] fetch error: %s", exc)
        return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": str(exc)}


def _ocr_table_fast(img_path: Path) -> str:
    img = Image.open(img_path).convert("L")
    w, h = img.size
    if max(w, h) < 1600:
        img = img.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
    img = ImageEnhance.Contrast(ImageOps.autocontrast(img)).enhance(1.6)

    for lang in ("eng+ara", "eng"):
        try:
            txt = pytesseract.image_to_string(img, config=f"--psm 6 -l {lang}")
            if _extract_21k_from_text(txt) is not None:
                return txt
        except Exception:
            continue
    return ""


async def _fetch_gold_era_async() -> dict[str, Any]:
    if async_playwright is None:
        return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": "playwright_not_installed"}

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1366, "height": 900},
            )
            page = await context.new_page()
            page.set_default_timeout(25000)

            await page.goto(GOLD_ERA_URL, wait_until="domcontentloaded", timeout=30000)
            try:
                await page.wait_for_selector("table", timeout=12000)
            except Exception:
                pass

            for _ in range(3):
                rows_text = await page.evaluate(
                    """() => {
                        const rows = Array.from(document.querySelectorAll('table tr'));
                        return rows.map(r => (r.innerText || '').trim()).join('\\n');
                    }"""
                )
                val = _extract_21k_from_text(rows_text)
                if val is not None:
                    logger.info("[gold_era:dom_table] extracted 21K = %.2f", val)
                    await browser.close()
                    return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": val, "ok": True, "error": None}
                await page.wait_for_timeout(1200)

            body_text = await page.evaluate("() => document.body ? document.body.innerText : ''")
            val = _extract_21k_from_text(body_text)
            if val is not None:
                logger.info("[gold_era:rendered] extracted 21K = %.2f", val)
                await browser.close()
                return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": val, "ok": True, "error": None}

            SHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
            table_loc = page.locator("table").first
            if await table_loc.count() > 0:
                await table_loc.scroll_into_view_if_needed()
                await table_loc.screenshot(path=str(SHOT_PATH))
            else:
                await page.screenshot(path=str(SHOT_PATH), full_page=False)

            await browser.close()

            ocr_text = await asyncio.to_thread(_ocr_table_fast, SHOT_PATH)
            val = _extract_21k_from_text(ocr_text)
            if val is not None:
                logger.info("[gold_era:table_ocr] extracted 21K = %.2f", val)
                return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": val, "ok": True, "error": None}

            return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": "table_ocr_no_21k"}
    except Exception as exc:
        logger.warning("[gold_era] error: %s", exc)
        return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": str(exc)}


async def _fetch_elamana_preview_ocr_fallback() -> float | None:
    if async_playwright is None:
        return None
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                viewport={"width": 900, "height": 1100},
            )
            page = await context.new_page()
            page.set_default_timeout(1200
