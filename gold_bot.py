import argparse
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


def _pick_higher_21k(candidates: list[float]) -> float | None:
    valid = [round(v, 2) for v in candidates if 1500.0 <= v <= 25000.0]
    if not valid:
        return None
    k21_scale = [v for v in valid if v <= 12000.0]
    pool = k21_scale if k21_scale else valid
    return max(pool)


def _extract_21k_candidates_from_segment(segment: str) -> list[float]:
    if not segment:
        return []
    s = re.sub(r"\s+", " ", _strip_contact_noise(_normalize_digits(segment))).strip()

    patterns = [
        r"(?:البيع|بيع|sell|الشراء|شراء|buy)\s*[:：]?\s*(?:local\s*gold\s*)?عيار\s*21\D{0,35}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(?:local\s*gold\s*)?عيار\s*21\D{0,35}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(?:local\s*gold\s*21|21\s*[kK]|21k|c21)\D{0,45}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)\D{0,35}(?:local\s*gold\s*21|عيار\s*21|21\s*[kK]|21k)",
    ]
    found: list[float] = []
    for pat in patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val = _clean_num(m.group(1))
            if val is not None and 1500.0 <= val <= 25000.0:
                found.append(round(val, 2))

    if found:
        return found

    k24_patterns = [
        r"(?:البيع|بيع|sell|الشراء|شراء|buy)?\s*[:：]?\s*(?:local\s*gold\s*)?(?:عيار\s*24|24\s*[kK]|24k)\D{0,35}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
    ]
    derived: list[float] = []
    for pat in k24_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val24 = _clean_num(m.group(1))
            if val24 is not None and 2000.0 <= val24 <= 30000.0:
                derived.append(round(val24 * (21.0 / 24.0), 2))
    return derived


def _extract_21k_from_text(text: str) -> float | None:
    if not text or _is_ad_only_message(text):
        return None

    cleaned_text = _strip_contact_noise(text)
    line_candidates: list[float] = []

    for line in cleaned_text.splitlines():
        norm_line = _normalize_digits(line)
        if any(k in norm_line.lower() for k in ("21", "24", "عيار", "sell", "buy", "egp", "جنيه")):
            line_candidates.extend(_extract_21k_candidates_from_segment(line))

    picked = _pick_higher_21k(line_candidates)
    if picked is not None:
        return picked

    seg_candidates = _extract_21k_candidates_from_segment(cleaned_text)
    picked = _pick_higher_21k(seg_candidates)
    if picked is not None:
        return picked

    norm_all = _normalize_digits(cleaned_text).lower()
    if any(k in norm_all for k in ("البيع", "الشراء", "عيار", "21", "جنيه", "egp")):
        nums: list[float] = []
        for m in re.finditer(r"\b(\d{4}(?:[.,٬]\d{3})?(?:\.\d{1,2})?)\b", norm_all):
            num = _clean_num(m.group(1))
            if num is not None and 3500.0 <= num <= 9500.0:
                nums.append(round(num, 2))
        if nums:
            return max(nums)

    return None


def _extract_24_to_21_ratio_higher_val(text: str) -> float | None:
    if not text or _is_ad_only_message(text):
        return None
    norm = re.sub(r"\s+", " ", _strip_contact_noise(_normalize_digits(text)))

    vals_21: list[float] = []
    for m in re.finditer(
        r"(?:البيع|بيع|sell|الشراء|شراء|buy)?\s*[:：]?\s*عيار\s*21\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        norm,
        flags=re.IGNORECASE,
    ):
        v = _clean_num(m.group(1))
        if v is not None and 1500.0 <= v <= 25000.0:
            vals_21.append(round(v, 2))

    vals_24_derived: list[float] = []
    for m in re.finditer(
        r"(?:البيع|بيع|sell|الشراء|شراء|buy)?\s*[:：]?\s*عيار\s*24\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        norm,
        flags=re.IGNORECASE,
    ):
        v24 = _clean_num(m.group(1))
        if v24 is not None and 2000.0 <= v24 <= 30000.0:
            vals_24_derived.append(round(v24 * (21.0 / 24.0), 2))

    if vals_21 and vals_24_derived:
        best_21 = max(vals_21)
        best_derived = max(vals_24_derived)
        ratio = (best_derived * (24.0 / 21.0)) / best_21
        if 1.11 <= ratio <= 1.18:
            return max(best_21, best_derived)
    return None


def _extract_tg_value_with_origin(text: str, base_origin: str) -> tuple[float | None, str | None]:
    direct = _extract_21k_from_text(text)
    if direct is not None:
        return direct, base_origin
    ratio_val = _extract_24_to_21_ratio_higher_val(text)
    if ratio_val is not None:
        return ratio_val, "ratio_24k_higher"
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


async def _fetch_msagold_playwright_fallback() -> dict[str, Any]:
    if async_playwright is None:
        return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}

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
            page.set_default_timeout(20000)
            await page.goto(MSAGOLD_URL, wait_until="domcontentloaded", timeout=25000)
            try:
                await page.wait_for_selector("table tr", timeout=10000)
            except Exception:
                pass

            rows_text = await page.evaluate(
                """() => Array.from(document.querySelectorAll('table tr'))
                    .map(r => (r.innerText || '').replace(/\\t+/g, ' | ').trim())
                    .join('\\n')"""
            )
            val = _extract_21k_from_text(rows_text)
            if val is not None:
                logger.info("[msagold:playwright] extracted 21K = %.2f", val)
                return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": val, "ok": True, "error": None}

            body_text = await page.evaluate("() => document.body ? document.body.innerText : ''")
            val = _extract_21k_from_text(body_text)
            if val is not None:
                logger.info("[msagold:rendered] extracted 21K = %.2f", val)
                return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": val, "ok": True, "error": None}

            return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[msagold:playwright] error: %s", err_txt)
        return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": f"pw_err:{err_txt}"}
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass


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
            page.set_default_timeout(20000)

            await page.goto(GOLD_ERA_URL, wait_until="domcontentloaded", timeout=25000)
            try:
                await page.wait_for_selector("table", timeout=8000)
            except Exception:
                pass

            for _ in range(2):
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
                await page.wait_for_timeout(1000)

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
        err_txt = _fmt_exc(exc)
        logger.warning("[gold_era] error: %s", err_txt)
        return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": err_txt}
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
            err_txt = _fmt_exc(exc)
            return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_msa() -> dict[str, Any]:
        try:
            res = await asyncio.wait_for(asyncio.to_thread(fetch_msagold), timeout=30)
            if res.get("ok"):
                return res
            if res.get("error") == "21k_not_found":
                return await asyncio.wait_for(_fetch_msagold_playwright_fallback(), timeout=35)
            return res
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_era() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(_fetch_gold_era_async(), timeout=45)
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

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
                    logger.info("[%s:preview_ocr] extracted 21K = %.2f", cfg.name, val)
                    return val, origin
    except Exception:
        return None, None
    finally:
        _safe_unlink(cfg.preview_shot_path)
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
    return None, None


def _message_score(txt: str, val: float) -> float:
    cleaned = _strip_contact_noise(_normalize_digits(txt))
    low = cleaned.lower()
    score = 0.0
    if "الأسعار" in cleaned or "اسعار" in cleaned:
        score += 4.0
    if "البيع" in cleaned or "بيع" in cleaned or "sell" in low:
        score += 5.0
    if "الشراء" in cleaned or "شراء" in cleaned or "buy" in low:
        score += 3.0
    if "عيار" in cleaned:
        score += 3.0
    if "21" in cleaned:
        score += 5.0
    if "24" in cleaned:
        score += 2.0
    if "جنيه" in cleaned or "egp" in low:
        score += 2.0
    if val >= 6150.0:
        score -= 4.0
    return score


async def _fetch_telegram_channel_async(
    client: TelegramClient,
    cfg: TelegramSourceConfig,
) -> dict[str, Any]:
    try:
        entity = await client.get_entity(cfg.entity)
        messages = await client.get_messages(entity, limit=60)

        candidates: list[tuple[float, int, float, str]] = []
        photo_msgs = []
        text_msgs_count = 0

        for idx, msg in enumerate(messages):
            txt = (
                getattr(msg, "message", None)
                or getattr(msg, "raw_text", None)
                or getattr(msg, "text", None)
                or ""
            )
            if txt.strip():
                text_msgs_count += 1
            val, origin = _extract_tg_value_with_origin(txt, "direct_21k_text")
            if val is not None and origin is not None:
                sig_score = _message_score(txt, val)
                msg_id = int(getattr(msg, "id", 0) or 0)
                recency_bonus = max(0.0, 25.0 - (idx * 0.4))
                total_score = sig_score * 2.5 + recency_bonus
                candidates.append((total_score, msg_id, val, origin))
            elif getattr(msg, "photo", None) is not None and len(photo_msgs) < 1:
                photo_msgs.append((idx, msg))

        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
            best_score, best_msg_id, best_val, best_origin = candidates[0]
            logger.info(
                "[%s] extracted 21K = %.2f (msg_id=%d, score=%.1f, origin=%s, text_msgs=%d)",
                cfg.name,
                best_val,
                best_msg_id,
                best_score,
                best_origin,
                text_msgs_count,
            )
            return {
                "source": cfg.name,
                "url": cfg.url,
                "tg_channel": cfg.entity,
                "tg_msg_id": best_msg_id,
                "karat_21": best_val,
                "tg_extract_origin": best_origin,
                "tg_price_side": "higher_of_pair",
                "ok": True,
                "error": None,
            }

        cfg.photo_shot_path.parent.mkdir(parents=True, exist_ok=True)
        for idx, msg in photo_msgs:
            downloaded_path: Path | None = None
            msg_id = int(getattr(msg, "id", 0) or 0)
            try:
                downloaded = await asyncio.wait_for(
                    client.download_media(msg, file=str(cfg.photo_shot_path)),
                    timeout=10,
                )
                if downloaded:
                    downloaded_path = Path(downloaded)
                    ocr_txt = await asyncio.to_thread(_ocr_table_fast, downloaded_path)
                    val, origin = _extract_tg_value_with_origin(ocr_txt, "telethon_photo_ocr")
                    if val is not None and origin is not None:
                        logger.info(
                            "[%s:ocr] extracted 21K = %.2f (msg_id=%d, idx=%d)",
                            cfg.name,
                            val,
                            msg_id,
                            idx,
                        )
                        return {
                            "source": cfg.name,
                            "url": cfg.url,
                            "tg_channel": cfg.entity,
                            "tg_msg_id": msg_id,
                            "karat_21": val,
                            "tg_extract_origin": origin,
                            "tg_price_side": "higher_of_pair",
                            "ok": True,
                            "error": None,
                        }
            except Exception:
                continue
            finally:
                _safe_unlink(cfg.photo_shot_path)
                if downloaded_path is not None:
                    _safe_unlink(downloaded_path)

        preview_val, preview_origin = await asyncio.wait_for(
            _fetch_telegram_preview_ocr_fallback(cfg),
            timeout=18,
        )
        if preview_val is not None:
            return {
                "source": cfg.name,
                "url": cfg.url,
                "tg_channel": cfg.entity,
                "karat_21": preview_val,
                "tg_extract_origin": preview_origin,
                "tg_price_side": "higher_of_pair",
                "ok": True,
                "error": None,
            }

        logger.info(
            "[%s] no_21k (msgs=%d, text_msgs=%d, photos=%d)",
            cfg.name,
            len(messages),
            text_msgs_count,
            len(photo_msgs),
        )
        return {
            "source": cfg.name,
            "url": cfg.url,
            "tg_channel": cfg.entity,
            "karat_21": None,
            "ok": False,
            "error": "karat_21_not_found_in_tg",
        }
    except Exception as exc:
        logger.warning("[%s] error: %s", cfg.name, exc)
        return {
            "source": cfg.name,
            "url": cfg.url,
            "tg_channel": cfg.entity,
            "karat_21": None,
            "ok": False,
            "error": str(exc),
        }


async def _fetch_telegram_sources_async() -> list[dict[str, Any]]:
    api_id_raw = (os.getenv("TG_API_ID") or "").strip()
    api_hash = (os.getenv("TG_API_HASH") or "").strip()
    raw_session = os.getenv("TG_SESSION") or ""
    session_str = "".join(raw_session.split())

    if not api_id_raw or not api_hash or not session_str:
        return [
            {
                "source": cfg.name,
                "url": cfg.url,
                "tg_channel": cfg.entity,
                "karat_21": None,
                "ok": False,
                "error": "secrets_not_configured",
            }
            for cfg in TELEGRAM_SOURCES
        ]

    if TelegramClient is None or StringSession is None:
        return [
            {
                "source": cfg.name,
                "url": cfg.url,
                "tg_channel": cfg.entity,
                "karat_21": None,
                "ok": False,
                "error": "telethon_not_installed",
            }
            for cfg in TELEGRAM_SOURCES
        ]

    try:
        api_id = int(api_id_raw)
        logger.info(
            "[telegram] session_len=%d channels=%d",
            len(session_str),
            len(TELEGRAM_SOURCES),
        )
        client = TelegramClient(StringSession(session_str), api_id, api_hash)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                return [
                    {
                        "source": cfg.name,
                        "url": cfg.url,
                        "tg_channel": cfg.entity,
                        "karat_21": None,
                        "ok": False,
                        "error": "session_unauthorized",
                    }
                    for cfg in TELEGRAM_SOURCES
                ]

            sem = asyncio.Semaphore(TG_CONCURRENCY_LIMIT)

            async def _fetch_one(cfg: TelegramSourceConfig) -> dict[str, Any]:
                async with sem:
                    try:
                        return await asyncio.wait_for(
                            _fetch_telegram_channel_async(client, cfg),
                            timeout=45,
                        )
                    except Exception as exc:
                        logger.warning(
                            "[%s] isolated timeout/error: %s",
                            cfg.name,
                            exc,
                        )
                        return {
                            "source": cfg.name,
                            "url": cfg.url,
                            "tg_channel": cfg.entity,
                            "karat_21": None,
                            "ok": False,
                            "error": f"isolated_err:{exc}",
                        }

            gathered = await asyncio.gather(
                *(_fetch_one(cfg) for cfg in TELEGRAM_SOURCES),
                return_exceptions=True,
            )
            results: list[dict[str, Any]] = []
            for cfg, item in zip(TELEGRAM_SOURCES, gathered):
                if isinstance(item, dict):
                    results.append(item)
                else:
                    results.append(
                        {
                            "source": cfg.name,
                            "url": cfg.url,
                            "tg_channel": cfg.entity,
                            "karat_21": None,
                            "ok": False,
                            "error": str(item),
                        }
                    )
            return results
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
    except Exception as exc:
        logger.warning("[telegram] client error: %s", exc)
        return [
            {
                "source": cfg.name,
                "url": cfg.url,
                "tg_channel": cfg.entity,
                "karat_21": None,
                "ok": False,
                "error": str(exc),
            }
            for cfg in TELEGRAM_SOURCES
        ]


def _compute_trimmed_mean(values: list[float]) -> float:
    if len(values) >= 3:
        ordered = sorted(values)
        return round(statistics.mean(ordered[1:-1]), 2)
    return round(statistics.mean(values), 2)


def _derive_karats(k21: float) -> dict[str, float]:
    k24 = round(k21 * (24.0 / 21.0), 2)
    k22 = round(k21 * (22.0 / 21.0), 2)
    k18 = round(k21 * (18.0 / 21.0), 2)
    k14 = round(k21 * (14.0 / 21.0), 2)
    pound_8g = round(k21 * 8.0, 2)
    ounce_24_equiv = round(k24 * 31.1034768, 2)
    return {
        "24": k24,
        "22": k22,
        "21": round(k21, 2),
        "18": k18,
        "14": k14,
        "gold_pound_8g_21": pound_8g,
        "ounce_24_gram_equiv": ounce_24_equiv,
    }


def _load_previous_prices(output_path: Path) -> dict[str, Any] | None:
    if not output_path.exists():
        return None
    try:
        return json.loads(output_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _get_fresh_cache_anchor(
    previous: dict[str, Any] | None,
) -> tuple[float | None, bool]:
    if not previous or not isinstance(previous.get("prices"), dict):
        return None, False
    raw_21 = previous["prices"].get("21")
    if not isinstance(raw_21, (int, float)) or raw_21 <= 0:
        return None, False

    updated_raw = previous.get("updated_at")
    if isinstance(updated_raw, str):
        try:
            dt = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age_hours = (
                datetime.now(timezone.utc) - dt
            ).total_seconds() / 3600.0
            if age_hours > MAX_CACHE_AGE_HOURS:
                return float(raw_21), False
        except Exception:
            return None, False

    return float(raw_21), True


async def main(output_path: str | Path | None = None) -> None:
    target_path = Path(output_path) if output_path is not None else OUTPUT_PATH
    previous = _load_previous_prices(target_path)

    web_task = asyncio.create_task(_fetch_web_sources_isolated())
    tg_task = asyncio.create_task(_fetch_telegram_sources_async())
    web_res, tg_res = await asyncio.gather(
        web_task,
        tg_task,
        return_exceptions=True,
    )

    if isinstance(web_res, list):
        web_quotes = web_res
    else:
        err = str(web_res)
        web_quotes = [
            {
                "source": "goldbullioneg",
                "url": GOLDBULLION_URL,
                "karat_21": None,
                "ok": False,
                "error": err,
            },
            {
                "source": "msagold",
                "url": MSAGOLD_URL,
                "karat_21": None,
                "ok": False,
                "error": err,
            },
            {
                "source": "gold_era",
                "url": GOLD_ERA_URL,
                "karat_21": None,
                "ok": False,
                "error": err,
            },
        ]

    if isinstance(tg_res, list):
        tg_quotes = tg_res
    else:
        err = str(tg_res)
        tg_quotes = [
            {
                "source": cfg.name,
                "url": cfg.url,
                "tg_channel": cfg.entity,
                "karat_21": None,
                "ok": False,
                "error": err,
            }
            for cfg in TELEGRAM_SOURCES
        ]

    web_anchors = [
        float(q["karat_21"])
        for q in web_quotes
        if q.get("ok") and isinstance(q.get("karat_21"), (int, float))
    ]

    cache_val, cache_fresh = _get_fresh_cache_anchor(previous)
    if len(web_anchors) >= 2:
        anchor_source = "web_median"
        anchors = web_anchors
    elif cache_fresh and cache_val is not None:
        anchor_source = "fresh_cache"
        anchors = [cache_val]
    elif len(web_anchors) == 1:
        anchor_source = "single_web_anchor"
        anchors = web_anchors
    else:
        anchor_source = "none"
        anchors = []

    normalized_tg_quotes: list[dict[str, Any]] = []
    for q_tg in tg_quotes:
        if q_tg.get("ok") and isinstance(q_tg.get("karat_21"), (int, float)):
            raw_tg_val = float(q_tg["karat_21"])
            norm_val, norm_tag, reject_reason = _normalize_tg_to_21k_with_anchor(
                raw_tg_val,
                anchors,
                rel_tol=0.06,
            )
            if norm_val is not None:
                normalized_tg_quotes.append(
                    {
                        **q_tg,
                        "karat_21": norm_val,
                        "raw_karat_21": raw_tg_val,
                        "tg_norm_mode": norm_tag,
                        "tg_anchor_source": anchor_source,
                        "error": None,
                    }
                )
            else:
                normalized_tg_quotes.append(
                    {
                        **q_tg,
                        "karat_21": None,
                        "raw_karat_21": raw_tg_val,
                        "ok": False,
                        "tg_norm_mode": None,
                        "tg_anchor_source": anchor_source,
                        "error": reject_reason,
                    }
                )
        else:
            normalized_tg_quotes.append(q_tg)

    quotes = [*web_quotes, *normalized_tg_quotes]
    valid_vals = [
        q["karat_21"]
        for q in quotes
        if q.get("ok") and isinstance(q.get("karat_21"), (int, float))
    ]
    sources_ok = len(valid_vals)

    if valid_vals:
        k21 = _compute_trimmed_mean([float(v) for v in valid_vals])
        prices = _derive_karats(k21)
        source_mode = "local_trimmed_mean" if sources_ok >= 2 else "single_source"
    elif cache_val is not None:
        k21 = round(cache_val, 2)
        prices = (
            previous["prices"]
            if isinstance(previous, dict)
            and isinstance(previous.get("prices"), dict)
            else _derive_karats(k21)
        )
        source_mode = (
            "cached_fallback"
            if cache_fresh
            else "stale_cached_fallback"
        )
    else:
        k21 = 0.0
        prices = _derive_karats(0.0)
        source_mode = "no_data"

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "indicative_only": True,
        "source_mode": source_mode,
        "anchor_source": anchor_source,
        "sources_ok": sources_ok,
        "sources_total": len(quotes),
        "global_ref_21": None,
        "spread_pct": None,
        "prices": prices,
        "debug_quotes": quotes,
    }

    target_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    logger.info(
        "Wrote %s | mode=%s | anchor=%s | ok=%d/%d | 21K=%.2f",
        target_path,
        source_mode,
        anchor_source,
        sources_ok,
        len(quotes),
        k21,
    )


def run_bot(output_path: str | Path = "prices.json") -> None:
    global OUTPUT_PATH
    OUTPUT_PATH = Path(output_path)
    asyncio.run(main(OUTPUT_PATH))


if __name__ == "__main__":
    run_bot()
