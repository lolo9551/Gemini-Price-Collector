import asyncio
import json
import logging
import os
import re
import statistics
import time
import urllib.request
from dataclasses import dataclass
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


@dataclass(frozen=True)
class TelegramSourceConfig:
    name: str
    entity: str
    photo_shot_path: Path
    preview_shot_path: Path

    @property
    def url(self) -> str:
        return f"https://t.me/{self.entity}"

    @property
    def preview_url(self) -> str:
        return f"https://t.me/s/{self.entity}"


TELEGRAM_SOURCES: tuple[TelegramSourceConfig, ...] = (
    TelegramSourceConfig(
        name="elamana_telegram",
        entity="elamanaAm",
        photo_shot_path=Path("/tmp/elamana_tg.jpg"),
        preview_shot_path=Path("/tmp/elamana_preview.png"),
    ),
    TelegramSourceConfig(
        name="omar_reda_telegram",
        entity="Omar_Reda_jewelery",
        photo_shot_path=Path("/tmp/omar_reda_tg.jpg"),
        preview_shot_path=Path("/tmp/omar_reda_preview.png"),
    ),
    TelegramSourceConfig(
        name="younan_telegram",
        entity="younangold",
        photo_shot_path=Path("/tmp/younan_tg.jpg"),
        preview_shot_path=Path("/tmp/younan_preview.png"),
    ),
    TelegramSourceConfig(
        name="mahmoud_heaba_telegram",
        entity="mahmoudheaba",
        photo_shot_path=Path("/tmp/mahmoud_heaba_tg.jpg"),
        preview_shot_path=Path("/tmp/mahmoud_heaba_preview.png"),
    ),
    TelegramSourceConfig(
        name="elsaadany_telegram",
        entity="Elsaadanyjewellery",
        photo_shot_path=Path("/tmp/elsaadany_tg.jpg"),
        preview_shot_path=Path("/tmp/elsaadany_preview.png"),
    ),
    TelegramSourceConfig(
        name="selema_gold_telegram",
        entity="selemagoldegypt",
        photo_shot_path=Path("/tmp/selema_gold_tg.jpg"),
        preview_shot_path=Path("/tmp/selema_gold_preview.png"),
    ),
)

DEFAULT_OUTPUT_PATH = Path("prices.json")
OUTPUT_PATH = DEFAULT_OUTPUT_PATH
SHOT_PATH = Path("/tmp/gold_era_table.png")

MAX_CACHE_AGE_HOURS = 48.0
TG_CONCURRENCY_LIMIT = 2
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("gold_bot")


def _fmt_exc(exc: BaseException) -> str:
    msg = str(exc).strip()
    name = type(exc).__name__
    return f"{name}:{msg}" if msg else name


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


def _extract_21k_from_segment(segment: str) -> float | None:
    if not segment:
        return None
    s = re.sub(r"\s+", " ", _strip_contact_noise(_normalize_digits(segment))).strip()

    sell_patterns = [
        r"(?:البيع|بيع|sell)\s*[:：]?\s*(?:local\s*gold\s*)?عيار\s*21\D{0,35}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(?:local\s*gold\s*)?عيار\s*21\D{0,35}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(?:local\s*gold\s*21|21\s*[kK]|21k|c21)\D{0,45}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)\D{0,35}(?:local\s*gold\s*21|عيار\s*21|21\s*[kK]|21k)",
    ]
    for pat in sell_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val = _clean_num(m.group(1))
            if val is not None and 1500.0 <= val <= 25000.0:
                return round(val, 2)

    buy_patterns = [
        r"(?:الشراء|شراء|buy)\s*[:：]?\s*(?:local\s*gold\s*)?عيار\s*21\D{0,35}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
    ]
    for pat in buy_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val = _clean_num(m.group(1))
            if val is not None and 1500.0 <= val <= 25000.0:
                return round(val, 2)

    k24_patterns = [
        r"(?:البيع|بيع|sell)\s*[:：]?\s*(?:local\s*gold\s*)?(?:عيار\s*24|24\s*[kK]|24k)\D{0,35}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
    ]
    for pat in k24_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val24 = _clean_num(m.group(1))
            if val24 is not None and 2000.0 <= val24 <= 30000.0:
                return round(val24 * (21.0 / 24.0), 2)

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

    val = _extract_21k_from_segment(cleaned_text)
    if val is not None:
        return val

    norm_all = _normalize_digits(cleaned_text).lower()
    if any(k in norm_all for k in ("البيع", "الشراء", "عيار", "21", "جنيه", "egp")):
        nums: list[float] = []
        for m in re.finditer(r"\b(\d{4}(?:[.,٬]\d{3})?(?:\.\d{1,2})?)\b", norm_all):
            num = _clean_num(m.group(1))
            if num is not None and 3500.0 <= num <= 9500.0:
                nums.append(round(num, 2))
        if nums:
            return round(statistics.median(nums), 2)

    return None


def _extract_sell_24_to_21_ratio_val(text: str) -> float | None:
    if not text or _is_ad_only_message(text):
        return None
    norm = re.sub(r"\s+", " ", _strip_contact_noise(_normalize_digits(text)))

    m21_sell = re.search(
        r"(?:البيع|بيع|sell)\s*[:：]?\s*عيار\s*21\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        norm,
        flags=re.IGNORECASE,
    )
    m24_sell = re.search(
        r"(?:البيع|بيع|sell)\s*[:：]?\s*عيار\s*24\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        norm,
        flags=re.IGNORECASE,
    )
    if not (m21_sell and m24_sell):
        return None

    v21 = _clean_num(m21_sell.group(1))
    v24 = _clean_num(m24_sell.group(1))
    if v21 and v24 and v21 > 0:
        ratio = v24 / v21
        if 1.11 <= ratio <= 1.18 and 1500.0 <= v21 <= 25000.0:
            return round(v21, 2)
    return None


def _extract_tg_value_with_origin(text: str, base_origin: str) -> tuple[float | None, str | None]:
    direct = _extract_21k_from_text(text)
    if direct is not None:
        return direct, base_origin
    ratio_sell = _extract_sell_24_to_21_ratio_val(text)
    if ratio_sell is not None:
        return ratio_sell, "ratio_24k_sell"
    return None, None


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

    if abs(tg_val - anchor) / anchor <= rel_tol:
        return round(tg_val, 2), "direct_21k", None

    as_21_from_24 = tg_val * (21.0 / 24.0)
    if abs(as_21_from_24 - anchor) / anchor <= rel_tol:
        return round(as_21_from_24, 2), "derived_from_24k", None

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
        return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": _fmt_exc(exc)}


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
        return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": _fmt_exc(exc)}


def _safe_unlink(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except Exception:
        pass


def _ocr_table_fast(img_path: Path) -> str:
    try:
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
    except Exception:
        return ""


async def _fetch_gold_era_async() -> dict[str, Any]:
    if async_playwright is None:
        return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": "playwright_not_installed"}

    browser = None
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
                    return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": val, "ok": True, "error": None}
                await page.wait_for_timeout(1200)

            body_text = await page.evaluate("() => document.body ? document.body.innerText : ''")
            val = _extract_21k_from_text(body_text)
            if val is not None:
                logger.info("[gold_era:rendered] extracted 21K = %.2f", val)
                return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": val, "ok": True, "error": None}

            SHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
            table_loc = page.locator("table").first
            if await table_loc.count() > 0:
                await table_loc.scroll_into_view_if_needed()
                await table_loc.screenshot(path=str(SHOT_PATH))
            else:
                await page.screenshot(path=str(SHOT_PATH), full_page=False)

        ocr_text = await asyncio.to_thread(_ocr_table_fast, SHOT_PATH)
        val = _extract_21k_from_text(ocr_text)
        if val is not None:
            logger.info("[gold_era:table_ocr] extracted 21K = %.2f", val)
            return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": val, "ok": True, "error": None}

        return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": "table_ocr_no_21k"}
    except Exception as exc:
        logger.warning("[gold_era] error: %s", exc)
        return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": _fmt_exc(exc)}
    finally:
        _safe_unlink(SHOT_PATH)
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass


async def _fetch_web_sources_isolated() -> list[dict[str, Any]]:
    async def _safe_bullion() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(asyncio.to_thread(fetch_goldbullioneg), timeout=40)
        except Exception as exc:
            return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{_fmt_exc(exc)}"}

    async def _safe_msa() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(asyncio.to_thread(fetch_msagold), timeout=40)
        except Exception as exc:
            return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{_fmt_exc(exc)}"}

    async def _safe_era() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(_fetch_gold_era_async(), timeout=45)
        except Exception as exc:
            return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{_fmt_exc(exc)}"}

    gathered = await asyncio.gather(_safe_bullion(), _safe_msa(), _safe_era(), return_exceptions=True)
    defaults = [
        ("goldbullioneg", GOLDBULLION_URL),
        ("msagold", MSAGOLD_URL),
        ("gold_era", GOLD_ERA_URL),
    ]
    out: list[dict[str, Any]] = []
    for (name, url), item in zip(defaults, gathered):
        if isinstance(item, dict):
            out.append(item)
        else:
            out.append({"source": name, "url": url, "karat_21": None, "ok": False, "error": str(item)})
    return out


async def _fetch_telegram_preview_ocr_fallback(cfg: TelegramSourceConfig) -> tuple[float | None, str | None]:
    if async_playwright is None:
        return None, None

    browser = None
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
            page.set_default_timeout(12000)
            await page.goto(cfg.preview_url, wait_until="domcontentloaded", timeout=15000)
            await page.wait_for_timeout(1000)

            cards = page.locator(".tgme_widget_message_wrap")
            count = await cards.count()
            cfg.preview_shot_path.parent.mkdir(parents=True, exist_ok=True)

            for idx in range(count - 1, max(-1, count - 4), -1):
                card = cards.nth(idx)
                card_txt = (await card.inner_text()) or ""
                if _is_ad_only_message(card_txt):
                    continue
                val, origin = _extract_tg_value_with_origin(card_txt, "preview_dom")
                if val is not None:
                    logger.info("[%s:preview_dom] extracted 21K = %.2f", cfg.name, val)
                    return val, origin
                await card.scroll_into_view_if_needed()
                await card.screenshot(path=str(cfg.preview_shot_path))
                ocr_txt = await asyncio.to_thread(_ocr_table_fast, cfg.preview_shot_path)
                val, origin = _extract_tg_value_with_origin(ocr_txt, "preview_ocr")
                if val is not None:
                    logger.
