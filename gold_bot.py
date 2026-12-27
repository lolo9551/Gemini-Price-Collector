import argparse
import asyncio
import json
import logging
import os
import re
import shutil
import statistics
import subprocess
import threading
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import io
import urllib.error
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

GOLDBULLION_URL = "https://goldbullioneg.com/%d8%a3%d8%b3%d8%b9%d8%a7%d8%b1-%d8%a7%d9%84%d8%b0%d9%87%d8%a8/"
MSAGOLD_URL = "https://msagold.com/"
GOLD_ERA_URL = "https://gold-era.eg/gold-price/"
GOLDEN_CIRCLE_URL = "https://golden-circle.net/ar/prices"
EDAHAB_URL = "https://edahabapp.com/"
NAGMADIN_URL = "https://nagmadin.com/home"
ELGALLA_URL = "https://elgallagold.com/"
EMPIRE_OF_GOLD_URL = "https://empireofgold.co/gold-price"
ISAGHA_URL = "https://market.isagha.com/"
DAHABZAMAN_URL = "https://dahabzaman.eg/en/gold-prices#price-history"
BULLION_TRADING_CENTER_URL = "https://ta3weem.com/ar/gold-data-sources/btc"
DAHABMASR_URL = "https://dahabmasr.com/"
GOLDADY_URL = "https://goldady.com/ar"
DOAAH_URL = "https://www.doaah.com/gold-price-egypt/"
# Insta Dahab: allowed by its owners on 26 Dec 2026 for research only. WHEN THEY ASK TO STOP, TAKE IT OUT AT ONCE (delete every "instadahab").
INSTADAHAB_URL = "https://instadahab.com/eg/gold-price"
# These often show another source's price: in a run where the two are exactly equal, the first is left out of the average. Otherwise it counts.
# Gramz shows the prices of Dahab Masr. Amr Al Ghayati is the founder of MSA Gold.
COPY_OF: dict[str, str] = {"doaah": "isagha", "saghaonline_app": "isagha", "instadahab": "goldbullioneg", "gramz": "dahabmasr", "alghayati_telegram": "msagold"}
# The same pages as in the gold-test bot, read in the same way (page_reader.py). Kept or removed in both bots together (27 Dec 2026).
SHARED_PAGES = {
    "masrawy": ("site", "https://www.masrawy.com/gold"),
    "swissgold": ("swissgold", "https://www.swissgold.com.eg/product/gold-coin-king-george"),
    "gramz": ("gramz", "https://gramz.app/prices/en/gold-price-today-egypt"),
    "kmk": ("kmk", "https://kmk-gold.com/en/products/gold"),
    "souqeldahb": ("souq", "https://souqeldahb.com/"),
}
TROY_OUNCE_GRAMS = 31.1034768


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
    TelegramSourceConfig(                    # the group of the founder of MSA Gold, read by short_posts.py
        name="alghayati_telegram",
        entity="Amr_ALGhayati",
        photo_shot_path=Path("/tmp/alghayati_tg.jpg"),
        preview_shot_path=Path("/tmp/alghayati_preview.png"),
    ),
    TelegramSourceConfig(                    # writes "610/630 دهب 76/77 فضه": read by short_posts.py, never from its pictures
        name="redalazurde_telegram",
        entity="redalazurde",
        photo_shot_path=Path("/tmp/redalazurde_tg.jpg"),
        preview_shot_path=Path("/tmp/redalazurde_preview.png"),
    ),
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
    TelegramSourceConfig(
        name="mahmoud_tawfik_elsaigh_telegram",
        entity="mahmoud_tawfik_elsaigh",
        photo_shot_path=Path("/tmp/mahmoud_tawfik_tg.jpg"),
        preview_shot_path=Path("/tmp/mahmoud_tawfik_preview.png"),
    ),
    TelegramSourceConfig(
        name="liali_jewellery_telegram",
        entity="lialijewellary",
        photo_shot_path=Path("/tmp/liali_jewellery_tg.jpg"),
        preview_shot_path=Path("/tmp/liali_jewellery_preview.png"),
    ),
    TelegramSourceConfig(
        name="simon_gold_telegram",
        entity="simongold1982",
        photo_shot_path=Path("/tmp/simon_gold_tg.jpg"),
        preview_shot_path=Path("/tmp/simon_gold_preview.png"),
    ),
    TelegramSourceConfig(
        name="elmanahri_telegram",
        entity="elmanahri",
        photo_shot_path=Path("/tmp/elmanahri_tg.jpg"),
        preview_shot_path=Path("/tmp/elmanahri_preview.png"),
    ),
    TelegramSourceConfig(
        name="goldprices10_telegram",
        entity="goldprices10",
        photo_shot_path=Path("/tmp/goldprices10_tg.jpg"),
        preview_shot_path=Path("/tmp/goldprices10_preview.png"),
    ),
    TelegramSourceConfig(
        name="sahmmisr_telegram",
        entity="sahmmisr",
        photo_shot_path=Path("/tmp/sahmmisr_tg.jpg"),
        preview_shot_path=Path("/tmp/sahmmisr_preview.png"),
    ),
)

# Big channels with many other posts: only their price posts are read, by _fetch_price_posts_only, never by the general readers.
# Sahm Misr posts up to once a minute, so its page is asked only for posts with "عيار 21".
# Shops whose price pictures are read first by table_reader.py, the reader of the gold-test bot. The older ways are the backup.
PICTURE_TABLES = ("omar_reda_telegram",)
PUBLIC_GROUPS = {"elamana_telegram": "elamana", "alghayati_telegram": "alghayati"}    # their messages have public pages: short_posts.py
GROUP_TOP: dict[str, int] = {}           # the number of the newest message of each group, saved in prices.json
# El Manahri deletes its posts after a day, and then only old ones are left, the oldest of May 2026. So its last good price is kept until a
# newer post comes. It starts with the one of 24 Dec 2026. Saved in prices.json.
LAST_GOOD: dict[str, dict[str, Any]] = {"elmanahri_telegram": {"karat_21": 5620.0, "price_updated_at": "2026-12-24T18:51:26+00:00"}}
PRICE_POSTS_ONLY = {
    "goldprices10_telegram": "https://t.me/s/goldprices10",
    "sahmmisr_telegram": "https://t.me/s/sahmmisr?q=%D8%B9%D9%8A%D8%A7%D8%B1%2021",
}
# Two pages on Facebook and two apps, read through a phone that puts pictures of them in Google Drive (phone.py). Needs the secret GDRIVE_KEY.
# gold2today there and sahmmisr on Telegram are one source: the picture is used first, Telegram when it fails. So with Souq El Dahb: its app
# first, its website when that fails (27 Dec 2026). Sagha Online is left out when it shows iSagha's price (COPY_OF).
PHONE_PAGES = {
    "sahmmisr_telegram": ("gold2today", "https://t.me/sahmmisr"),
    "yousif_facebook": ("yousif", "https://www.facebook.com/Jewelery.Yousif"),
    "saghaonline_app": ("sagha gold", "https://play.google.com/store/apps/details?id=com.saghaonline.app"),
    "souqeldahb": ("souq gold", "https://souqeldahb.com/"),
}

DEFAULT_OUTPUT_PATH = Path("prices.json")
OUTPUT_PATH = DEFAULT_OUTPUT_PATH
SHOT_PATH = Path("/tmp/gold_era_table.png")

MAX_CACHE_AGE_HOURS = 48.0
TG_CONCURRENCY_LIMIT = 2
GLOBAL_BAND_TOL = 0.07
PRICE_OUTLIER_TOL = 0.0082  # Exclude quotes deviating >0.82% from price median
PRICE_EMERGENCY_TOL = 0.025  # Emergency fallback band if strict filter leaves < 2 quotes
MAX_QUOTE_AGE_HOURS_DEFAULT = 24.0
MAX_QUOTE_AGE_HOURS_BY_SOURCE: dict[str, float] = {
    "goldbullioneg": 12.0,
    "msagold": 12.0,
    "gold_era": 12.0,
    "golden_circle": 12.0,
    "edahab": 12.0,
    "elamana_telegram": 24.0,
    "omar_reda_telegram": 24.0,
    "younan_telegram": 24.0,
    "mahmoud_heaba_telegram": 24.0,
    "elsaadany_telegram": 24.0,
    "selema_gold_telegram": 24.0,
    "mahmoud_tawfik_elsaigh_telegram": 24.0,
    "liali_jewellery_telegram": 24.0,
    "simon_gold_telegram": 24.0,
    "nagmadin": 12.0,
    "elgallagold": 12.0,
    "empireofgold": 12.0,
    "isagha": 12.0,
    "dahabzaman": 12.0,
    "bulliontradingcenter": 12.0,
    "dahabmasr": 12.0,
    "goldady": 12.0,
    "doaah": 12.0,
    "masrawy": 24.0,
    "swissgold": 24.0,
    "gramz": 24.0,
    "kmk": 24.0,
    "souqeldahb": 24.0,
    "alghayati_telegram": 24.0,
    "instadahab": 12.0,
    "elmanahri_telegram": 24.0,
    "redalazurde_telegram": 24.0,
    "goldprices10_telegram": 24.0,
    "sahmmisr_telegram": 24.0,
    "yousif_facebook": 24.0,
    "saghaonline_app": 24.0,
}
FRESHNESS_HALF_LIFE_HOURS = 6.0
MIN_FRESHNESS_WEIGHT = 0.25
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("gold_bot")

OCR_TIMEOUT = 5  # seconds for one image reading; after that Tesseract is really stopped, not only left behind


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


def _fetch_json(url: str, headers: dict[str, str] | None = None, timeout: int = 5) -> dict[str, Any] | None:
    try:
        req_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json",
        }
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, headers=req_headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return None


def _fetch_global_expected_21k() -> dict[str, Any]:
    """Compute indicative 21K EGP/g from spot XAU/USD and USD/EGP with short timeouts."""
    spot_usd_oz: float | None = None
    usd_egp: float | None = None
    spot_src: str | None = None
    fx_src: str | None = None
    errors: list[str] = []

    goldapi_key = (os.getenv("GOLDAPI_KEY") or "").strip()
    if goldapi_key:
        data = _fetch_json(
            "https://www.goldapi.io/api/XAU/USD",
            headers={"x-access-token": goldapi_key},
            timeout=5,
        )
        if isinstance(data, dict) and isinstance(data.get("price"), (int, float)) and data["price"] > 1000:
            spot_usd_oz = float(data["price"])
            spot_src = "goldapi"
        else:
            errors.append("goldapi_miss")

    if spot_usd_oz is None:
        # Public XAU spot fallback (xaus.com)
        data = _fetch_json("https://xaus.com/api/v1/spot", timeout=5)
        if isinstance(data, dict):
            raw_spot = data.get("spot_usd_oz")
            if raw_spot is None and isinstance(data.get("xau"), dict):
                raw_spot = data["xau"].get("price")
            if isinstance(raw_spot, (int, float)) and 1000.0 <= float(raw_spot) <= 15000.0:
                spot_usd_oz = float(raw_spot)
                spot_src = "xaus_spot"
            else:
                errors.append("xaus_miss")

    if spot_usd_oz is None:
        # Free XAU spot (gold-api.com), used when the ones above do not answer
        data = _fetch_json("https://api.gold-api.com/price/XAU", timeout=5)
        raw_spot = data.get("price") if isinstance(data, dict) else None
        if isinstance(raw_spot, (int, float)) and 1000.0 <= float(raw_spot) <= 15000.0:
            spot_usd_oz = float(raw_spot)
            spot_src = "gold_api_com"
        else:
            errors.append("gold_api_com_miss")

    if spot_usd_oz is None:
        # Secondary Stooq CSV fallback
        try:
            req = urllib.request.Request(
                "https://stooq.com/q/l/?s=xauusd&f=sd2t2ohlcv&h&e=csv",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                lines = resp.read().decode("utf-8", errors="ignore").splitlines()
            if len(lines) >= 2:
                parts = lines[1].split(",")
                if len(parts) >= 7:
                    val = _clean_num(parts[6])
                    if val is not None and 1000.0 <= val <= 15000.0:
                        spot_usd_oz = val
                        spot_src = "stooq_xauusd"
        except Exception as exc:
            errors.append(f"stooq:{_fmt_exc(exc)}")

    fx_data = _fetch_json("https://api.frankfurter.dev/v1/latest?base=USD&symbols=EGP", timeout=5)
    if isinstance(fx_data, dict):
        rates = fx_data.get("rates")
        if isinstance(rates, dict) and isinstance(rates.get("EGP"), (int, float)) and rates["EGP"] > 10:
            usd_egp = float(rates["EGP"])
            fx_src = "frankfurter"

    if usd_egp is None:
        fx_alt = _fetch_json("https://open.er-api.com/v6/latest/USD", timeout=5)
        if isinstance(fx_alt, dict):
            rates = fx_alt.get("rates")
            if isinstance(rates, dict) and isinstance(rates.get("EGP"), (int, float)) and rates["EGP"] > 10:
                usd_egp = float(rates["EGP"])
                fx_src = "er_api"

    if spot_usd_oz is None or usd_egp is None:
        logger.info("[global_ref] unavailable spot=%s fx=%s errs=%s", spot_usd_oz, usd_egp, errors)
        return {
            "ok": False,
            "expected_21k": None,
            "spot_usd_oz": spot_usd_oz,
            "usd_egp": usd_egp,
            "spot_src": spot_src,
            "fx_src": fx_src,
            "errors": errors,
        }

    expected_21k = round((spot_usd_oz / TROY_OUNCE_GRAMS) * usd_egp * (21.0 / 24.0), 2)
    logger.info(
        "[global_ref] spot=%.2f (%s) usd_egp=%.4f (%s) -> expected_21k=%.2f",
        spot_usd_oz,
        spot_src,
        usd_egp,
        fx_src,
        expected_21k,
    )
    return {
        "ok": True,
        "expected_21k": expected_21k,
        "spot_usd_oz": round(spot_usd_oz, 2),
        "usd_egp": round(usd_egp, 4),
        "spot_src": spot_src,
        "fx_src": fx_src,
        "errors": errors,
    }


def _match_karat_to_expected(
    val: float,
    expected_21k: float | None,
    tol: float = GLOBAL_BAND_TOL,
) -> tuple[float | None, str | None]:
    if not (1500.0 <= val <= 25000.0):
        return None, None

    if expected_21k is None or expected_21k <= 0:
        if 4200.0 <= val <= 6200.0:
            return round(val, 2), "unanchored_21k"
        derived_24 = round(val * (21.0 / 24.0), 2)
        if 4200.0 <= derived_24 <= 6200.0:
            return derived_24, "unanchored_derived_24k"
        return None, None

    candidates = [
        (round(val, 2), "direct_21k"),
        (round(val * (21.0 / 24.0), 2), "derived_from_24k"),
        (round(val * (21.0 / 18.0), 2), "derived_from_18k"),
    ]
    for cand, tag in candidates:
        if abs(cand - expected_21k) / expected_21k <= tol:
            return cand, tag
    return None, None


def _extract_pair_nums(segment: str) -> list[float]:
    nums: list[float] = []
    for m in re.finditer(r"\b(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)\b", _normalize_digits(segment)):
        v = _clean_num(m.group(1))
        if v is not None and 1500.0 <= v <= 25000.0:
            nums.append(round(v, 2))
    return nums


def _pick_higher_of_pair_in_segment(segment: str, expected_21k: float | None) -> float | None:
    raw_nums = _extract_pair_nums(segment)
    if not raw_nums:
        return None
    mapped: list[float] = []
    for n in raw_nums:
        c, _ = _match_karat_to_expected(n, expected_21k, tol=GLOBAL_BAND_TOL)
        if c is not None:
            mapped.append(c)
    if mapped:
        return max(mapped)
    return None


def _extract_21k_candidates_from_segment(segment: str, expected_21k: float | None = None) -> list[float]:
    if not segment:
        return []
    s = re.sub(r"\s+", " ", _strip_contact_noise(_normalize_digits(segment))).strip()

    sell_patterns = [
        r"(?:البيع|بيع|sell)\s*[:\-]?\s*(?:local\s*gold\s*)?عيار\s*21\s*[:\-]?\s*(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(?:البيع|بيع|sell)\s*[:\-]?\s*(?:local\s*gold\s*21|21\s*[kK]|21k|c21)\s*[:\-]?\s*(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
    ]
    for pat in sell_patterns:
        m = re.search(pat, s, flags=re.IGNORECASE)
        if m:
            v = _clean_num(m.group(1))
            if v is not None:
                c, _ = _match_karat_to_expected(v, expected_21k, tol=GLOBAL_BAND_TOL)
                if c is not None:
                    return [c]

    row_patterns = [
        r"(?:local\s*gold\s*)?عيار\s*21([^\n|]{0,80})",
        r"(?:local\s*gold\s*21|21\s*[kK]|21k|c21)([^\n|]{0,80})",
    ]
    found: list[float] = []
    for pat in row_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            picked = _pick_higher_of_pair_in_segment(m.group(1), expected_21k)
            if picked is not None:
                found.append(picked)

    if found:
        return found

    k24_patterns = [
        r"(?:local\s*gold\s*)?(?:عيار\s*24|24\s*[kK]|24k)([^\n|]{0,80})",
    ]
    derived: list[float] = []
    for pat in k24_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            nums = _extract_pair_nums(m.group(1))
            if nums:
                best_24 = max(nums)
                c, _ = _match_karat_to_expected(best_24 * (21.0 / 24.0), expected_21k, tol=GLOBAL_BAND_TOL)
                if c is not None:
                    derived.append(c)
    return derived


def _extract_21k_from_text(
    text: str,
    expected_21k: float | None = None,
    allow_loose_fallback: bool = False,
) -> float | None:
    if not text or _is_ad_only_message(text):
        return None

    cleaned_text = _strip_contact_noise(text)
    line_candidates: list[float] = []

    for line in cleaned_text.splitlines():
        norm_line = _normalize_digits(line)
        if any(k in norm_line.lower() for k in ("21", "24", "عيار", "local gold", "sell", "buy", "egp", "جنيه")):
            line_candidates.extend(_extract_21k_candidates_from_segment(line, expected_21k))

    if line_candidates:
        return max(line_candidates)

    seg_candidates = _extract_21k_candidates_from_segment(cleaned_text, expected_21k)
    if seg_candidates:
        return max(seg_candidates)

    # Direct Arabic/English card patterns with decimal support (e.g. ذهب عيار 21  5,725.95)
    card_patterns = [
        r"(?:ذهب\s*)?عيار\s*21[^\d]{0,25}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"21\s*[kK][^\d]{0,25}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
    ]
    for pat in card_patterns:
        for m in re.finditer(pat, _normalize_digits(cleaned_text), flags=re.I):
            v = _clean_num(m.group(1))
            if v is not None:
                c, _ = _match_karat_to_expected(v, expected_21k, tol=GLOBAL_BAND_TOL)
                if c is not None:
                    return c

    if allow_loose_fallback:
        loose: list[float] = []
        for m in re.finditer(r"\b(\d{4}(?:[.,٬]\d{3})?(?:\.\d{1,2})?)\b", _normalize_digits(cleaned_text)):
            v = _clean_num(m.group(1))
            if v is None:
                continue
            if 4200.0 <= v <= 6200.0:
                loose.append(round(v, 2))
            elif 6150.0 < v <= 7500.0:
                derived = round(v * (21.0 / 24.0), 2)
                if 4200.0 <= derived <= 6200.0:
                    loose.append(derived)
        if loose:
            return max(loose)

    return None


def _extract_elamana_21k(text: str) -> tuple[float | None, str | None]:
    """elamana_telegram: the selling price of 21K in its price list. The general readers missed it, because the shop writes "5630جنيه" without a
    space, and took an old post in which only the 24K buying price had one: 6440 x 21/24 = 5635 (found on 27 Dec 2026)."""
    import short_posts
    k = short_posts.amana(text)
    return (max(k[21]), "price_list_21k") if k else (None, None)


def _extract_reda_21k(text: str, expected_21k: float | None) -> tuple[float | None, str | None]:
    """redalazurde_telegram: "610/630 دهب 76/77 فضه", the higher side of the gold pair (short_posts.py)."""
    import short_posts
    pair = short_posts.gold(short_posts.clean(text), expected_21k)
    return (float(pair[1]), "short_pair_21k") if pair else (None, None)


def _extract_elmanahri_21k_from_text(
    text: str,
    expected_21k: float | None = None,
    anchor_vals: list[float] | None = None,
) -> tuple[float | None, str | None]:
    """Exclusive parser for elmanahri_telegram: handles full 4-digit prices and 3-digit suffixes (e.g. 710/730)."""
    if not text or _is_ad_only_message(text):
        return None, None
    cleaned = _strip_contact_noise(_normalize_digits(text))

    # 1. Standard full 4-digit / decimal 21K extraction first
    direct = _extract_21k_from_text(cleaned, expected_21k=expected_21k, allow_loose_fallback=False)
    if direct is not None:
        return round(direct, 2), "direct_21k_text"

    # 2. Pair / slash patterns like 710/730 or 5740/5770 (prefer higher side)
    pair_matches = list(re.finditer(r"\b(\d{3,4}(?:\.\d{1,2})?)\s*[/\-–|]\s*(\d{3,4}(?:\.\d{1,2})?)\b", cleaned))
    raw_candidates: list[float] = []
    for m in pair_matches:
        a = _clean_num(m.group(1))
        b = _clean_num(m.group(2))
        vals = [x for x in (a, b) if x is not None]
        if vals:
            raw_candidates.append(max(vals))

    if not raw_candidates:
        for m in re.finditer(r"\b(\d{3}(?:\.\d{1,2})?)\b", cleaned):
            v = _clean_num(m.group(1))
            if v is not None:
                raw_candidates.append(v)

    if not raw_candidates:
        return None, None

    ref_pool: list[float] = []
    if expected_21k is not None and expected_21k > 0:
        ref_pool.append(float(expected_21k))
    if anchor_vals:
        ref_pool.extend(float(v) for v in anchor_vals if isinstance(v, (int, float)) and v > 0)
    if not ref_pool:
        return None, None

    ref = statistics.median(ref_pool)
    best_val: float | None = None
    best_diff = float("inf")
    best_origin = "suffix_3digit_21k"

    for raw in raw_candidates:
        if raw >= 1000.0:
            mapped, _ = _match_karat_to_expected(raw, ref, tol=GLOBAL_BAND_TOL)
            if mapped is not None:
                diff = abs(mapped - ref)
                if diff < best_diff:
                    best_diff = diff
                    best_val = mapped
                    best_origin = "direct_21k_text"
            continue

        # Reconstruct 3-digit suffix (e.g. 730 -> 5730 or 6730) using thousands prefix from ref
        base_thousands = int(ref // 1000) * 1000
        for prefix in (base_thousands - 1000, base_thousands, base_thousands + 1000):
            if prefix < 0:
                continue
            cand = round(prefix + raw, 2)
            if abs(cand - ref) / ref <= GLOBAL_BAND_TOL:
                diff = abs(cand - ref)
                if diff < best_diff:
                    best_diff = diff
                    best_val = cand
                    best_origin = "suffix_3digit_21k"

    if best_val is not None:
        return best_val, best_origin
    return None, None


def _extract_tg_value_with_origin(
    text: str,
    base_origin: str,
    expected_21k: float | None = None,
    allow_loose_fallback: bool = False,
) -> tuple[float | None, str | None]:
    direct = _extract_21k_from_text(
        text,
        expected_21k=expected_21k,
        allow_loose_fallback=allow_loose_fallback,
    )
    if direct is not None:
        return direct, base_origin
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


def _fetch_html_with_meta(url: str, timeout: int = 15, retries: int = 1) -> tuple[str, dict[str, str]]:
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
                hdrs = {k: v for k, v in resp.headers.items()}
                body = resp.read().decode("utf-8", errors="ignore")
                return body, hdrs
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(1.0)
    raise last_exc or RuntimeError(f"failed to fetch {url}")


def _fetch_html(url: str, timeout: int = 15, retries: int = 1) -> str:
    body, _ = _fetch_html_with_meta(url, timeout=timeout, retries=retries)
    return body


def _strip_tags(html: str) -> str:
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_bulliontradingcenter_21k(html_or_text: str, expected_21k: float | None = None) -> float | None:
    """Extract 21K sell price (e.g. 5676.80) from Ta3weem BTC gold data page."""
    if not html_or_text:
        return None
    norm = _normalize_digits(_strip_tags(html_or_text))
    # Look for "ذهب عيار 21" followed by buy/sell numbers (e.g. 5,616.40  5,676.80)
    m = re.search(r"ذهب\s*عيار\s*21(.{0,160})", norm)
    if m:
        seg = m.group(1)
        nums: list[float] = []
        for nm in re.finditer(r"\b(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)\b", seg):
            v = _clean_num(nm.group(1))
            if v is not None and 4200.0 <= v <= 6500.0:
                nums.append(round(v, 2))
        if nums:
            if expected_21k:
                near = [n for n in nums if abs(n - expected_21k) / expected_21k <= GLOBAL_BAND_TOL]
                if near:
                    return max(near)
            return max(nums)
    # Fallback: table rows
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html_or_text, flags=re.S | re.I)
    for row in rows:
        cells = [
            re.sub(r"\s+", " ", _normalize_digits(_strip_tags(c))).strip()
            for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, flags=re.S | re.I)
        ]
        joined = " | ".join(cells)
        if "21" in joined and ("عيار" in joined or "ذهب" in joined):
            nums = []
            for c in cells:
                for nm in re.finditer(r"\b(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)\b", c):
                    v = _clean_num(nm.group(1))
                    if v is not None and 4200.0 <= v <= 6500.0:
                        nums.append(round(v, 2))
            if nums:
                return max(nums)
    return None


def _extract_goldbullion_21k_from_html(html: str, expected_21k: float | None = None) -> float | None:
    """Extract 21K price from Gold Bullion EG HTML table rows first, then text fallback."""
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S | re.I)
    for row in rows:
        cells = [
            re.sub(r"\s+", " ", _normalize_digits(_strip_tags(c))).strip()
            for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, flags=re.S | re.I)
        ]
        if not cells:
            continue
        joined = " | ".join(cells)
        if "21" in joined and ("عيار" in joined or "ذهب" in joined or "21k" in joined.lower()):
            nums: list[float] = []
            for c in cells:
                for m in re.finditer(r"\b(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)\b", c):
                    v = _clean_num(m.group(1))
                    if v is not None and 4200.0 <= v <= 6500.0:
                        nums.append(round(v, 2))
            if nums:
                if expected_21k:
                    near = [n for n in nums if abs(n - expected_21k) / expected_21k <= GLOBAL_BAND_TOL]
                    if near:
                        return max(near)
                # Prefer the lower/sell-side value if a close pair is present, else max
                s_nums = sorted(nums)
                if len(s_nums) >= 2 and (s_nums[1] - s_nums[0]) <= 120:
                    return s_nums[0]
                return max(nums)

    text = _strip_tags(html)
    return _extract_21k_from_text(text, expected_21k=expected_21k)


def fetch_goldbullioneg(expected_21k: float | None = None) -> dict[str, Any]:
    urls = (GOLDBULLION_URL, "https://goldbullioneg.com/")
    last_err = "21k_not_found"
    for url in urls:
        try:
            html, hdrs = _fetch_html_with_meta(url)
            val = _extract_goldbullion_21k_from_html(html, expected_21k=expected_21k)
            if val is not None:
                ts = _extract_http_last_modified_iso(hdrs)
                logger.info("[goldbullioneg] extracted 21K = %.2f from %s", val, url)
                return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
        except Exception as exc:
            last_err = _fmt_exc(exc)
            logger.warning("[goldbullioneg] fetch error (%s): %s", url, last_err)
    return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": last_err}


def _cairo_iso(year: str, month: int, day: str, hour: int, minute: str) -> str | None:
    try:
        return datetime(int(year), month, int(day), hour, int(minute), tzinfo=ZoneInfo("Africa/Cairo")).astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def _checked_21k(rows: dict[int, tuple[float, float]]) -> float | None:
    """What you pay for 21K, only if the two sides are close and 24K fits it (so 24K can never pass for 21K)."""
    if 21 not in rows:
        return None
    pay, get = max(rows[21]), min(rows[21])
    if pay / get - 1 > 0.03 or (24 in rows and abs(max(rows[24]) * 21 / 24 / pay - 1) > 0.01):
        return None
    return round(pay, 2)


def _extract_btc_21k(html: str) -> tuple[float | None, str | None]:
    """Table row: "ذهب عيار 21 5,577.00 0.250% 5,648.20 0.252% 08:21 23/12/2026" - price and its own time."""
    flat = re.sub(r"\s+", " ", _normalize_digits(_strip_tags(html or "")))
    rows, stamp = {}, None
    for m in re.finditer(r"ذهب عيار (24|21)((?:(?!عيار|جنيه).){10,140}?)(\d{1,2}):(\d\d) ?(\d{1,2})/(\d{1,2})/(20\d\d)", flat):
        prices = [float(x.replace(",", "")) for x in re.findall(r"\d,\d{3}(?:\.\d+)?", m[2])]
        if len(prices) == 2:
            rows[int(m[1])] = (prices[0], prices[1])
            if m[1] == "21":
                stamp = _cairo_iso(m[7], int(m[6]), m[5], int(m[3]), m[4])
    val = _checked_21k(rows)
    return val, stamp if val is not None else None


def _extract_golden_circle_21k(html: str) -> tuple[float | None, str | None]:
    """Table row: "جرام عيار 21 5,674.96 ج.م 5,654.96 ج.م" and "آخر تحديث: ٢٣ ديسمبر ٢٠٢٦ في ٨:٢٢ ص"."""
    flat = re.sub(r"\s+", " ", _normalize_digits(_strip_tags(html or "")))
    rows = {}
    for m in re.finditer(r"جرام عيار (24|21)(?!\d)((?:(?!جرام|عيار).){10,160})", flat):
        prices = [float(x.replace(",", "")) for x in re.findall(r"\d,\d{3}(?:\.\d+)?", m[2])][:2]
        if len(prices) == 2:
            rows.setdefault(int(m[1]), (prices[0], prices[1]))
    val = _checked_21k(rows)
    months = "يناير فبراير مارس أبريل مايو يونيو يوليو أغسطس سبتمبر أكتوبر نوفمبر ديسمبر".split()
    t = re.search(r"آخر تحديث: ?(\d{1,2}) (\S+) (20\d\d) في (\d{1,2}):(\d\d) ([صم])", flat)
    stamp = _cairo_iso(t[3], months.index(t[2]) + 1, t[1], int(t[4]) % 12 + (12 if t[6] == "م" else 0), t[5]) if t and t[2] in months else None
    return val, stamp if val is not None else None


def fetch_golden_circle(expected_21k: float | None = None) -> dict[str, Any]:
    try:
        html, hdrs = _fetch_html_with_meta(GOLDEN_CIRCLE_URL, timeout=15, retries=1)
        val, page_ts = _extract_golden_circle_21k(html)
        if val is None:  # the table changed: read it the older way
            text = _strip_tags(html)
            val = _extract_21k_from_text(text, expected_21k=expected_21k, allow_loose_fallback=True)
        if val is not None:
            ts = page_ts or _extract_http_last_modified_iso(hdrs)
            logger.info("[golden_circle] extracted 21K = %.2f from %s", val, GOLDEN_CIRCLE_URL)
            return {"source": "golden_circle", "url": GOLDEN_CIRCLE_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
        return {"source": "golden_circle", "url": GOLDEN_CIRCLE_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[golden_circle] fetch error: %s", err_txt)
        return {"source": "golden_circle", "url": GOLDEN_CIRCLE_URL, "karat_21": None, "ok": False, "error": err_txt}


def _extract_edahab_21k(html: str) -> float | None:
    """What you pay for 21K, from its price table: the higher side, whether or not the world price is known."""
    text = re.sub(r"[أإآ]", "ا", " ".join(_normalize_digits(_strip_tags(html or "")).split()))
    start = text.find("اسعار الذهب اليوم بالجنيه المصري")        # the table, not the moving figures above it
    if start < 0:
        return None
    num = r"(\d{1,2},?\d{3}(?:\.\d+)?)"
    rows: dict[int, tuple[float, float]] = {}
    for karat in (24, 21):
        m = re.search(rf"عيار {karat}\b(?:(?!عيار).){{0,60}}?{num}(?:(?!عيار)\D){{1,25}}{num}", text[start:])
        if m:
            rows[karat] = tuple(float(x.replace(",", "")) for x in m.groups())
    return _checked_21k(rows) if 24 in rows else None


def fetch_edahab(expected_21k: float | None = None) -> dict[str, Any]:
    try:
        html, hdrs = _fetch_html_with_meta(EDAHAB_URL, timeout=15, retries=1)
        val = _extract_edahab_21k(html)
        if val is not None:
            logger.info("[edahab] read from its price table")
        else:                                    # the page changed: the older way
            val = _extract_goldbullion_21k_from_html(html, expected_21k=expected_21k)
        if val is None:
            text = _strip_tags(html)
            val = _extract_21k_from_text(text, expected_21k=expected_21k, allow_loose_fallback=True)
        if val is not None:
            ts = _extract_http_last_modified_iso(hdrs)
            logger.info("[edahab] extracted 21K = %.2f from %s", val, EDAHAB_URL)
            return {"source": "edahab", "url": EDAHAB_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
        return {"source": "edahab", "url": EDAHAB_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[edahab] fetch error: %s", err_txt)
        return {"source": "edahab", "url": EDAHAB_URL, "karat_21": None, "ok": False, "error": err_txt}


def _extract_nagmadin_21k(text: str) -> float | None:
    """21K price from its own box ("ذهب عيار 21 5,608.96 ج.م/جرام"), never a bar or coin price from the shop below it."""
    flat = re.sub(r"\s+", " ", _normalize_digits(text or ""))
    box = {}
    for karat in (18, 21, 24):
        m = re.search(rf"ذهب عيار {karat} (\d{{1,2}},?\d{{3}}(?:\.\d{{1,2}})?) ?ج\.م\.? ?/ ?جرام", flat)
        if m:
            box[karat] = float(m[1].replace(",", ""))
    if 21 not in box or any(abs(v * 21 / k / box[21] - 1) > 0.01 for k, v in box.items()):
        return None
    return round(box[21], 2)


def fetch_nagmadin(expected_21k: float | None = None) -> dict[str, Any]:
    try:
        html, hdrs = _fetch_html_with_meta(NAGMADIN_URL, timeout=15, retries=1)
        val = _extract_nagmadin_21k(_strip_tags(html))
        if val is not None:
            ts = _extract_page_updated_iso(html) or _extract_http_last_modified_iso(hdrs)
            logger.info("[nagmadin] extracted 21K = %.2f from %s", val, NAGMADIN_URL)
            return {"source": "nagmadin", "url": NAGMADIN_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
        return {"source": "nagmadin", "url": NAGMADIN_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[nagmadin] fetch error: %s", err_txt)
        return {"source": "nagmadin", "url": NAGMADIN_URL, "karat_21": None, "ok": False, "error": err_txt}


async def _fetch_nagmadin_playwright_fallback(expected_21k: float | None = None) -> dict[str, Any]:
    if async_playwright is None:
        return {"source": "nagmadin", "url": NAGMADIN_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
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
            page.set_default_timeout(15000)
            await page.goto(NAGMADIN_URL, wait_until="domcontentloaded", timeout=22000)
            val, body_txt = None, ""
            for _ in range(20):  # the price boxes are filled by a script: wait for the 21K one
                body_txt = await page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText : ''")
                val = _extract_nagmadin_21k(body_txt)
                if val is not None:
                    break
                await page.wait_for_timeout(1000)
            if val is not None:
                page_ts = _extract_page_updated_iso(body_txt)
                logger.info("[nagmadin:playwright] extracted 21K = %.2f", val)
                return {"source": "nagmadin", "url": NAGMADIN_URL, "karat_21": val, "price_updated_at": page_ts, "ok": True, "error": None}
            logger.warning("[nagmadin] no 21K box after 20 s | page shows %r", " ".join(body_txt.split())[:300])
            return {"source": "nagmadin", "url": NAGMADIN_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[nagmadin:playwright] error: %s", err_txt)
        return {"source": "nagmadin", "url": NAGMADIN_URL, "karat_21": None, "ok": False, "error": f"pw_err:{err_txt}"}
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass


def fetch_elgallagold(expected_21k: float | None = None) -> dict[str, Any]:
    try:
        html, hdrs = _fetch_html_with_meta(ELGALLA_URL, timeout=15, retries=1)
        val = _extract_goldbullion_21k_from_html(html, expected_21k=expected_21k)
        if val is None:
            text = _strip_tags(html)
            val = _extract_21k_from_text(text, expected_21k=expected_21k, allow_loose_fallback=True)
        if val is not None:
            ts = _extract_page_updated_iso(html) or _extract_http_last_modified_iso(hdrs)
            logger.info("[elgallagold] extracted 21K = %.2f from %s", val, ELGALLA_URL)
            return {"source": "elgallagold", "url": ELGALLA_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
        return {"source": "elgallagold", "url": ELGALLA_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[elgallagold] fetch error: %s", err_txt)
        return {"source": "elgallagold", "url": ELGALLA_URL, "karat_21": None, "ok": False, "error": err_txt}


def _make_web_fetcher(source_name: str, url: str, allow_loose: bool = True):
    def _fetcher(expected_21k: float | None = None) -> dict[str, Any]:
        try:
            html, hdrs = _fetch_html_with_meta(url, timeout=15, retries=1)
            val = _extract_goldbullion_21k_from_html(html, expected_21k=expected_21k)
            if val is None:
                text = _strip_tags(html)
                val = _extract_21k_from_text(text, expected_21k=expected_21k, allow_loose_fallback=allow_loose)
            if val is not None:
                ts = _extract_page_updated_iso(html) or _extract_http_last_modified_iso(hdrs)
                logger.info("[%s] extracted 21K = %.2f from %s", source_name, val, url)
                return {"source": source_name, "url": url, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
            return {"source": source_name, "url": url, "karat_21": None, "ok": False, "error": "21k_not_found"}
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            logger.warning("[%s] fetch error: %s", source_name, err_txt)
            return {"source": source_name, "url": url, "karat_21": None, "ok": False, "error": err_txt}
    return _fetcher


fetch_empireofgold = _make_web_fetcher("empireofgold", EMPIRE_OF_GOLD_URL, allow_loose=True)
fetch_isagha = _make_web_fetcher("isagha", ISAGHA_URL, allow_loose=True)
_fetch_dahabzaman_general = _make_web_fetcher("dahabzaman", DAHABZAMAN_URL, allow_loose=True)


def _extract_dahabzaman_21k(html: str) -> float | None:
    """21K buy price from the price table, not the "Latest buy" figure of the history chart above it."""
    text = re.sub(r"\s+", " ", _normalize_digits(_strip_tags(html or "")))
    num = r"(\d{1,2},?\d{3}(?:\.\d{1,2})?)"
    for pattern in (
        r"\b21K Gold Prices(?:(?!\d\dK ).){0,80}?Buy " + num + r" ?LE Sell " + num + r" ?LE",
        r"Market Price(?:(?!\d\dK ).){0,40}?Buy Price " + num + r" ?LE Sell Price " + num + r" ?LE",
    ):
        m = re.search(pattern, text)
        if m:
            buy, sell = (float(x.replace(",", "")) for x in m.groups())
            if 0 <= buy - sell <= buy * 0.03:
                return round(buy, 2)
    # Since 23 Dec 2026 the table writes each price digit by digit: 21K gold 1 g 5 , 6 7 0 . 0 0 5 , 6 1 5 . 0 0
    digits = r"(\d(?: ?,? ?\d)*? ?\. ?\d ?\d)(?!\d)"
    rows: dict[int, tuple[float, float]] = {}
    for karat in (24, 21, 18):
        m = re.search(rf"\b{karat}K gold 1 g {digits} {digits}", text)
        if m:
            buy, sell = (float(re.sub(r"[ ,]", "", x)) for x in m.groups())
            rows[karat] = (buy, sell)
    return _checked_21k(rows) if 24 in rows else None


def fetch_dahabzaman(expected_21k: float | None = None) -> dict[str, Any]:
    try:
        html, hdrs = _fetch_html_with_meta(DAHABZAMAN_URL, timeout=15, retries=1)
        val = _extract_dahabzaman_21k(html)
        if val is not None and (not expected_21k or abs(val - expected_21k) / expected_21k <= GLOBAL_BAND_TOL):
            ts = _extract_page_updated_iso(html) or _extract_http_last_modified_iso(hdrs)
            logger.info("[dahabzaman] extracted 21K = %.2f from the price table", val)
            return {"source": "dahabzaman", "url": DAHABZAMAN_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
    except Exception as exc:
        logger.warning("[dahabzaman] table read error: %s", _fmt_exc(exc))
    return _fetch_dahabzaman_general(expected_21k)  # the page changed: read it the old way rather than lose the source


def fetch_bulliontradingcenter(expected_21k: float | None = None) -> dict[str, Any]:
    try:
        html, hdrs = _fetch_html_with_meta(BULLION_TRADING_CENTER_URL, timeout=15, retries=1)
        val, page_ts = _extract_btc_21k(html)
        if val is not None:
            ts = page_ts
            logger.info("[bulliontradingcenter] extracted 21K = %.2f from %s", val, BULLION_TRADING_CENTER_URL)
            return {"source": "bulliontradingcenter", "url": BULLION_TRADING_CENTER_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
        return {"source": "bulliontradingcenter", "url": BULLION_TRADING_CENTER_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[bulliontradingcenter] fetch error: %s", err_txt)
        return {"source": "bulliontradingcenter", "url": BULLION_TRADING_CENTER_URL, "karat_21": None, "ok": False, "error": err_txt}
fetch_dahabmasr = _make_web_fetcher("dahabmasr", DAHABMASR_URL, allow_loose=True)


def _extract_first_table_21k(html: str) -> tuple[float | None, str | None]:
    """Doaah and Insta Dahab, the first table: a row for each karat, what the shop pays and what it asks. And the time of its last update."""
    table = re.search(r"<table.*?</table>", html or "", re.S)
    when = re.search(r"<time[^>]*?datetime=[\"']?(20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)", html or "", re.I)
    rows: dict[int, tuple[float, float]] = {}
    for row in re.findall(r"<tr.*?</tr>", table[0], re.S) if table else []:
        name = re.search(r"عيار (24|21)(?!\d)", _normalize_digits(_strip_tags(row)))
        two = [float(x.replace(",", "")) for x in re.findall(r"\d,\d{3}(?:\.\d+)?", _normalize_digits(row))][:2]
        if name and len(two) == 2:
            rows.setdefault(int(name[1]), (two[0], two[1]))
    val = _checked_21k(rows)
    return val, datetime.fromisoformat(when[1] + when[2].replace("Z", "+00:00")).astimezone(timezone.utc).isoformat() if when and val is not None else None


def fetch_first_table(source: str, url: str) -> dict[str, Any]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "433/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            val, ts = _extract_first_table_21k(resp.read().decode("utf-8", errors="ignore"))
        if val is not None:
            logger.info("[%s] extracted 21K = %.2f (page time %s)", source, val, ts)
            return {"source": source, "url": url, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
        return {"source": source, "url": url, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[%s] fetch error: %s", source, err_txt)
        return {"source": source, "url": url, "karat_21": None, "ok": False, "error": err_txt}


def fetch_shared_page(source: str, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """A page that the gold-test bot reads too. A price older than its limit is not used. Where the page shows no time (Swiss Gold),
    the price counts from the run in which it changed, and not before it was seen to change, as in the gold-test bot."""
    import page_reader

    kind, url = SHARED_PAGES[source]
    quote = {"source": source, "url": url, "karat_21": None, "ok": False, "error": "21k_not_found"}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "433/1.0", "Accept-Language": "ar,en;q=0.5"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            got = page_reader.read_gold(kind, resp.read(6_000_000).decode("utf-8", "replace"))
        if not got:
            return quote
        now, val, at = datetime.now(timezone.utc), round(float(got["pay"]), 2), got["at"]
        if at is None:
            before = next((q for q in (previous or {}).get("debug_quotes") or [] if isinstance(q, dict) and q.get("source") == source), {})
            at = now if before.get("karat_21") else now - timedelta(hours=MAX_QUOTE_AGE_HOURS_BY_SOURCE[source] + 1)   # seen for the first time: it must move first
            if before.get("karat_21") == val:
                at = _parse_iso_utc(before.get("price_updated_at")) or at
        logger.info("[%s] extracted 21K = %.2f (page time %s)", source, val, at.isoformat())
        old = (now - at).total_seconds() > MAX_QUOTE_AGE_HOURS_BY_SOURCE[source] * 3600
        return {**quote, "karat_21": val, "price_updated_at": at.isoformat(), "ok": not old, "error": "too_old" if old else None}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[%s] fetch error: %s", source, err_txt)
        return {**quote, "error": err_txt}


def fetch_goldady(expected_21k: float | None = None) -> dict[str, Any]:
    try:
        html, hdrs = _fetch_html_with_meta(GOLDADY_URL, timeout=15, retries=1)
        val = _extract_goldbullion_21k_from_html(html, expected_21k=expected_21k)
        if val is None:
            text = _strip_tags(html)
            val = _extract_21k_from_text(text, expected_21k=expected_21k, allow_loose_fallback=True)
        if val is not None:
            ts = _extract_page_updated_iso(html) or _extract_http_last_modified_iso(hdrs)
            logger.info("[goldady] extracted 21K = %.2f from %s", val, GOLDADY_URL)
            return {"source": "goldady", "url": GOLDADY_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
        return {"source": "goldady", "url": GOLDADY_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[goldady] fetch error: %s", err_txt)
        return {"source": "goldady", "url": GOLDADY_URL, "karat_21": None, "ok": False, "error": err_txt}


def _extract_goldady_21k(text: str, now: datetime | None = None) -> tuple[float | None, str | None]:
    """21K buy price and "last update" time from Goldady's price strip; (None, None) while the strip is still empty."""
    flat = re.sub(r"\s+", " ", _normalize_digits(text or ""))
    num = r"(\d{1,2},?\d{3}(?: ?\.\d{1,2})?)"
    m = re.search(r"الذهب عيار 21 شراء " + num + r" ?ج\.م\.? بيع " + num, flat)
    if not m:
        return None, None
    buy, sell = (float(x.replace(",", "").replace(" ", "")) for x in m.groups())
    if not 0 <= buy - sell <= buy * 0.03:
        return None, None
    months = "يناير فبراير مارس أبريل مايو يونيو يوليو أغسطس سبتمبر أكتوبر نوفمبر ديسمبر".split()
    stamp = None
    t = re.search(r"آخر تحديث (\d{1,2}) (\S+?)[،,]? (\d{1,2}):(\d\d) ([صم])", flat)
    if t and t[2] in months:
        cairo = ZoneInfo("Africa/Cairo")
        now = now or datetime.now(timezone.utc)
        hour = int(t[3]) % 12 + (12 if t[5] == "م" else 0)
        try:
            at = datetime(now.astimezone(cairo).year, months.index(t[2]) + 1, int(t[1]), hour, int(t[4]), tzinfo=cairo)
            if at > now + timedelta(days=1):  # a December price read in January
                at = at.replace(year=at.year - 1)
            stamp = at.astimezone(timezone.utc).isoformat()
        except ValueError:
            pass
    return round(buy, 2), stamp


async def _fetch_goldady_strip() -> dict[str, Any] | None:
    """Goldady fills its price strip with a script some seconds after the page opens: wait for the 21K box."""
    if async_playwright is None:
        return None
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                # Cairo time, so that the "last update" time means the same everywhere
                context = await browser.new_context(viewport={"width": 1366, "height": 900}, timezone_id="Africa/Cairo", locale="ar-EG")
                page = await context.new_page()
                await page.goto(GOLDADY_URL, wait_until="domcontentloaded", timeout=24000)
                for _ in range(20):
                    val, ts = _extract_goldady_21k(await page.evaluate("() => document.body ? document.body.innerText : ''"))
                    if val is not None:
                        logger.info("[goldady:strip] extracted 21K = %.2f (page time %s)", val, ts)
                        return {"source": "goldady", "url": GOLDADY_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
                    await page.wait_for_timeout(1000)
                shown = await page.evaluate("() => document.body ? document.body.innerText : ''")
                logger.warning("[goldady] no 21K box after 20 s | page shows %r", " ".join(shown.split())[:300])
            finally:
                await browser.close()
    except Exception as exc:
        logger.warning("[goldady:strip] error: %s", _fmt_exc(exc))
    return None


async def _safe_goldady(older_way: Any) -> dict[str, Any]:
    try:
        got = await asyncio.wait_for(_fetch_goldady_strip(), timeout=50)
    except Exception as exc:
        logger.warning("[goldady:strip] error: %s", _fmt_exc(exc))
        got = None
    return got or await older_way()  # the strip changed: read it the older way rather than lose the source


async def _fetch_banner_site_playwright_fallback(
    source_name: str,
    url: str,
    expected_21k: float | None = None,
) -> dict[str, Any]:
    """Playwright fallback for sites displaying prices in a moving top banner / ticker / marquee."""
    if async_playwright is None:
        return {"source": source_name, "url": url, "karat_21": None, "ok": False, "error": "21k_not_found"}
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
            page.set_default_timeout(16000)
            await page.goto(url, wait_until="domcontentloaded", timeout=24000)
            await page.wait_for_timeout(2500)

            banner_txt = await page.evaluate(
                """() => {
                    const sels = [
                        'marquee',
                        '[class*="marquee"]',
                        '[class*="ticker"]',
                        '[class*="banner"]',
                        '[class*="slider"]',
                        '[class*="carousel"]',
                        'header',
                        'nav',
                    ];
                    const parts = [];
                    for (const sel of sels) {
                        for (const el of Array.from(document.querySelectorAll(sel)).slice(0, 8)) {
                            const t = (el.innerText || el.textContent || '').trim();
                            if (t) parts.push(t);
                        }
                    }
                    const bodyTxt = (document.body && document.body.innerText) ? document.body.innerText : '';
                    return parts.join(String.fromCharCode(10)) + String.fromCharCode(10) + bodyTxt;
                }"""
            )
            val = _extract_goldbullion_21k_from_html(
                "".join(f"<tr><td>{ln}</td></tr>" for ln in (banner_txt or "").splitlines()),
                expected_21k=expected_21k,
            )
            if val is None:
                val = _extract_21k_from_text(banner_txt or "", expected_21k=expected_21k, allow_loose_fallback=True)
            if val is not None:
                page_ts = _extract_page_updated_iso(banner_txt or "")
                logger.info("[%s:playwright_banner] extracted 21K = %.2f", source_name, val)
                return {"source": source_name, "url": url, "karat_21": val, "price_updated_at": page_ts, "ok": True, "error": None}
            return {"source": source_name, "url": url, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[%s:playwright_banner] error: %s", source_name, err_txt)
        return {"source": source_name, "url": url, "karat_21": None, "ok": False, "error": f"pw_err:{err_txt}"}
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass


def _why_no_price(title: str, text: str) -> str:
    """Name the reason when a page came back without a 21K price."""
    shown = " ".join(f"{title} {text}".split())
    if len(shown) < 3000 and re.search(
        r"just a moment|one moment|please wait|checking your browser|verify(ing)? (that )?you are (a )?human|not a robot|captcha|security check",
        shown, re.I,
    ):
        return "robot_check"
    if re.search(r"loading", shown, re.I):
        return "still_loading"
    if len(shown) < 200:
        return "empty_page"
    return "21k_not_found"


def _fetch_msagold_table() -> dict[str, Any] | None:
    """First method, the same as the gold-test bot: its price page, under our own name, 21K only if 24K and 18K fit it."""
    import page_reader

    url = "https://msagold.com/gold-price-today.html"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "433/1.0", "Accept-Language": "ar,en;q=0.5"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            page = resp.read(4_000_000).decode("utf-8", "replace")
        got = page_reader.read_site(page_reader.to_text(page))
        if got.get("gold"):
            ts = got["at"].isoformat() if got.get("at") else None
            logger.info("[msagold:table] extracted 21K = %.2f (page time %s)", got["gold"]["pay"], ts)
            return {"source": "msagold", "url": url, "karat_21": float(got["gold"]["pay"]), "price_updated_at": ts, "ok": True, "error": None}
        title = re.search(r"(?is)<title>(.*?)</title>", page)
        why = _why_no_price(title.group(1) if title else "", _strip_tags(page))
        logger.info("[msagold:table] no price: %s", why)
        return {"source": "msagold", "url": url, "karat_21": None, "ok": False, "error": why} if why == "robot_check" else None
    except Exception as exc:
        logger.info("[msagold:table] %s", _fmt_exc(exc))
        return None


def fetch_msagold(expected_21k: float | None = None) -> dict[str, Any]:
    first = _fetch_msagold_table()
    if first is not None:                    # a price, or its check for robots: that is the shop's answer to this machine
        return first
    try:
        html, hdrs = _fetch_html_with_meta(MSAGOLD_URL)
        text = _strip_tags(html)
        val = _extract_21k_from_text(text, expected_21k=expected_21k)
        if val is not None:
            ts = _extract_page_updated_iso(html) or _extract_http_last_modified_iso(hdrs)
            logger.info("[msagold] extracted 21K = %.2f from %s", val, MSAGOLD_URL)
            return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
        return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[msagold] fetch error: %s", err_txt)
        return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": err_txt}


async def _fetch_msagold_playwright_fallback(expected_21k: float | None = None) -> dict[str, Any]:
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
            page.set_default_timeout(15000)
            await page.goto(MSAGOLD_URL, wait_until="domcontentloaded", timeout=20000)
            try:
                await page.wait_for_selector("table tr", timeout=8000)
            except Exception:
                pass

            rows_text = await page.evaluate(
                """() => {
                    const rows = Array.from(document.querySelectorAll('table tr, [role="row"], .price-row, .gold-row'));
                    const tableLines = rows
                        .map(r => (r.innerText || '').split(String.fromCharCode(9)).join(' | ').trim())
                        .filter(Boolean);
                    const bodyTxt = (document.body && document.body.innerText) ? document.body.innerText : '';
                    return tableLines.join(String.fromCharCode(10)) + String.fromCharCode(10) + bodyTxt;
                }"""
            )
            val = _extract_21k_from_text(rows_text, expected_21k=expected_21k)
            if val is not None:
                page_ts = _extract_page_updated_iso(rows_text)
                logger.info("[msagold:playwright] extracted 21K = %.2f", val)
                return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": val, "price_updated_at": page_ts, "ok": True, "error": None}

            title = await page.title()
            why = _why_no_price(title, rows_text)
            logger.warning("[msagold] no price: %s | title=%r | page shows %r", why, title[:80], " ".join(rows_text.split())[:180])
            return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": why}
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





def _has_karat_keyword(text: str) -> bool:
    if not text:
        return False
    norm = _normalize_digits(text).lower()
    return any(k in norm for k in ("21k", "21 k", "عيار 21", "عيار21", "21", "24k", "عيار 24", "البيع", "الشراء"))


def _prepare_ocr_variant(img: Image.Image, mode: str) -> Image.Image:
    w, h = img.size
    if mode == "clean":
        g = img.convert("L")
        if max(w, h) < 1500:
            g = g.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
        return ImageEnhance.Contrast(ImageOps.autocontrast(g)).enhance(1.65)
    if mode == "binarized":
        g = img.convert("L")
        if max(w, h) < 1500:
            g = g.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
        g = ImageOps.autocontrast(g)
        return g.point(lambda x: 255 if x > 165 else 0, mode="1").convert("L")
    if mode == "inverted":
        g = img.convert("L")
        if max(w, h) < 1500:
            g = g.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
        return ImageOps.autocontrast(ImageOps.invert(g))
    return img.convert("L")



COLLECTOR_GRID_W = 10
COLLECTOR_GRID_H = 14
COLLECTOR_WIDE = 900
COLLECTOR_SHAPES_BLACK: tuple[tuple[str, float, str], ...] = (
    ("0", 0.655, "00378973001489999951289954898369960049967994002898898300189999820017998982001799898200189979940028986996004995289943898314898899510036997400"),
    ("1", 0.628, "0002897100125899820069999982009987998200662289820000028982000002898200000289820000028982000002898200133589953238899999883899999998"),
    ("2", 0.695, "00478883001499999941289844898249930049942651003994010000598300000289710000279930000389830000389830000389973222289999888877999999997"),
    ("3", 0.674, "01478874101699889962499633699448710028951210003894000046896200028998200001689962000000389644200007999961001898699522699627998899720157898510"),
    ("4", 0.748, "00000588200000489830000179983000049998300018879830017952883004981288301795028830598103993089988899969999999999354557997300000399300000028820"),
    ("5", 0.688, "17999999612899999961289622221028930000003894222000499999984159998899833664125997000000189822100017988861002797799633699537998899520168998510"),
    ("6", 0.694, "00268974100389999951179853798349950016736983000000898356641099999999619998758995898300189879810008995994001898289832599603898889620037998510"),
    ("7", 0.721, "89999999978999999999222222599700000058940000017972000004993000001797100000489410000189810000049940000017981000003994000001797200000299300000"),
    ("8", 0.681, "00589984101599879961389621599339930029952894003993169866896101899999201599889951698500299699600007998972000798599622699727998899630158998510"),
    ("9", 0.699, "01689862002699889830699524897299610049949960001896997200399759974689982799999999005765289700000028965630004994798424897237987898300268986200"),
)


def _karats_agree(g21: float, other_val: float, karat: int) -> bool:
    if karat <= 0 or g21 <= 0 or other_val <= 0:
        return True
    return abs((other_val * 21.0 / karat) / g21 - 1.0) <= 0.03


def _collector_blobs(mask: bytearray, width: int, height: int) -> list[list[Any]]:
    seen = bytearray(mask)
    out: list[list[Any]] = []
    n_pix = len(seen)
    for start in range(n_pix):
        if not seen[start]:
            continue
        seen[start] = 0
        stack = [start]
        dots: list[int] = []
        while stack:
            p = stack.pop()
            dots.append(p)
            x = p % width
            for q in (p - width, p + width, p - 1 if x else -1, p + 1 if x < width - 1 else -1):
                if 0 <= q < n_pix and seen[q]:
                    seen[q] = 0
                    stack.append(q)
        if 6 <= len(dots) <= 4500:
            xs = [p % width for p in dots]
            ys = [p // width for p in dots]
            out.append([min(xs), min(ys), max(xs) + 1, max(ys) + 1, dots])
    return out


def _collector_shape(blob: list[Any], width: int) -> list[int]:
    x0, y0, x1, y1, dots = blob
    w = max(1, x1 - x0)
    h = max(1, y1 - y0)
    full = {(p % width - x0, p // width - y0): 1 for p in dots}
    out: list[int] = []
    for gy in range(COLLECTOR_GRID_H):
        for gx in range(COLLECTOR_GRID_W):
            hit = 0
            for sy in range(3):
                for sx in range(3):
                    px = int((gx + (sx + 0.5) / 3.0) * w / COLLECTOR_GRID_W)
                    py = int((gy + (sy + 0.5) / 3.0) * h / COLLECTOR_GRID_H)
                    hit += full.get((px, py), 0)
            out.append(hit)
    return out


def _collector_digit(blob: list[Any], width: int) -> str:
    s = _collector_shape(blob, width)
    wide = (blob[2] - blob[0]) / max(1, (blob[3] - blob[1]))
    near: dict[str, float] = {}
    for d, ratio, saved in COLLECTOR_SHAPES_BLACK:
        far = sum(abs(a - int(b)) for a, b in zip(s, saved)) / (9.0 * len(s)) + abs(wide - ratio) * 0.5
        near[d] = min(far, near.get(d, 9.0))
    ranked = sorted((v, k) for k, v in near.items())
    if len(ranked) < 2:
        return "?"
    (best, d), (second, _) = ranked[0], ranked[1]
    return d if best < 0.24 and (second - best) > 0.012 else "?"


# ---- picture memory: every picture of a channel is read once, by its post number. It is saved in prices.json (which is
# locked), as {"channel/123": {...}}: v+at = its price and the time of its post, none = surely no price, weak = the quick
# reader found nothing, n and w = how often the full and the quick reader started.
PICTURES: dict[str, dict[str, Any]] = {}
HELD: dict[str, dict[str, Any]] = {}      # a remembered price behind newer pictures; used only if nothing better is found
PICTURE_TRIES = 3
_picture_lock = threading.Lock()
_picture_notes = threading.local()        # numbers seen in the picture that this thread reads, and whether a reading was cut


def _picture_key(entity: Any, msg_id: Any) -> str:
    return f"{str(entity).rstrip('/').split('/')[-1].lstrip('@').lower()}/{int(msg_id)}"


def _picture(key: str) -> dict[str, Any]:
    with _picture_lock:
        return dict(PICTURES.get(key) or {})


def _picture_empty(key: str) -> bool:
    known = _picture(key)
    return "v" not in known and bool(known.get("none") or known.get("n", 0) >= PICTURE_TRIES)


def _picture_skip_quick(key: str) -> bool:
    known = _picture(key)
    return bool(known.get("weak") or known.get("w", 0) >= PICTURE_TRIES or _picture_empty(key))


def _note_text(txt: str) -> None:
    seen = getattr(_picture_notes, "seen", None)
    if seen is not None:
        for num in re.findall(r"\d[\d,.٬]*\d", _normalize_digits(txt or "")):
            _note_number(_clean_num(num))


def _note_number(val: float | None) -> None:
    seen = getattr(_picture_notes, "seen", None)
    if seen is not None and val is not None and 2500.0 <= val <= 15000.0:
        seen.append(float(val))


def _note_cut() -> None:
    _picture_notes.cut = True


def _table_21k(seen: list[float]) -> float | None:
    """The highest 21K among the numbers that has its own 24K and 18K beside it, all three fitting each other."""
    near = lambda want: any(abs(n / want - 1.0) <= 0.003 for n in seen)
    return max((n for n in seen if near(n * 24 / 21) and near(n * 18 / 21)), default=None)


def _read_and_remember(key: str, at: str | None, quick: bool, reader: Any, *args: Any, **kwargs: Any) -> Any:
    """Runs a picture reader in this thread and remembers what it found. Works too when nobody waits for it any more."""
    count = "w" if quick else "n"
    with _picture_lock:
        known = PICTURES.setdefault(key, {})
        known[count] = known.get(count, 0) + 1
    _picture_notes.seen, _picture_notes.cut = [], False
    try:
        got = reader(*args, **kwargs)
        val = got.get("val") if isinstance(got, dict) else got
        table = _table_21k(_picture_notes.seen)
        with _picture_lock:
            if val is not None:
                if at and table is not None and abs(float(val) - table) <= 1.0:
                    PICTURES[key] = {"v": round(float(val), 2), "at": at}
                else:                                  # a price that is not proven: used now, read again next time
                    known[count] = 0
            elif table is None and not _picture_notes.cut:
                known["weak" if quick else "none"] = True
        return got
    finally:
        _picture_notes.seen = None


def _load_pictures(previous: Any) -> None:
    saved = previous.get("picture_memory") if isinstance(previous, dict) else None
    with _picture_lock:
        PICTURES.clear()
        HELD.clear()
        if isinstance(saved, dict):
            PICTURES.update({str(k): dict(v) for k, v in saved.items() if isinstance(v, dict) and re.fullmatch(r"[^/]+/\d+", str(k))})


def _saved_pictures(keep: int = 60) -> dict[str, dict[str, Any]]:
    """The newest pictures of each channel."""
    with _picture_lock:
        by_channel: dict[str, list[str]] = {}
        for key in PICTURES:
            by_channel.setdefault(key.split("/")[0], []).append(key)
        return {k: dict(PICTURES[k]) for keys in by_channel.values() for k in sorted(keys, key=lambda k: -int(k.split("/")[1]))[:keep]}


def _post_state(entity: str, post: dict[str, Any]) -> tuple[list[str], dict[str, Any] | None, bool]:
    """(keys of the post's pictures, a remembered price, all surely empty). An album has one number for each picture."""
    first = int(str(post.get("post_id") or "0").split("/")[-1] or 0)
    keys = [_picture_key(entity, first + i) for i in range(len(post.get("photo_urls") or []))]
    priced = next((known for key in keys if "v" in (known := _picture(key))), None)
    return keys, priced, all(_picture_empty(key) for key in keys)


def _remembered_quote(cfg: Any, known: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": cfg.name,
        "url": cfg.url,
        "tg_channel": cfg.entity,
        "karat_21": known["v"],
        "tg_extract_origin": "remembered_picture",
        "tg_price_side": "single_pay" if cfg.name == "mahmoud_tawfik_elsaigh_telegram" else "higher_of_pair",
        "price_updated_at": known.get("at"),
        "ok": True,
        "error": None,
    }


def _collector_grid_ocr(img_path: Path, expected_21k: float | None = None) -> float | None:
    """Collector.py-inspired connected-component digit matcher for clean table cards."""
    try:
        img = Image.open(img_path).convert("RGB")
        if img.width <= 0 or img.height <= 0:
            return None
        ratio = img.width / img.height
        if not (0.35 < ratio < 2.8):
            return None
        new_h = max(1, round(img.height * COLLECTOR_WIDE / img.width))
        img = img.resize((COLLECTOR_WIDE, new_h), Image.Resampling.LANCZOS)
        w, h = img.size
        raw = img.tobytes()
        px = list(zip(raw[::3], raw[1::3], raw[2::3]))

        candidates: list[float] = []
        for dark in (125, 100, 150, 80, 170):
            mask = bytearray(1 if (r < dark and g < dark and b < dark) else 0 for r, g, b in px)
            all_blobs = _collector_blobs(mask, w, h)
            tall = [b for b in all_blobs if 0.014 * w < (b[3] - b[1]) < 0.085 * w and (b[2] - b[0]) < (b[3] - b[1])]
            if not tall:
                continue
            lines: list[tuple[float, list[list[Any]]]] = []
            for b in sorted(tall, key=lambda bl: (bl[1] + bl[3]) / 2.0):
                mid = (b[1] + b[3]) / 2.0
                if lines and abs(mid - lines[-1][0]) < (b[3] - b[1]) * 0.35:
                    lines[-1][1].append(b)
                else:
                    lines.append((mid, [b]))
            for _, line in lines:
                line.sort(key=lambda bl: bl[0])
                digits_txt = ""
                last = None
                for b in line:
                    bh = b[3] - b[1]
                    if last is not None:
                        gap = b[0] - last[2]
                        if gap > bh * 0.55:
                            val = _clean_num(digits_txt)
                            _note_number(val)
                            if val is not None:
                                mapped, _ = _match_karat_to_expected(val, expected_21k, tol=GLOBAL_BAND_TOL)
                                if mapped is not None:
                                    candidates.append(mapped)
                            digits_txt = ""
                    digits_txt += _collector_digit(b, w)
                    last = b
                val = _clean_num(digits_txt)
                _note_number(val)
                if val is not None:
                    mapped, _ = _match_karat_to_expected(val, expected_21k, tol=GLOBAL_BAND_TOL)
                    if mapped is not None:
                        candidates.append(mapped)
        if candidates:
            return statistics.median(candidates)
        return None
    except Exception:
        return None


def _fetch_tg_preview_photos(entity: str, limit: int = 7) -> list[tuple[str, str, str | None]]:
    """(key, address, time) of recent pictures on t.me/s/<entity>, newest first, without those the quick reader knows."""
    try:
        html_txt = _fetch_html(f"https://t.me/s/{entity}", timeout=10, retries=0)
        out: list[tuple[str, str, str | None]] = []
        for post in _parse_tg_preview_posts(html_txt)[:25]:
            if not post.get("photo_urls"):
                continue
            keys, remembered, _ = _post_state(entity, post)
            if remembered:                               # older ones cannot be better; the full reader goes on from here
                break
            for key, url in zip(keys, post["photo_urls"]):
                if not _picture_skip_quick(key):
                    out.append((key, url, post.get("dt_iso")))
                    if len(out) >= limit:
                        return out
        return out
    except Exception:
        return []


def _smart_ocr_photo(img_path: Path, expected_21k: float | None = None, channel_name: str = "") -> dict[str, Any]:
    """Lean multi-band OCR engine: fast eng pass first, eng+ara only when needed, with miss diagnostics."""
    try:
        base = Image.open(img_path)
        w, h = base.size
        if w < 10 or h < 10:
            return {"text": "", "val": None, "origin": None, "band": None}

        if channel_name == "younan_telegram":
            bands = [
                ("mid_35_75", 0.35, 0.75),
                ("mid_18_65", 0.18, 0.65),
                ("top_0_45", 0.0, 0.45),
            ]
        elif channel_name == "mahmoud_tawfik_elsaigh_telegram":
            bands = [
                ("mid_25_85", 0.25, 0.85),
                ("top_0_55", 0.0, 0.55),
                ("full", 0.0, 1.0),
            ]
        elif channel_name == "omar_reda_telegram":
            bands = [
                ("top_0_42", 0.0, 0.42),
                ("mid_35_75", 0.35, 0.75),
            ]
        else:
            bands = [
                ("top_0_45", 0.0, 0.45),
                ("full", 0.0, 1.0),
            ]

        sample_snippet = ""
        for band_name, y0_r, y1_r in bands:
            y0 = max(0, int(h * y0_r))
            y1 = max(y0 + 1, int(h * y1_r))
            crop = base.crop((0, y0, w, y1))

            for mode in ("clean", "inverted"):
                proc = _prepare_ocr_variant(crop, mode)
                for lang in ("eng", "eng+ara"):
                    try:
                        txt = pytesseract.image_to_string(proc, config=f"--psm 6 -l {lang}", timeout=OCR_TIMEOUT)
                    except Exception:
                        _note_cut()
                        continue
                    if not txt:
                        continue
                    _note_text(txt)
                    compact = " ".join(txt.split())
                    if not sample_snippet and compact:
                        sample_snippet = compact[:120]

                    val = _extract_21k_from_text(txt, expected_21k=expected_21k, allow_loose_fallback=True)
                    if val is not None:
                        return {
                            "text": txt,
                            "val": val,
                            "origin": f"smart_ocr:{band_name}:{mode}:{lang}",
                            "band": band_name,
                        }

        logger.info(
            "[%s:smart_ocr_miss] file=%s size=%dx%d sample=%r",
            channel_name or "tg",
            img_path.name,
            w,
            h,
            sample_snippet,
        )
        return {"text": sample_snippet, "val": None, "origin": None, "band": None}
    except Exception as exc:
        _note_cut()
        logger.info("[%s:smart_ocr_err] %s", channel_name or "tg", _fmt_exc(exc))
        return {"text": "", "val": None, "origin": None, "band": None}


def _ocr_karat_mid_crop_fast(img_path: Path, expected_21k: float | None = None) -> str:
    """Fast OCR on mid-band crop (18%-65% height) where Younan karat tables live."""
    try:
        img = Image.open(img_path).convert("L")
        w, h = img.size
        y0 = max(0, int(h * 0.18))
        y1 = max(y0 + 1, int(h * 0.65))
        img = img.crop((0, y0, w, y1))
        cw, ch = img.size
        if max(cw, ch) < 1400:
            img = img.resize((cw * 2, ch * 2), Image.Resampling.LANCZOS)
        img = ImageEnhance.Contrast(ImageOps.autocontrast(img)).enhance(1.6)
        return pytesseract.image_to_string(img, config="--psm 6 -l eng", timeout=OCR_TIMEOUT)
    except Exception:
        return ""

def _ocr_karat_crop_fast(img_path: Path, expected_21k: float | None = None) -> str:
    """Fast OCR on top 38% crop where 24K/21K/18K tables live in Egyptian shop graphics."""
    try:
        img = Image.open(img_path).convert("L")
        w, h = img.size
        crop_h = max(1, int(h * 0.38))
        img = img.crop((0, 0, w, crop_h))
        cw, ch = img.size
        if max(cw, ch) < 1400:
            img = img.resize((cw * 2, ch * 2), Image.Resampling.LANCZOS)
        img = ImageEnhance.Contrast(ImageOps.autocontrast(img)).enhance(1.6)
        txt = pytesseract.image_to_string(img, config="--psm 6 -l eng", timeout=OCR_TIMEOUT)
        if _extract_21k_from_text(txt, expected_21k=expected_21k, allow_loose_fallback=True) is not None:
            return txt
        return txt
    except Exception:
        return ""

def _ocr_table_fast(img_path: Path, expected_21k: float | None = None) -> str:
    try:
        img = Image.open(img_path).convert("L")
        w, h = img.size
        if max(w, h) < 1600:
            img = img.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
        img = ImageEnhance.Contrast(ImageOps.autocontrast(img)).enhance(1.6)

        for lang in ("eng+ara", "eng"):
            try:
                txt = pytesseract.image_to_string(img, config=f"--psm 6 -l {lang}", timeout=OCR_TIMEOUT)
                if _extract_21k_from_text(txt, expected_21k=expected_21k) is not None:
                    return txt
            except Exception:
                continue
        return ""
    except Exception:
        return ""


def _extract_gold_era_21k(text: str) -> float | None:
    """21K buy price from its own row, "Local Gold 21 <buy> <sell>"; None while the table is still loading."""
    flat = re.sub(r"\s+", " ", _normalize_digits(text or ""))
    num = r"(\d{1,2},?\d{3}(?:\.\d{1,2})?)"
    m = re.search(r"Local Gold 21K? (?:EGP )?" + num + r" (?:EGP )?" + num, flat, re.I)
    if m:
        buy, sell = (float(x.replace(",", "")) for x in m.groups())
        if 0 <= buy - sell <= buy * 0.03:
            return round(buy, 2)
    return None


def _fetch_gold_era_chrome() -> dict[str, Any] | None:
    """First method, the same as the gold-test bot: Chrome opens the page, runs its scripts and hands over the result."""
    chrome = next(filter(None, map(shutil.which, ("google-chrome", "chrome", "chromium", "chromium-browser"))), None)
    if not chrome:
        logger.info("[gold_era:chrome] no Chrome on this computer")
        return None
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            done = subprocess.run(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
                 f"--user-data-dir={profile}", "--user-agent=433/1.0",
                 "--lang=ar", "--blink-settings=imagesEnabled=false", "--virtual-time-budget=12000",
                 "--timeout=20000", "--dump-dom", GOLD_ERA_URL],
                capture_output=True, timeout=40,
            )
    except Exception as exc:
        logger.info("[gold_era:chrome] %s", _fmt_exc(exc))
        return None
    text = _strip_tags(done.stdout.decode("utf-8", "replace"))
    val = _extract_gold_era_21k(text)
    if val is None:
        logger.info("[gold_era:chrome] no 21K row (%s): trying the older method", _why_no_price("", text))
        return None
    t = re.search(r"Last update time: ?(20\d\d)-(\d\d)-(\d\d) (\d{1,2}):(\d\d) ([AP])M", text)
    ts = _cairo_iso(t[1], int(t[2]), t[3], int(t[4]) % 12 + (12 if t[6] == "P" else 0), t[5]) if t else None
    logger.info("[gold_era:chrome] extracted 21K = %.2f (page time %s)", val, ts)
    return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}


async def _fetch_gold_era_async(expected_21k: float | None = None) -> dict[str, Any]:
    # Fast HTTP pass first: only the 21K row of the price table counts
    try:
        html_txt, hdrs = await asyncio.to_thread(_fetch_html_with_meta, GOLD_ERA_URL, 8, 0)
        val = _extract_gold_era_21k(_strip_tags(html_txt))
        if val is not None:
            ts = _extract_page_updated_iso(html_txt) or _extract_http_last_modified_iso(hdrs)
            logger.info("[gold_era:http] extracted 21K = %.2f from the price table", val)
            return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": val, "price_updated_at": ts, "ok": True, "error": None}
    except Exception:
        pass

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
            page.set_default_timeout(12000)

            navigated = False
            for nav_url in (GOLD_ERA_URL, "https://gold-era.eg/"):
                for wait_mode in ("commit", "domcontentloaded"):
                    try:
                        await page.goto(nav_url, wait_until=wait_mode, timeout=12000)
                        navigated = True
                        break
                    except Exception:
                        continue
                if navigated:
                    break
            if not navigated:
                return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": "goto_timeout"}
            try:
                await page.wait_for_selector("table, [class*='price'], [class*='gold'], main", timeout=5000)
            except Exception:
                pass

            # The page fills its table with a script: wait for the 21K row, up to 20 seconds.
            # Still empty after 10 seconds: open the page again, once.
            for second in range(20):
                if second == 10:
                    logger.info("[gold_era] table still empty after 10 s: reloading once")
                    try:
                        await page.reload(wait_until="domcontentloaded", timeout=12000)
                    except Exception as exc:
                        logger.info("[gold_era] reload: %s", _fmt_exc(exc))
                try:
                    shown = await page.locator("body").inner_text()
                except Exception:
                    shown = ""
                val = _extract_gold_era_21k(shown)
                if val is not None:
                    logger.info("[gold_era:table] extracted 21K = %.2f", val)
                    return {
                        "source": "gold_era",
                        "url": GOLD_ERA_URL,
                        "karat_21": val,
                        "price_updated_at": _extract_page_updated_iso(shown),
                        "ok": True,
                        "error": None,
                    }
                await page.wait_for_timeout(1000)

            # The table changed or never came: the older way of reading
            last_snippet = ""
            for _ in range(3):
                chunks: list[str] = []
                try:
                    for sel in ("table", "[class*='price']", "main", "body"):
                        loc = page.locator(sel)
                        cnt = await loc.count()
                        for i in range(min(cnt, 4)):
                            t_txt = await loc.nth(i).inner_text()
                            if t_txt:
                                chunks.append(t_txt)
                except Exception:
                    pass
                combined = "\n".join(chunks)
                if combined:
                    last_snippet = " ".join(combined.split())[:180]
                val = _extract_goldbullion_21k_from_html(
                    "".join(f"<tr><td>{ln}</td></tr>" for ln in combined.splitlines()),
                    expected_21k=expected_21k,
                )
                if val is None:
                    val = _extract_21k_from_text(combined, expected_21k=expected_21k, allow_loose_fallback=True)
                if val is not None:
                    page_ts = _extract_page_updated_iso(combined)
                    logger.info("[gold_era:locator] extracted 21K = %.2f", val)
                    return {
                        "source": "gold_era",
                        "url": GOLD_ERA_URL,
                        "karat_21": val,
                        "price_updated_at": page_ts,
                        "ok": True,
                        "error": None,
                    }
                await page.wait_for_timeout(1000)

            SHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
            main_loc = page.locator("main")
            if await main_loc.count() > 0:
                await main_loc.first.screenshot(path=str(SHOT_PATH))
            else:
                await page.screenshot(path=str(SHOT_PATH), full_page=True)

        def _ocr_gold_era_img(path: Path) -> float | None:
            try:
                base = Image.open(path).convert("L")
                w, h = base.size
                if w < 10 or h < 10:
                    return None
                crops = [base]
                if h > w * 1.2:
                    crops.append(base.crop((0, 0, w, max(1, int(h * 0.55)))))
                for crop in crops:
                    cw, ch = crop.size
                    up = crop.resize((cw * 2, ch * 2), Image.Resampling.LANCZOS) if max(cw, ch) < 1800 else crop
                    variants = [
                        ImageEnhance.Contrast(ImageOps.autocontrast(up)).enhance(1.8),
                        ImageOps.autocontrast(ImageOps.invert(up)),
                    ]
                    for v_img in variants:
                        for psm in (6, 4, 11):
                            try:
                                txt = pytesseract.image_to_string(v_img, config=f"--psm {psm} -l eng", timeout=5)
                            except Exception:
                                continue
                            val = _extract_21k_from_text(txt, expected_21k=expected_21k, allow_loose_fallback=True)
                            if val is not None:
                                return val
                return None
            except Exception:
                return None

        val = await asyncio.to_thread(_ocr_gold_era_img, SHOT_PATH)
        if val is not None:
            page_ts = _extract_page_updated_iso(last_snippet)
            logger.info("[gold_era:table_ocr] extracted 21K = %.2f", val)
            return {
                "source": "gold_era",
                "url": GOLD_ERA_URL,
                "karat_21": val,
                "price_updated_at": page_ts,
                "ok": True,
                "error": None,
            }

        why = _why_no_price("", last_snippet)
        logger.warning("[gold_era] no price: %s | page shows %r", why, last_snippet)
        return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": why}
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


# GitHub gives every run another machine. Some of them are not served by these two shops, whatever the way of reading.
# Then the last price that was really read stands in, with its own time, for this long.
HOLD_LAST_PRICE = {"msagold": 3.0, "gold_era": 3.0}            # hours


def _last_real_price(source: str, previous: dict[str, Any] | None) -> dict[str, Any] | None:
    """The price of this shop from the run before, if it was really read less than HOLD_LAST_PRICE hours ago."""
    if source not in HOLD_LAST_PRICE or not isinstance(previous, dict):
        return None
    for q in previous.get("debug_quotes") or []:
        if isinstance(q, dict) and q.get("source") == source and q.get("ok") and isinstance(q.get("karat_21"), (int, float)):
            read = _parse_iso_utc(q.get("held_since") or previous.get("updated_at"))
            if read is None or not 0 <= (datetime.now(timezone.utc) - read).total_seconds() <= HOLD_LAST_PRICE[source] * 3600:
                return None
            return {
                "source": source, "url": q.get("url"), "karat_21": float(q["karat_21"]), "price_updated_at": q.get("price_updated_at"),
                "held_since": read.isoformat(), "tg_extract_origin": "last_real_price", "ok": True, "error": None,
            }
    return None


def _fetch_public_group(cfg: TelegramSourceConfig, last: float | None) -> dict[str, Any]:
    """The newest price in a public Telegram group, read as anyone can see it, without the Telegram key."""
    import short_posts
    group = PUBLIC_GROUPS[cfg.name]
    price, GROUP_TOP[group] = short_posts.group_price(
        lambda url: _fetch_html_with_meta(url, timeout=8, retries=0)[0], group, last, datetime.now(timezone.utc), GROUP_TOP.get(group, 0),
        timedelta(hours=MAX_QUOTE_AGE_HOURS_BY_SOURCE[cfg.name]))
    val = round(max(price["k"][21]), 2) if price else None
    logger.info("[%s:group] %s", cfg.name, "21K = %.2f (post of %s)" % (val, price["at"].isoformat()) if price else "no price post")
    return {"source": cfg.name, "url": cfg.url, "tg_channel": cfg.entity, "karat_21": val, "tg_extract_origin": "public_group_post",
            "tg_price_side": "higher_of_pair", "price_updated_at": price["at"].isoformat() if price else None,
            "ok": bool(price), "error": None if price else "no_price_post"}


def _msagold_from_group(expected_21k: float | None, previous: dict[str, Any] | None) -> dict[str, Any] | None:
    """MSA Gold's price from the public Telegram group of its owner, when msagold.com could not be read (short_posts.py)."""
    import short_posts
    last = expected_21k or ((previous or {}).get("prices") or {}).get("21")
    try:
        price, _ = short_posts.group_price(lambda url: _fetch_html_with_meta(url, timeout=12, retries=0)[0], "alghayati", last, datetime.now(timezone.utc),
                                           GROUP_TOP.get("alghayati", 0), short_posts.BACKUP)
    except Exception as exc:
        logger.info("[msagold:group] %s", _fmt_exc(exc))
        return None
    logger.info("[msagold:group] %s", "21K = %.2f" % max(price["k"][21]) if price else "no new price")
    return price and {
        "source": "msagold", "url": "https://t.me/Amr_ALGhayati", "karat_21": max(price["k"][21]), "price_updated_at": price["at"].isoformat(),
        "tg_extract_origin": "owner_telegram_group", "ok": True, "error": None,
    }


async def _fetch_web_sources_isolated(expected_21k: float | None = None, previous: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    async def _safe_bullion() -> dict[str, Any]:
        # Timed runs leave Gold Bullion out: its terms ask for permission before a bot collects its data.
        if "goldbullioneg" in os.getenv("SKIP_SOURCES", "").replace(" ", "").split(","):
            return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": "skipped"}
        try:
            return await asyncio.wait_for(asyncio.to_thread(fetch_goldbullioneg, expected_21k), timeout=30)
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_msa() -> dict[str, Any]:
        res = await _msa_website()
        if res.get("ok"):
            return res
        try:
            return await asyncio.wait_for(asyncio.to_thread(_msagold_from_group, expected_21k, previous), timeout=40) or res
        except Exception as exc:
            logger.info("[msagold:group] %s", _fmt_exc(exc))
            return res

    async def _msa_website() -> dict[str, Any]:
        try:
            res = await asyncio.wait_for(asyncio.to_thread(fetch_msagold, expected_21k), timeout=25)
            if res.get("ok"):
                return res
            if res.get("error") == "21k_not_found":
                return await asyncio.wait_for(_fetch_msagold_playwright_fallback(expected_21k), timeout=25)
            return res
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_era() -> dict[str, Any]:
        try:
            got = await asyncio.to_thread(_fetch_gold_era_chrome)
            if got:
                return got
            if _last_real_price("gold_era", previous):   # 40 more seconds never helped on such a machine
                return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": "still_loading"}
            return await asyncio.wait_for(_fetch_gold_era_async(expected_21k), timeout=75)
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_btc() -> dict[str, Any]:
        # only the table row counts: the general reader took the 24K price here
        try:
            return await asyncio.wait_for(asyncio.to_thread(fetch_bulliontradingcenter, expected_21k), timeout=35)
        except Exception as exc:
            return {"source": "bulliontradingcenter", "url": BULLION_TRADING_CENTER_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{_fmt_exc(exc)}"}

    async def _safe_golden_circle() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(asyncio.to_thread(fetch_golden_circle, expected_21k), timeout=25)
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "golden_circle", "url": GOLDEN_CIRCLE_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_edahab() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(asyncio.to_thread(fetch_edahab, expected_21k), timeout=25)
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "edahab", "url": EDAHAB_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_nagmadin() -> dict[str, Any]:
        try:
            res = await asyncio.wait_for(asyncio.to_thread(fetch_nagmadin, expected_21k), timeout=25)
            if res.get("ok"):
                return res
            return await asyncio.wait_for(_fetch_nagmadin_playwright_fallback(expected_21k), timeout=55)
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "nagmadin", "url": NAGMADIN_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_elgallagold() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(asyncio.to_thread(fetch_elgallagold, expected_21k), timeout=25)
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "elgallagold", "url": ELGALLA_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_web_with_pw(source_name: str, url: str, fetcher) -> dict[str, Any]:
        try:
            res = await asyncio.wait_for(asyncio.to_thread(fetcher, expected_21k), timeout=25)
            if res.get("ok"):
                return res
            return await asyncio.wait_for(
                _fetch_banner_site_playwright_fallback(source_name, url, expected_21k),
                timeout=30,
            )
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": source_name, "url": url, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    gathered = await asyncio.gather(
        _safe_bullion(),
        _safe_msa(),
        _safe_era(),
        _safe_golden_circle(),
        _safe_edahab(),
        _safe_nagmadin(),
        _safe_elgallagold(),
        _safe_web_with_pw("empireofgold", EMPIRE_OF_GOLD_URL, fetch_empireofgold),
        _safe_web_with_pw("isagha", ISAGHA_URL, fetch_isagha),
        _safe_web_with_pw("dahabzaman", DAHABZAMAN_URL, fetch_dahabzaman),
        _safe_btc(),
        _safe_web_with_pw("dahabmasr", DAHABMASR_URL, fetch_dahabmasr),
        _safe_goldady(lambda: _safe_web_with_pw("goldady", GOLDADY_URL, fetch_goldady)),
        asyncio.wait_for(asyncio.to_thread(fetch_first_table, "doaah", DOAAH_URL), timeout=25),
        asyncio.wait_for(asyncio.to_thread(fetch_first_table, "instadahab", INSTADAHAB_URL), timeout=25),
        *(asyncio.wait_for(asyncio.to_thread(fetch_shared_page, name, previous), timeout=25) for name in SHARED_PAGES),
        return_exceptions=True,
    )
    defaults = [
        ("goldbullioneg", GOLDBULLION_URL),
        ("msagold", MSAGOLD_URL),
        ("gold_era", GOLD_ERA_URL),
        ("golden_circle", GOLDEN_CIRCLE_URL),
        ("edahab", EDAHAB_URL),
        ("nagmadin", NAGMADIN_URL),
        ("elgallagold", ELGALLA_URL),
        ("empireofgold", EMPIRE_OF_GOLD_URL),
        ("isagha", ISAGHA_URL),
        ("dahabzaman", DAHABZAMAN_URL),
        ("bulliontradingcenter", BULLION_TRADING_CENTER_URL),
        ("dahabmasr", DAHABMASR_URL),
        ("goldady", GOLDADY_URL),
        ("doaah", DOAAH_URL),
        ("instadahab", INSTADAHAB_URL),
        *((name, url) for name, (_, url) in SHARED_PAGES.items()),
    ]
    out: list[dict[str, Any]] = []
    for (name, url), item in zip(defaults, gathered):
        if isinstance(item, dict):
            out.append(item)
        else:
            out.append({"source": name, "url": url, "karat_21": None, "ok": False, "error": str(item)})
    return out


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
    expected_21k: float | None = None,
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
            if cfg.name == "redalazurde_telegram":
                val, origin = _extract_reda_21k(txt, expected_21k)
            elif cfg.name == "elamana_telegram":
                val, origin = _extract_elamana_21k(txt)
            elif cfg.name == "elmanahri_telegram":
                val, origin = _extract_elmanahri_21k_from_text(txt, expected_21k=expected_21k)
            else:
                val, origin = _extract_tg_value_with_origin(
                    txt,
                    "direct_21k_text",
                    expected_21k=expected_21k,
                    allow_loose_fallback=False,
                )
            if val is not None and origin is not None:
                sig_score = _message_score(txt, val)
                msg_id = int(getattr(msg, "id", 0) or 0)
                recency_bonus = max(0.0, 25.0 - (idx * 0.4))
                total_score = sig_score * 2.5 + recency_bonus
                candidates.append((total_score, msg_id, val, origin, _extract_msg_timestamp_iso(msg)))
            elif (
                getattr(msg, "photo", None) is not None
                and len(photo_msgs) < 7
                and cfg.name not in ("redalazurde_telegram", "elamana_telegram")
                and not _picture_empty(_picture_key(cfg.entity, getattr(msg, "id", 0) or 0))
            ):
                photo_msgs.append((idx, msg))

        # Second pass on text messages with loose fallback so channels don't get stuck on OCR
        if not candidates and text_msgs_count > 0 and cfg.name not in ("redalazurde_telegram", "elamana_telegram"):
            for idx, msg in enumerate(messages):
                txt = (
                    getattr(msg, "message", None)
                    or getattr(msg, "raw_text", None)
                    or getattr(msg, "text", None)
                    or ""
                )
                val, origin = _extract_tg_value_with_origin(
                    txt,
                    "loose_21k_text",
                    expected_21k=None,
                    allow_loose_fallback=True,
                )
                if val is not None and origin is not None:
                    sig_score = _message_score(txt, val)
                    msg_id = int(getattr(msg, "id", 0) or 0)
                    recency_bonus = max(0.0, 25.0 - (idx * 0.4))
                    candidates.append((sig_score * 2.5 + recency_bonus, msg_id, val, origin, _extract_msg_timestamp_iso(msg)))

        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
            best_score, best_msg_id, best_val, best_origin, best_msg_ts = candidates[0]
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
                "price_updated_at": best_msg_ts,
                "ok": True,
                "error": None,
            }

        if cfg.name in ("omar_reda_telegram", "younan_telegram", "mahmoud_tawfik_elsaigh_telegram"):
            preview_pics = await asyncio.to_thread(_fetch_tg_preview_photos, cfg.entity, 5)
            for p_idx, (p_key, p_url, p_at) in enumerate(preview_pics[:3]):
                try:
                    req = urllib.request.Request(p_url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        raw_img = resp.read(3_000_000)
                    tmp_p = cfg.photo_shot_path.parent / f"{cfg.name}_prev_{p_idx}.jpg"
                    tmp_p.parent.mkdir(parents=True, exist_ok=True)
                    tmp_p.write_bytes(raw_img)
                    try:
                        grid_val = await asyncio.to_thread(
                            _read_and_remember, p_key, p_at, True, _collector_grid_ocr, tmp_p, expected_21k,
                        )
                        if grid_val is not None:
                            logger.info("[%s:preview_grid] extracted 21K = %.2f (idx=%d)", cfg.name, grid_val, p_idx)
                            return {
                                "source": cfg.name,
                                "url": cfg.url,
                                "tg_channel": cfg.entity,
                                "karat_21": grid_val,
                                "tg_extract_origin": "collector_preview_grid",
                                "tg_price_side": "higher_of_pair",
                                "price_updated_at": p_at,
                                "ok": True,
                                "error": None,
                            }
                    finally:
                        _safe_unlink(tmp_p)
                except Exception:
                    continue

        if photo_msgs and (
            text_msgs_count < 10
            or cfg.name in ("omar_reda_telegram", "younan_telegram", "mahmoud_tawfik_elsaigh_telegram")
        ):
            cfg.photo_shot_path.parent.mkdir(parents=True, exist_ok=True)
            ocr_deadline = time.monotonic() + 20.0
            for idx, msg in photo_msgs[:7]:
                if time.monotonic() >= ocr_deadline:
                    break
                downloaded_path: Path | None = None
                msg_id = int(getattr(msg, "id", 0) or 0)
                pic_key = _picture_key(cfg.entity, msg_id)
                remembered = _picture(pic_key)
                if "v" in remembered:
                    logger.info("[%s:remembered] 21K = %.2f (msg_id=%d)", cfg.name, remembered["v"], msg_id)
                    return _remembered_quote(cfg, remembered)
                try:
                    downloaded = await asyncio.wait_for(
                        client.download_media(msg, file=str(cfg.photo_shot_path)),
                        timeout=4,
                    )
                    if downloaded:
                        downloaded_path = Path(downloaded)
                        rem = max(1.0, min(10.0, ocr_deadline - time.monotonic()))
                        ocr_res = await asyncio.wait_for(
                            asyncio.to_thread(
                                _read_and_remember, pic_key, _extract_msg_timestamp_iso(msg), False,
                                _smart_ocr_photo, downloaded_path, expected_21k, cfg.name,
                            ),
                            timeout=rem,
                        )
                        val = ocr_res.get("val")
                        origin = ocr_res.get("origin")
                        if val is not None and origin is not None:
                            logger.info(
                                "[%s:smart_ocr] extracted 21K = %.2f (msg_id=%d, idx=%d, origin=%s)",
                                cfg.name,
                                val,
                                msg_id,
                                idx,
                                origin,
                            )
                            return {
                                "source": cfg.name,
                                "url": cfg.url,
                                "tg_channel": cfg.entity,
                                "tg_msg_id": msg_id,
                                "karat_21": val,
                                "tg_extract_origin": origin,
                                "tg_price_side": "higher_of_pair",
                                "price_updated_at": _extract_msg_timestamp_iso(msg),
                                "ok": True,
                                "error": None,
                            }
                except Exception:
                    continue
                finally:
                    _safe_unlink(cfg.photo_shot_path)
                    if downloaded_path is not None:
                        _safe_unlink(downloaded_path)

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
        err_txt = _fmt_exc(exc)
        logger.warning("[%s] error: %s", cfg.name, err_txt)
        return {
            "source": cfg.name,
            "url": cfg.url,
            "tg_channel": cfg.entity,
            "karat_21": None,
            "ok": False,
            "error": err_txt,
        }



def _parse_tg_preview_posts(html_txt: str) -> list[dict[str, Any]]:
    """Parse public t.me/s/<entity> HTML into newest-first posts with text, photo URLs, and timestamp."""
    if not html_txt:
        return []
    parts = re.split(r'(?=data-post=")', html_txt)[1:]
    out: list[dict[str, Any]] = []
    for part in parts:
        post_m = re.match(r'data-post="([^"]+)"', part)
        post_id = post_m.group(1) if post_m else ""
        when_list = re.findall(r'<time[^>]*\bdatetime="([^"]+)"', part)
        dt_iso: str | None = None
        dt_sort = datetime.min.replace(tzinfo=timezone.utc)
        if when_list:
            parsed = _parse_iso_utc(when_list[-1])
            if parsed is not None:
                dt_iso = parsed.isoformat()
                dt_sort = parsed
        body_m = re.search(r'(?s)<div class="[^"]*\bjs-message_text\b[^"]*"[^>]*>(.*?)</div>', part)
        txt = _strip_tags(body_m.group(1)) if body_m else ""
        photo_urls = [
            u.replace("&amp;", "&").strip()
            for u in re.findall(
                r"tgme_widget_message_photo_wrap[^>]*?background-image:\s*url\('([^']+)'\)",
                part,
            )
            if u.strip()
        ]
        out.append({
            "post_id": post_id,
            "dt": dt_sort,
            "dt_iso": dt_iso,
            "text": txt,
            "photo_urls": photo_urls,
        })
    out.sort(key=lambda item: (item["dt"], item["post_id"]), reverse=True)
    return out


def _extract_table_21k_from_image_bytes(
    raw_bytes: bytes,
    expected_21k: float | None = None,
    single_side: bool = False,
) -> float | None:
    """Extract 21K from a table graphic using collector-style 24K/21K/18K agreement + OCR fallback."""
    if not raw_bytes:
        return None
    tmp_path = Path(f"/tmp/tg_pub_{os.getpid()}_{abs(hash(raw_bytes)) % 10_000_000}.jpg")
    try:
        tmp_path.write_bytes(raw_bytes)
        grid_val = _collector_grid_ocr(tmp_path, expected_21k=expected_21k)
        if grid_val is not None:
            return round(float(grid_val), 2)

        img = Image.open(io.BytesIO(raw_bytes))
        w, h = img.size
        if w < 10 or h < 10:
            return None

        bands = [
            ("mid_25_85", 0.25, 0.85),
            ("top_0_55", 0.0, 0.55),
        ]
        candidates: list[tuple[float, float]] = []
        for _, y0_r, y1_r in bands:
            y0 = max(0, int(h * y0_r))
            y1 = max(y0 + 1, int(h * y1_r))
            crop = img.crop((0, y0, w, y1))
            for mode in ("clean",):
                proc = _prepare_ocr_variant(crop, mode)
                for lang in ("eng",):
                    try:
                        txt = pytesseract.image_to_string(proc, config=f"--psm 6 -l {lang}", timeout=3)
                    except Exception:
                        _note_cut()
                        continue
                    if not txt:
                        continue
                    _note_text(txt)
                    norm = _normalize_digits(txt)
                    k_map: dict[int, float] = {}
                    for kar_s, num_s in re.findall(
                        r"عيار\s*\(?\s*(24|21|18)\s*\)?[^\d]{0,16}(\d{4}(?:[.,٬]\d{3})?(?:\.\d{1,2})?)",
                        norm,
                    ):
                        kv = _clean_num(num_s)
                        if kv is not None and 3500.0 <= kv <= 12000.0:
                            k_map[int(kar_s)] = kv
                    if 21 in k_map:
                        g21 = k_map[21]
                        agrees_ok = True
                        for ok_k, ok_v in k_map.items():
                            if ok_k != 21 and not _karats_agree(g21, ok_v, ok_k):
                                agrees_ok = False
                                break
                        if agrees_ok:
                            mapped, _ = _match_karat_to_expected(g21, expected_21k, tol=GLOBAL_BAND_TOL)
                            if mapped is not None:
                                return mapped
                            if 4200.0 <= g21 <= 6500.0:
                                candidates.append((2.0, round(g21, 2)))

                    val = _extract_21k_from_text(txt, expected_21k=expected_21k, allow_loose_fallback=True)
                    if val is not None:
                        candidates.append((1.0, round(float(val), 2)))

        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
            top_score = candidates[0][0]
            top_vals = [v for s, v in candidates if s == top_score]
            if not single_side and len(top_vals) >= 2:
                # If two close 21K candidates exist (sell/buy), prefer the higher side unless far from expected
                s_vals = sorted(top_vals)
                if (s_vals[-1] - s_vals[0]) <= 120.0:
                    return s_vals[-1]
            return candidates[0][1]
        return None
    except Exception:
        return None
    finally:
        _safe_unlink(tmp_path)


def _extract_selema_21k(text: str) -> float | None:
    """What you pay for 21K, from a post that says only "Gold 5610 5640"."""
    m = re.fullmatch(r"Gold (\d,?\d{3}(?:\.\d+)?) (\d,?\d{3}(?:\.\d+)?)", " ".join(_normalize_digits(text or "").split()), re.I)
    if not m:
        return None
    pair = sorted(float(x.replace(",", "")) for x in m.groups())
    return round(pair[1], 2) if pair[1] / pair[0] - 1 <= 0.03 else None


def _fetch_telegram_public_preview(
    cfg: TelegramSourceConfig,
    expected_21k: float | None = None,
) -> dict[str, Any] | None:
    """Primary fast fetcher for public Telegram channels via https://t.me/s/<entity>."""
    diag: dict[str, Any] = {
        "preview_url": cfg.preview_url,
        "html_len": 0,
        "posts_count": 0,
        "text_posts_count": 0,
        "photo_posts_count": 0,
        "reason": "init",
        "sample_text": "",
    }
    try:
        html_txt, _ = _fetch_html_with_meta(cfg.preview_url, timeout=12, retries=0)
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        diag["reason"] = f"preview_err:{err_txt}"
        logger.info("[%s:preview_diag] %s", cfg.name, diag)
        return {"_preview_diag": diag}

    diag["html_len"] = len(html_txt or "")
    if not html_txt:
        diag["reason"] = "empty_html"
        logger.info("[%s:preview_diag] %s", cfg.name, diag)
        return {"_preview_diag": diag}

    posts_list = _parse_tg_preview_posts(html_txt)
    diag["posts_count"] = len(posts_list)
    if not posts_list:
        diag["reason"] = "no_posts_parsed"
        logger.info("[%s:preview_diag] %s", cfg.name, diag)
        return {"_preview_diag": diag}

    text_posts = [p for p in posts_list if (p.get("text") or "").strip()]
    photo_posts = [p for p in posts_list if p.get("photo_urls")] if cfg.name != "redalazurde_telegram" else []
    diag["text_posts_count"] = len(text_posts)
    diag["photo_posts_count"] = len(photo_posts)
    if text_posts:
        diag["sample_text"] = re.sub(r"\s+", " ", (text_posts[0].get("text") or "")).strip()[:140]

    # 1. Text pass (newest first)
    for idx, p in enumerate(posts_list[:40]):
        raw_txt = p.get("text") or ""
        if not raw_txt.strip():
            continue
        txt = _normalize_digits(raw_txt)
        if cfg.name == "redalazurde_telegram":
            val, origin = _extract_reda_21k(txt, expected_21k)
        elif cfg.name == "elmanahri_telegram":
            val, origin = _extract_elmanahri_21k_from_text(txt, expected_21k=expected_21k)
        elif cfg.name == "selema_gold_telegram" and _extract_selema_21k(txt) is not None:
            val, origin = _extract_selema_21k(txt), "public_preview_gold_pair"
        else:
            val, origin = _extract_tg_value_with_origin(
                txt,
                "public_preview_text",
                expected_21k=expected_21k,
                allow_loose_fallback=False,
            )
            # Handle compact slash/space pairs like "5605/5625" or "Gold 5580 5630"
            if val is None and (
                cfg.name in ("simon_gold_telegram", "selema_gold_telegram")
                or re.search(r"\b\d{4}\s*[/\-]\s*\d{4}\b", txt)
            ):
                pair_nums = [
                    m for n in _extract_pair_nums(txt)
                    for m in [_match_karat_to_expected(n, expected_21k, tol=GLOBAL_BAND_TOL)[0]]
                    if m is not None
                ]
                if pair_nums:
                    val = max(pair_nums)
                    origin = "public_preview_pair_text"
        if val is not None and origin is not None:
            diag["reason"] = f"text_hit:{origin}:idx={idx}"
            logger.info("[%s:preview_text] extracted 21K = %.2f (idx=%d)", cfg.name, val, idx)
            return {
                "source": cfg.name,
                "url": cfg.url,
                "tg_channel": cfg.entity,
                "karat_21": val,
                "tg_extract_origin": origin,
                "tg_price_side": "single_pay" if cfg.name == "mahmoud_tawfik_elsaigh_telegram" else "higher_of_pair",
                "price_updated_at": p.get("dt_iso"),
                "preview_diag": diag,
                "ok": True,
                "error": None,
            }

    # 2. Picture posts pass (fast cap: max 2 photos, 1 URL each, no double OCR)
    photo_posts_sorted = sorted(photo_posts, key=lambda p: (0 if len(p.get("text") or "") < 60 else 1))
    single_side = cfg.name == "mahmoud_tawfik_elsaigh_telegram"
    new_pictures, unsure = 0, False      # unsure: a newer picture may still hold a price that only the full reader finds
    for p_idx, p in enumerate(photo_posts_sorted):
        keys, remembered, empty = _post_state(cfg.entity, p)
        if remembered:
            quote = dict(_remembered_quote(cfg, remembered), preview_diag=diag)
            if unsure:
                HELD[cfg.name] = quote
                break
            diag["reason"] = f"remembered:idx={p_idx}"
            logger.info("[%s:remembered] 21K = %.2f (idx=%d)", cfg.name, remembered["v"], p_idx)
            return quote
        if empty:
            continue
        unsure = True
        if _picture_skip_quick(keys[0]):
            continue
        new_pictures += 1
        if new_pictures > 2:
            break
        for u in (p.get("photo_urls") or [])[:1]:
            try:
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    raw_img = resp.read(2_500_000)
                val = _read_and_remember(
                    keys[0], p.get("dt_iso"), True,
                    _extract_table_21k_from_image_bytes, raw_img, expected_21k=expected_21k, single_side=single_side,
                )
                if val is not None and cfg.name == "selema_gold_telegram":
                    post_pair = [
                        m for n in _extract_pair_nums(_normalize_digits(p.get("text") or ""))
                        for m in [_match_karat_to_expected(n, expected_21k, tol=GLOBAL_BAND_TOL)[0]]
                        if m is not None
                    ]
                    if post_pair and max(post_pair) > val:
                        val = max(post_pair)
                        with _picture_lock:              # its caption corrects the picture: not remembered
                            PICTURES.pop(keys[0], None)
                if val is not None:
                    diag["reason"] = f"pic_hit:idx={p_idx}"
                    logger.info("[%s:preview_pic] extracted 21K = %.2f (idx=%d)", cfg.name, val, p_idx)
                    return {
                        "source": cfg.name,
                        "url": cfg.url,
                        "tg_channel": cfg.entity,
                        "karat_21": val,
                        "tg_extract_origin": "public_preview_picture",
                        "tg_price_side": "single_pay" if single_side else "higher_of_pair",
                        "price_updated_at": p.get("dt_iso"),
                        "preview_diag": diag,
                        "ok": True,
                        "error": None,
                    }
            except Exception:
                continue

    diag["reason"] = "no_text_posts" if not text_posts else "no_match_strict_and_pic"
    logger.info("[%s:preview_diag] %s", cfg.name, diag)
    return {"_preview_diag": diag}


def _price_post_21k(name: str, text: str) -> float | None:
    """What you pay for 21K, only from the price lists of goldprices10 and Sahm Misr. Their 24K and 18K must fit to 2 EGP."""
    txt = re.sub(r"[أإآ]", "ا", _normalize_digits(text or "").replace("\u0640", ""))
    txt = " ".join(re.sub(r"[\u064b-\u0652\u200e\u200f]", "", txt).split())
    num = r"(\d,?\d{3}(?:\.\d+)?)"
    if name == "goldprices10_telegram":      # اسعار الذهب الان بيع / شراء ... سعر الجرام عيار 21 5630 / 5650
        if not re.match(r"\W*اسعار الذهب الان", txt):
            return None
        found = re.findall(r"عيار (18|21|24)\D{1,6}" + num + " ?/ ?" + num, txt)
    else:                                    # 🥇 جدول اسعار الذهب في مصر — ... عيار 24: 6,463 جنيها
        if not re.match(r"\W*جدول اسعار الذهب في مصر", txt):
            return None
        found = re.findall(r"عيار (18|21|24) ?: ?" + num + " ?جني", txt)
    rows = {int(k): sorted(float(v.replace(",", "")) for v in vals) for k, *vals in found}
    if len(rows) != 3 or rows[21][-1] / rows[21][0] - 1 > 0.03:
        return None
    fits = all(abs(b * k / 21 - v) <= 2 for k in (24, 18) for b, v in zip(rows[21], rows[k]))
    return rows[21][-1] if fits else None


def _is_gold2today_card(raw: bytes) -> bool:
    """The price card in Sahm Misr's posts: two columns of light brown boxes, at the same places every time."""
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    if not 0.75 < img.width / img.height < 0.85:
        return False
    spots = [img.getpixel((round(x * img.width), round(y * img.height))) for x in (0.33, 0.515) for y in (0.268, 0.326, 0.388, 0.449)]
    return sum(190 < r < 250 and 150 < g < 225 and 90 < b < 185 and r > g > b for r, g, b in spots) >= 7


def _gold2today_card_21k(raw: bytes) -> float | None:
    """What you pay for 21K on that card, if its own 24K and 18K fit to 2 EGP."""
    path = Path(tempfile.gettempdir()) / f"sahmmisr_card_{os.getpid()}_{threading.get_ident()}.jpg"
    _picture_notes.seen = []
    try:
        path.write_bytes(raw)
        _collector_grid_ocr(path)
        seen = _picture_notes.seen
        near = lambda want: any(abs(n - want) <= 2 for n in seen)
        return max((n for n in seen if near(n * 24 / 21) and near(n * 18 / 21)), default=None)
    finally:
        _picture_notes.seen = None
        _safe_unlink(path)


PHONE_MEMORY: dict[str, Any] = {}         # what stood in the phone's last pictures, saved in prices.json (which is locked)
PHONE_QUOTES: dict[str, dict[str, Any]] = {}


def _read_phone(previous: Any) -> None:
    """Fills PHONE_QUOTES with the prices in the phone's pictures. Without the secret nothing changes."""
    import phone
    import table_reader

    PHONE_QUOTES.clear()
    PHONE_MEMORY.clear()
    if not phone.ready():
        return
    saved = previous.get("phone_memory") if isinstance(previous, dict) else None
    known = {k: dict(v) for k, v in saved.items() if isinstance(v, dict)} if isinstance(saved, dict) else {}
    now = datetime.now(timezone.utc)
    found = phone.prices(table_reader.picture_prices, known, now, only=[page for page, _ in PHONE_PAGES.values()])
    PHONE_MEMORY.update(known)
    for name, (page, url) in PHONE_PAGES.items():
        price, problem = found[page]
        if price and (now - price["at"]).total_seconds() > MAX_QUOTE_AGE_HOURS_BY_SOURCE[name] * 3600:
            price, problem = None, "no_price_post"
        logger.info("[%s:phone] %s", name, "21K = %.2f" % price["pay"] if price else problem)
        PHONE_QUOTES[name] = {
            "source": name, "url": url, "karat_21": round(float(price["pay"]), 2) if price else None, "tg_extract_origin": "phone_picture",
            "tg_price_side": "higher_of_pair", "price_updated_at": price["at"].isoformat() if price else None, "ok": bool(price), "error": None if price else problem,
        }


def _fetch_price_posts_only(cfg: TelegramSourceConfig) -> dict[str, Any]:
    """The newest price post of a PRICE_POSTS_ONLY channel; every other post is skipped. Each picture is opened once."""
    quote = {"source": cfg.name, "url": cfg.url, "tg_channel": cfg.entity, "karat_21": None, "ok": False, "error": "no_price_post"}
    html_txt, _ = _fetch_html_with_meta(PRICE_POSTS_ONLY[cfg.name], timeout=8, retries=0)
    oldest = datetime.now(timezone.utc) - timedelta(hours=MAX_QUOTE_AGE_HOURS_BY_SOURCE[cfg.name])
    opened = 0
    for post in _parse_tg_preview_posts(html_txt):
        if post["dt"] < oldest:
            break
        val, origin = _price_post_21k(cfg.name, post["text"]), "price_post_text"
        if val is None and cfg.name == "sahmmisr_telegram" and post["photo_urls"]:
            origin = "price_post_card"
            key = _picture_key(cfg.entity, str(post["post_id"]).split("/")[-1])
            if "v" not in _picture(key) and not _picture_empty(key):
                if opened >= 12:
                    break
                opened += 1
                try:
                    req = urllib.request.Request(post["photo_urls"][0], headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        raw = resp.read(2_500_000)
                    card, made = _is_gold2today_card(raw), None
                    if card:                         # the reader of the gold-test bot first: it reads the time on the card too
                        import table_reader
                        gold = table_reader.picture_prices(raw, card=True, seen=post["dt"]).get("gold") or {}
                        read, made = gold.get("pay"), gold.get("at")
                    read = (read or _gold2today_card_21k(raw)) if card else None
                except Exception:                    # not loaded: tried again next time
                    break
                with _picture_lock:
                    if read is not None:
                        PICTURES[key] = {"v": read, "at": made.isoformat() if made else post["dt_iso"]}
                    elif card:
                        PICTURES[key] = {"n": PICTURES.get(key, {}).get("n", 0) + 1}
                    else:
                        PICTURES[key] = {"none": True}
            val = _picture(key).get("v")
        if val is not None:
            at = _picture(key).get("at") if origin == "price_post_card" else post["dt_iso"]
            logger.info("[%s:%s] 21K = %.2f (post %s)", cfg.name, origin, val, post["post_id"])
            return {**quote, "karat_21": val, "tg_extract_origin": origin, "tg_price_side": "higher_of_pair",
                    "price_updated_at": at, "ok": True, "error": None}
    logger.info("[%s] no price post (%d new pictures opened)", cfg.name, opened)
    return quote


def _fetch_picture_table(cfg: TelegramSourceConfig) -> dict[str, Any] | None:
    """The newest picture with a price table whose 24K, 21K and 18K fit each other. Each picture is read once."""
    import table_reader

    html_txt, _ = _fetch_html_with_meta(f"https://t.me/s/{cfg.entity}", timeout=8, retries=0)
    oldest = datetime.now(timezone.utc) - timedelta(hours=MAX_QUOTE_AGE_HOURS_BY_SOURCE[cfg.name])
    opened = 0
    for post in _parse_tg_preview_posts(html_txt):
        if post["dt"] < oldest:
            break
        if not post["photo_urls"] or len(" ".join(str(post["text"] or "").split())) >= 40:   # a price picture has few words
            continue
        key = _picture_key(f"table_{cfg.entity}", str(post["post_id"]).split("/")[-1])        # its own memory
        if "v" not in _picture(key) and not _picture_empty(key):
            if opened >= 6:
                break
            opened += 1
            pay = None
            for url in post["photo_urls"][:2]:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    pay = (table_reader.picture_prices(resp.read(4_000_000)).get("gold") or {}).get("pay")
                if pay is not None:
                    break
            with _picture_lock:
                PICTURES[key] = {"none": True} if pay is None else {"v": round(float(pay), 2), "at": post["dt_iso"]}
        known = _picture(key)
        if "v" in known:
            logger.info("[%s:picture_table] 21K = %.2f (post %s)", cfg.name, known["v"], post["post_id"])
            return {**_remembered_quote(cfg, known), "tg_extract_origin": "picture_table"}
    logger.info("[%s:picture_table] no price table (%d new pictures opened)", cfg.name, opened)
    return None


async def _fetch_telegram_sources_async(expected_21k: float | None = None) -> list[dict[str, Any]]:
    api_id_raw = (os.getenv("TG_API_ID") or "").strip()
    api_hash = (os.getenv("TG_API_HASH") or "").strip()
    raw_session = os.getenv("TG_SESSION") or ""
    session_str = "".join(raw_session.split())

    public_results: dict[str, dict[str, Any]] = {}
    preview_diags: dict[str, dict[str, Any]] = {}
    fallback_cfgs: list[TelegramSourceConfig] = []

    async def _try_public(cfg: TelegramSourceConfig) -> tuple[str, dict[str, Any] | None]:
        if cfg.name in PUBLIC_GROUPS:
            try:
                return cfg.name, await asyncio.wait_for(asyncio.to_thread(_fetch_public_group, cfg, expected_21k), timeout=35)
            except Exception as exc:
                return cfg.name, {"_preview_diag": {"reason": f"group_err:{_fmt_exc(exc)}"}}
        if PHONE_QUOTES.get(cfg.name, {}).get("ok"):
            return cfg.name, {**PHONE_QUOTES[cfg.name], "tg_channel": cfg.entity}
        if cfg.name in PRICE_POSTS_ONLY:
            try:
                return cfg.name, await asyncio.wait_for(asyncio.to_thread(_fetch_price_posts_only, cfg), timeout=20)
            except Exception as exc:
                return cfg.name, {"_preview_diag": {"reason": f"price_posts_err:{_fmt_exc(exc)}"}}
        if cfg.name in PICTURE_TABLES:
            try:
                res = await asyncio.wait_for(asyncio.to_thread(_fetch_picture_table, cfg), timeout=20)
                if res:
                    return cfg.name, res
            except Exception as exc:
                logger.warning("[%s:picture_table] %s", cfg.name, _fmt_exc(exc))
        try:
            res = await asyncio.wait_for(
                asyncio.to_thread(_fetch_telegram_public_preview, cfg, expected_21k),
                timeout=14,
            )
            return cfg.name, res
        except Exception as exc:
            return cfg.name, {"_preview_diag": {"reason": f"preview_timeout_or_err:{_fmt_exc(exc)}"}}

    try:
        pub_gathered = await asyncio.wait_for(
            asyncio.gather(*(_try_public(cfg) for cfg in TELEGRAM_SOURCES)),
            timeout=45,
        )
    except Exception:
        pub_gathered = [(cfg.name, {"_preview_diag": {"reason": "preview_batch_timeout"}}) for cfg in TELEGRAM_SOURCES]
    pub_map = dict(pub_gathered)
    for cfg in TELEGRAM_SOURCES:
        found = pub_map.get(cfg.name)
        if isinstance(found, dict) and isinstance(found.get("_preview_diag"), dict):
            preview_diags[cfg.name] = found["_preview_diag"]
        if cfg.name in PRICE_POSTS_ONLY or cfg.name == "alghayati_telegram" or cfg.name in PUBLIC_GROUPS and found and found.get("source"):     # never the general reader: it would take other posts too
            public_results[cfg.name] = found if found and found.get("source") else {
                "source": cfg.name, "url": cfg.url, "tg_channel": cfg.entity, "karat_21": None, "ok": False,
                "error": preview_diags.get(cfg.name, {}).get("reason") or "no_price_post",
            }
        elif found and found.get("ok"):
            public_results[cfg.name] = found
        else:
            fallback_cfgs.append(cfg)

    if not fallback_cfgs:
        return [public_results[cfg.name] for cfg in TELEGRAM_SOURCES]

    if not api_id_raw or not api_hash or not session_str:
        out_missing: list[dict[str, Any]] = []
        for cfg in TELEGRAM_SOURCES:
            if cfg.name in public_results:
                out_missing.append(public_results[cfg.name])
            else:
                out_missing.append({
                    "source": cfg.name,
                    "url": cfg.url,
                    "tg_channel": cfg.entity,
                    "karat_21": None,
                    "ok": False,
                    "error": "secrets_not_configured",
                })
        return out_missing

    if TelegramClient is None or StringSession is None:
        out_no_tele: list[dict[str, Any]] = []
        for cfg in TELEGRAM_SOURCES:
            if cfg.name in public_results:
                out_no_tele.append(public_results[cfg.name])
            else:
                out_no_tele.append({
                    "source": cfg.name,
                    "url": cfg.url,
                    "tg_channel": cfg.entity,
                    "karat_21": None,
                    "ok": False,
                    "error": "telethon_not_installed",
                })
        return out_no_tele

    try:
        api_id = int(api_id_raw)
        logger.info(
            "[telegram] public_ok=%d telethon_fallback=%d",
            len(public_results),
            len(fallback_cfgs),
        )
        client = TelegramClient(StringSession(session_str), api_id, api_hash)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                out_unauth: list[dict[str, Any]] = []
                for cfg in TELEGRAM_SOURCES:
                    if cfg.name in public_results:
                        out_unauth.append(public_results[cfg.name])
                    else:
                        out_unauth.append({
                            "source": cfg.name,
                            "url": cfg.url,
                            "tg_channel": cfg.entity,
                            "karat_21": None,
                            "ok": False,
                            "error": "session_unauthorized",
                        })
                return out_unauth

            sem = asyncio.Semaphore(TG_CONCURRENCY_LIMIT)

            async def _fetch_one(cfg: TelegramSourceConfig) -> dict[str, Any]:
                async with sem:
                    try:
                        return await asyncio.wait_for(
                            _fetch_telegram_channel_async(client, cfg, expected_21k=expected_21k),
                            timeout=32,
                        )
                    except Exception as exc:
                        err_txt = _fmt_exc(exc)
                        logger.warning("[%s] isolated timeout/error: %s", cfg.name, err_txt)
                        return {
                            "source": cfg.name,
                            "url": cfg.url,
                            "tg_channel": cfg.entity,
                            "karat_21": None,
                            "ok": False,
                            "error": f"isolated_err:{err_txt}",
                        }

            gathered = await asyncio.gather(
                *(_fetch_one(cfg) for cfg in fallback_cfgs),
                return_exceptions=True,
            )
            fb_map: dict[str, dict[str, Any]] = {}
            for cfg, item in zip(fallback_cfgs, gathered):
                if isinstance(item, dict):
                    fb_map[cfg.name] = item
                else:
                    fb_map[cfg.name] = {
                        "source": cfg.name,
                        "url": cfg.url,
                        "tg_channel": cfg.entity,
                        "karat_21": None,
                        "ok": False,
                        "error": str(item),
                    }
            out_merged: list[dict[str, Any]] = []
            for cfg in TELEGRAM_SOURCES:
                chosen = dict(public_results.get(cfg.name) or fb_map[cfg.name])
                if cfg.name in preview_diags and "preview_diag" not in chosen:
                    chosen["preview_diag"] = preview_diags[cfg.name]
                out_merged.append(chosen)
            return out_merged
        finally:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=5)
            except Exception:
                pass
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[telegram] client error: %s", err_txt)
        out_err: list[dict[str, Any]] = []
        for cfg in TELEGRAM_SOURCES:
            if cfg.name in public_results:
                out_err.append(public_results[cfg.name])
            else:
                out_err.append({
                    "source": cfg.name,
                    "url": cfg.url,
                    "tg_channel": cfg.entity,
                    "karat_21": None,
                    "ok": False,
                    "error": err_txt,
                })
        return out_err

def _parse_iso_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _extract_msg_timestamp_iso(msg: Any) -> str | None:
    dt = getattr(msg, "date", None)
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    return None


def _extract_http_last_modified_iso(headers: dict[str, str] | None) -> str | None:
    if not headers:
        return None
    for k, v in headers.items():
        if k.lower() == "last-modified" and v:
            try:
                from email.utils import parsedate_to_datetime
                dt = parsedate_to_datetime(v)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).isoformat()
            except Exception:
                continue
    return None


def _extract_page_updated_iso(html_or_text: str) -> str | None:
    """Extract an on-page last-updated timestamp (ISO, EN or AR) as Africa/Cairo -> UTC."""
    if not html_or_text:
        return None
    try:
        from zoneinfo import ZoneInfo
        cairo_tz = ZoneInfo("Africa/Cairo")
    except Exception:
        from datetime import timedelta
        cairo_tz = timezone(timedelta(hours=2))

    for m in re.finditer(r'<time[^>]*datetime=["\']([^"\']+)["\']', html_or_text, flags=re.I):
        dt = _parse_iso_utc(m.group(1))
        if dt is not None:
            return dt.isoformat()

    norm = _normalize_digits(re.sub(r"<[^>]+>", " ", html_or_text))
    norm = re.sub(r"\s+", " ", norm)

    en_months = {
        "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
        "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
        "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }
    en_month_pat = "|".join(sorted(en_months.keys(), key=len, reverse=True))
    en_patterns = [
        rf"(?:updated\s*(?:at|on)?|last\s*updated)\s*[:\-]?\s*(\d{{1,2}}:\d{{2}}(?::\d{{2}})?\s*(?:AM|PM|am|pm))\s*(?:[A-Za-z]+,?\s*)?(\d{{1,2}})\s+({en_month_pat})\s+(\d{{4}})",
        rf"(?:updated\s*(?:at|on)?|last\s*updated)\s*[:\-]?\s*(?:[A-Za-z]+,?\s*)?(\d{{1,2}})\s+({en_month_pat})\s+(\d{{4}})(?:\s*(?:at|-|@)?\s*(\d{{1,2}}:\d{{2}}(?::\d{{2}})?\s*(?:AM|PM|am|pm)?))?",
    ]
    for idx, pat in enumerate(en_patterns):
        m = re.search(pat, norm, flags=re.I)
        if not m:
            continue
        try:
            if idx == 0:
                time_s, day_s, mon_s, year_s = m.group(1), m.group(2), m.group(3), m.group(4)
            else:
                day_s, mon_s, year_s, time_s = m.group(1), m.group(2), m.group(3), m.group(4) or "00:00"
            month = en_months.get(mon_s.lower())
            if not month:
                continue
            tm = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(am|pm)?$", time_s.strip(), flags=re.I)
            if not tm:
                continue
            hour = int(tm.group(1))
            minute = int(tm.group(2))
            second = int(tm.group(3) or 0)
            ampm = (tm.group(4) or "").lower()
            if ampm == "pm" and hour < 12:
                hour += 12
            elif ampm == "am" and hour == 12:
                hour = 0
            dt = datetime(int(year_s), month, int(day_s), hour, minute, second, tzinfo=cairo_tz)
            return dt.astimezone(timezone.utc).isoformat()
        except Exception:
            continue

    ar_months = {
        "يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4,
        "مايو": 5, "يونيو": 6, "يوليو": 7, "أغسطس": 8, "اغسطس": 8,
        "سبتمبر": 9, "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12,
    }
    month_pat = "|".join(sorted(ar_months.keys(), key=len, reverse=True))
    ar_patterns = [
        rf"(?:آخر\s*تحديث\s*للسعر|آخر\s*تحديث|تحديث\s*السعر)\s*[:\-]?\s*(\d{{1,2}})\s+({month_pat})\s+(\d{{4}})(?:\s*(?:في|الساعة|-)?\s*(\d{{1,2}}:\d{{2}}(?::\d{{2}})?))?\s*(ص|م|AM|PM|am|pm)?",
        rf"(\d{{1,2}})\s+({month_pat})\s+(\d{{4}})(?:\s*(?:في|الساعة|-)?\s*(\d{{1,2}}:\d{{2}}(?::\d{{2}})?))?\s*(ص|م|AM|PM|am|pm)?",
    ]
    for pat in ar_patterns:
        m = re.search(pat, norm, flags=re.I)
        if not m:
            continue
        day = int(m.group(1))
        month = ar_months.get(m.group(2))
        year = int(m.group(3))
        time_s = m.group(4) or "00:00"
        ampm = (m.group(5) or "").strip().lower()
        if not month:
            continue
        parts = [int(x) for x in time_s.split(":")]
        hour = parts[0]
        minute = parts[1] if len(parts) > 1 else 0
        second = parts[2] if len(parts) > 2 else 0
        if ampm in ("pm", "م") and hour < 12:
            hour += 12
        elif ampm in ("am", "ص") and hour == 12:
            hour = 0
        try:
            dt = datetime(year, month, day, hour, minute, second, tzinfo=cairo_tz)
            return dt.astimezone(timezone.utc).isoformat()
        except Exception:
            continue

    patterns = [
        r"(?:last\s*updated|updated(?:\s*at)?|آخر\s*تحديث|تحديث)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2})[T\s]+(\d{1,2}:\d{2}(?::\d{2})?)\s*(AM|PM|am|pm|ص|م)?",
        r"(\d{4}-\d{2}-\d{2})[T\s]+(\d{1,2}:\d{2}(?::\d{2})?)\s*(AM|PM|am|pm|ص|م)",
    ]
    for pat in patterns:
        m = re.search(pat, norm, flags=re.I)
        if not m:
            continue
        date_s, time_s = m.group(1), m.group(2)
        ampm = (m.group(3) or "").strip().lower()
        fmt = "%Y-%m-%d %H:%M:%S" if time_s.count(":") == 2 else "%Y-%m-%d %H:%M"
        try:
            dt = datetime.strptime(f"{date_s} {time_s}", fmt)
            if ampm in ("pm", "م") and dt.hour < 12:
                dt = dt.replace(hour=dt.hour + 12)
            elif ampm in ("am", "ص") and dt.hour == 12:
                dt = dt.replace(hour=0)
            return dt.replace(tzinfo=cairo_tz).astimezone(timezone.utc).isoformat()
        except Exception:
            continue
    return None


def _compute_freshness_metadata(
    source_name: str,
    price_updated_at: str | None,
    now_utc: datetime,
    previous_quote: dict[str, Any] | None = None,
) -> dict[str, Any]:
    max_age_h = MAX_QUOTE_AGE_HOURS_BY_SOURCE.get(source_name, MAX_QUOTE_AGE_HOURS_DEFAULT)
    dt = _parse_iso_utc(price_updated_at)
    if dt is None:
        prev_val = previous_quote.get("karat_21") if isinstance(previous_quote, dict) else None
        prev_ts = previous_quote.get("price_updated_at") if isinstance(previous_quote, dict) else None
        prev_dt = _parse_iso_utc(prev_ts)
        if prev_dt is not None:
            age_h = max(0.0, (now_utc - prev_dt).total_seconds() / 3600.0)
            return {
                "price_updated_at": prev_dt.isoformat(),
                "price_age_hours": round(age_h, 2),
                "freshness_status": "stale_carried" if age_h > max_age_h else "carried",
                "is_too_old": age_h > max_age_h,
                "max_age_hours": max_age_h,
                "freshness_weight": round(max(MIN_FRESHNESS_WEIGHT, 0.5 ** (age_h / FRESHNESS_HALF_LIFE_HOURS)), 4),
                "timestamp_source": "previous_cache_fallback",
                "prev_karat_21": prev_val,
            }
        return {
            "price_updated_at": now_utc.isoformat(),
            "price_age_hours": 0.0,
            "freshness_status": "fetched_now_unverified",
            "is_too_old": False,
            "max_age_hours": max_age_h,
            "freshness_weight": 1.0,
            "timestamp_source": "fetch_time_fallback",
        }

    age_h = max(0.0, (now_utc - dt).total_seconds() / 3600.0)
    is_too_old = age_h > max_age_h
    if age_h <= 1.0:
        status = "fresh"
    elif age_h <= 6.0:
        status = "recent"
    elif not is_too_old:
        status = "aging"
    else:
        status = "too_old"

    weight = 1.0  # Weight/exclusion now depends on price only, not timestamp age.
    return {
        "price_updated_at": dt.isoformat(),
        "price_age_hours": round(age_h, 2),
        "freshness_status": status,
        "is_too_old": is_too_old,
        "max_age_hours": max_age_h,
        "freshness_weight": round(weight, 4),
        "timestamp_source": "source_timestamp",
    }


def _compute_weighted_trimmed_mean(items: list[tuple[float, float]]) -> float:
    """Weighted mean with outer-trimming when >= 3 items are present."""
    if not items:
        return 0.0
    ordered = sorted(items, key=lambda x: x[0])
    if len(ordered) >= 3:
        ordered = ordered[1:-1]
    total_w = sum(w for _, w in ordered)
    if total_w <= 0:
        return round(statistics.mean(v for v, _ in ordered), 2)
    return round(sum(v * w for v, w in ordered) / total_w, 2)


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
    ounce_24_equiv = round(k24 * TROY_OUNCE_GRAMS, 2)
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


def _keep_last_good(quote: dict[str, Any]) -> dict[str, Any]:
    """For the channels in LAST_GOOD: this post when it is newer than the last good price, else the last good price with its own time."""
    source = quote.get("source")
    kept = LAST_GOOD.get(str(source))
    if not kept:
        return quote
    at, before = _parse_iso_utc(quote.get("price_updated_at")), _parse_iso_utc(kept["price_updated_at"])
    if quote.get("ok") and quote.get("karat_21") and at and at > before:
        LAST_GOOD[str(source)] = {"karat_21": quote["karat_21"], "price_updated_at": at.isoformat()}
        return quote
    logger.info("[%s] no newer post: its last good price stays, 21K = %.2f (post of %s)", source, kept["karat_21"], kept["price_updated_at"])
    return {"source": source, "url": quote.get("url"), "tg_channel": quote.get("tg_channel"), **kept,
            "tg_extract_origin": "last_good_price", "tg_price_side": "higher_of_pair", "ok": True, "error": None}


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
    _load_pictures(previous)
    GROUP_TOP.update({k: v for k, v in ((previous or {}).get("group_top") or {}).items() if isinstance(v, int)})

    LAST_GOOD.update({k: v for k, v in ((previous or {}).get("last_good") or {}).items() if k in LAST_GOOD and _parse_iso_utc(v.get("price_updated_at"))})

    try:                                             # before the others: reading pictures keeps this machine busy for some seconds
        await asyncio.wait_for(asyncio.to_thread(_read_phone, previous), timeout=60)
    except Exception as exc:
        logger.warning("[phone] %s", type(exc).__name__)

    global_ref = await asyncio.to_thread(_fetch_global_expected_21k)
    expected_21k: float | None = global_ref.get("expected_21k") if global_ref.get("ok") else None

    web_task = asyncio.create_task(_fetch_web_sources_isolated(expected_21k=expected_21k, previous=previous))
    tg_task = asyncio.create_task(_fetch_telegram_sources_async(expected_21k=expected_21k))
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
            {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "msagold", "url": MSAGOLD_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "golden_circle", "url": GOLDEN_CIRCLE_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "edahab", "url": EDAHAB_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "nagmadin", "url": NAGMADIN_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "elgallagold", "url": ELGALLA_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "empireofgold", "url": EMPIRE_OF_GOLD_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "isagha", "url": ISAGHA_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "dahabzaman", "url": DAHABZAMAN_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "bulliontradingcenter", "url": BULLION_TRADING_CENTER_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "dahabmasr", "url": DAHABMASR_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "goldady", "url": GOLDADY_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "doaah", "url": DOAAH_URL, "karat_21": None, "ok": False, "error": err},
            {"source": "instadahab", "url": INSTADAHAB_URL, "karat_21": None, "ok": False, "error": err},
            *({"source": name, "url": url, "karat_21": None, "ok": False, "error": err} for name, (_, url) in SHARED_PAGES.items()),
        ]

    for i, q in enumerate(web_quotes):
        if isinstance(q, dict) and not q.get("ok"):
            last = _last_real_price(str(q.get("source")), previous)
            if last:
                logger.info("[%s] not served now (%s): its last price stands in, read at %s", last["source"], q.get("error"), last["held_since"])
                web_quotes[i] = last
    web_quotes = [dict(PHONE_QUOTES[q["source"]]) if PHONE_QUOTES.get(q.get("source"), {}).get("ok") else q for q in web_quotes]     # the app before the website

    if isinstance(tg_res, list):
        tg_quotes = [
            HELD[q["source"]] if isinstance(q, dict) and not q.get("ok") and q.get("source") in HELD else q
            for q in tg_res
        ]
    else:
        err = str(tg_res)
        tg_quotes = [
            {"source": cfg.name, "url": cfg.url, "tg_channel": cfg.entity, "karat_21": None, "ok": False, "error": err}
            for cfg in TELEGRAM_SOURCES
        ]
    tg_quotes += [dict(q) for name, q in PHONE_QUOTES.items() if name not in {cfg.name for cfg in TELEGRAM_SOURCES} | set(SHARED_PAGES)]

    cache_val, cache_fresh = _get_fresh_cache_anchor(previous)
    raw_web_vals = [
        float(q["karat_21"])
        for q in web_quotes
        if q.get("ok") and isinstance(q.get("karat_21"), (int, float))
    ]

    if expected_21k is not None:
        web_anchors = [
            v for v in raw_web_vals if abs(v - expected_21k) / expected_21k <= 0.10
        ]
        if len(web_anchors) >= 2:
            anchor_source = "web_median_global_guarded"
            anchors = web_anchors
        elif len(web_anchors) == 1:
            anchor_source = "global_plus_web"
            anchors = [expected_21k, web_anchors[0]]
        else:
            anchor_source = "global_expected_21k"
            anchors = [expected_21k]
    elif len(raw_web_vals) >= 2:
        anchor_source = "web_median"
        anchors = raw_web_vals
    elif cache_fresh and cache_val is not None:
        anchor_source = "fresh_cache"
        anchors = [cache_val]
    elif len(raw_web_vals) == 1:
        anchor_source = "single_web_anchor"
        anchors = raw_web_vals
    else:
        anchor_source = "none"
        anchors = []

    normalized_tg_quotes: list[dict[str, Any]] = []
    for q_tg in tg_quotes:
        if q_tg.get("ok") and isinstance(q_tg.get("karat_21"), (int, float)):
            raw_tg_val = float(q_tg["karat_21"])
            if q_tg.get("source") == "elmanahri_telegram" and raw_tg_val < 1000.0 and anchors:
                rebuilt, _ = _extract_elmanahri_21k_from_text(
                    str(raw_tg_val),
                    expected_21k=expected_21k,
                    anchor_vals=anchors,
                )
                if rebuilt is not None:
                    raw_tg_val = rebuilt
            norm_val, norm_tag, reject_reason = _normalize_tg_to_21k_with_anchor(
                raw_tg_val,
                anchors,
                rel_tol=GLOBAL_BAND_TOL,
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

    normalized_tg_quotes = [_keep_last_good(q) for q in normalized_tg_quotes]

    now_utc = datetime.now(timezone.utc)
    prev_by_source: dict[str, dict[str, Any]] = {}
    if isinstance(previous, dict) and isinstance(previous.get("debug_quotes"), list):
        for pq in previous["debug_quotes"]:
            if isinstance(pq, dict) and isinstance(pq.get("source"), str):
                prev_by_source[pq["source"]] = pq

    raw_quotes = [*web_quotes, *normalized_tg_quotes]
    there = {q.get("source"): round(float(q["karat_21"])) for q in raw_quotes if q.get("ok") and isinstance(q.get("karat_21"), (int, float))}
    copies = {name for name, original in COPY_OF.items() if name in there and there[name] == there.get(original)}
    # a kept price that is older than a post may be is shown, but not used
    aged = {q["source"] for q in raw_quotes if q.get("tg_extract_origin") == "last_good_price"
            and (now_utc - _parse_iso_utc(q["price_updated_at"])).total_seconds() > MAX_QUOTE_AGE_HOURS_BY_SOURCE[q["source"]] * 3600}

    # Price-only consensus median for outlier exclusion
    all_ok_vals = [
        float(q["karat_21"])
        for q in raw_quotes
        if bool(q.get("ok")) and isinstance(q.get("karat_21"), (int, float)) and float(q["karat_21"]) > 0 and q.get("source") not in copies | aged
    ]
    if len(all_ok_vals) >= 3:
        price_consensus = statistics.median(all_ok_vals)
    elif expected_21k is not None and expected_21k > 0:
        price_consensus = float(expected_21k)
    elif all_ok_vals:
        price_consensus = statistics.median(all_ok_vals)
    else:
        price_consensus = None

    quotes: list[dict[str, Any]] = []
    valid_vals: list[float] = []
    emergency_vals: list[float] = []
    excluded_stale_sources: list[str] = []
    excluded_outlier_sources: list[str] = []
    emergency_outlier_sources: list[str] = []
    freshness_table: list[dict[str, Any]] = []

    for q in raw_quotes:
        src_name = str(q.get("source") or "unknown")
        fresh_meta = _compute_freshness_metadata(
            source_name=src_name,
            price_updated_at=q.get("price_updated_at"),
            now_utc=now_utc,
            previous_quote=prev_by_source.get(src_name),
        )
        q_ok = bool(q.get("ok")) and isinstance(q.get("karat_21"), (int, float))
        val_f = float(q["karat_21"]) if q_ok else None

        excluded_for_age = src_name in aged
        excluded_for_price = False
        excluded_for_emergency = False
        price_dev_pct: float | None = None
        if q_ok and val_f is not None and price_consensus is not None and price_consensus > 0:
            price_dev_pct = round(((val_f - price_consensus) / price_consensus) * 100.0, 2)
            rel_dev = abs(val_f - price_consensus) / price_consensus
            if rel_dev > PRICE_OUTLIER_TOL:
                excluded_for_price = True
                excluded_outlier_sources.append(src_name)
            if rel_dev > PRICE_EMERGENCY_TOL:
                excluded_for_emergency = True
                emergency_outlier_sources.append(src_name)

        is_copy = src_name in copies
        eff_weight = 1.0 if (q_ok and not excluded_for_price and not excluded_for_age and not is_copy) else 0.0
        enriched = {
            **q,
            **fresh_meta,
            "excluded_due_to_age": excluded_for_age,
            "excluded_due_to_price": excluded_for_price,
            "excluded_due_to_emergency_price": excluded_for_emergency,
            "price_dev_pct": price_dev_pct,
            "effective_weight": eff_weight,
        }
        if excluded_for_price and not enriched.get("error"):
            enriched["error"] = f"price_outlier:{price_dev_pct:+.2f}%"
        if is_copy and q_ok and not enriched.get("error"):
            enriched["error"] = f"excluded_repeats_{COPY_OF[src_name]}"
        quotes.append(enriched)
        freshness_table.append({
            "source": src_name,
            "ok": q_ok,
            "excluded_due_to_age": excluded_for_age,
            "excluded_due_to_price": excluded_for_price,
            "excluded_due_to_emergency_price": excluded_for_emergency,
            "price_dev_pct": price_dev_pct,
            "karat_21": q.get("karat_21"),
            "price_updated_at": fresh_meta["price_updated_at"],
            "price_age_hours": fresh_meta["price_age_hours"],
            "max_age_hours": fresh_meta["max_age_hours"],
            "freshness_status": fresh_meta["freshness_status"],
            "freshness_weight": 1.0 if q_ok else 0.0,
            "timestamp_source": fresh_meta["timestamp_source"],
        })
        if q_ok and not excluded_for_price and not excluded_for_age and not is_copy and val_f is not None:
            valid_vals.append(val_f)
        if q_ok and not excluded_for_emergency and not excluded_for_age and not is_copy and val_f is not None:
            emergency_vals.append(val_f)

    used_emergency_band = False
    if len(valid_vals) < 2 and len(emergency_vals) >= 2:
        valid_vals = emergency_vals
        used_emergency_band = True
        for item in quotes:
            if item.get("ok") and not item.get("excluded_due_to_emergency_price") and item.get("source") not in copies | aged:
                item["excluded_due_to_price"] = False
                item["effective_weight"] = 1.0

    sources_ok = len(valid_vals)

    if valid_vals:
        k21 = _compute_trimmed_mean(valid_vals)
        prices = _derive_karats(k21)
        source_mode = (
            "price_emergency_trimmed_mean" if (sources_ok >= 2 and used_emergency_band)
            else ("price_filtered_trimmed_mean" if sources_ok >= 2 else "single_source")
        )
    elif cache_val is not None:
        k21 = round(cache_val, 2)
        prices = (
            previous["prices"]
            if isinstance(previous, dict)
            and isinstance(previous.get("prices"), dict)
            else _derive_karats(k21)
        )
        source_mode = "cached_fallback" if cache_fresh else "stale_cached_fallback"
    else:
        k21 = 0.0
        prices = _derive_karats(0.0)
        source_mode = "no_data"

    spread_pct = (
        round(((k21 - expected_21k) / expected_21k) * 100.0, 2)
        if expected_21k and k21 > 0
        else None
    )

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "indicative_only": True,
        "source_mode": source_mode,
        "anchor_source": anchor_source,
        "sources_ok": sources_ok,
        "sources_total": len(quotes),
        "global_ref_21": expected_21k,
        "global_ref_meta": global_ref,
        "spread_pct": spread_pct,
        "excluded_stale_sources": excluded_stale_sources,
        "excluded_outlier_sources": excluded_outlier_sources,
        "price_outlier_tol_pct": round(PRICE_OUTLIER_TOL * 100.0, 2),
        "price_emergency_tol_pct": round(PRICE_EMERGENCY_TOL * 100.0, 2),
        "used_emergency_price_band": used_emergency_band,
        "excluded_emergency_outlier_sources": emergency_outlier_sources,
        "freshness_policy": {
            "default_max_age_hours": MAX_QUOTE_AGE_HOURS_DEFAULT,
            "half_life_hours": FRESHNESS_HALF_LIFE_HOURS,
            "min_freshness_weight": MIN_FRESHNESS_WEIGHT,
        },
        "prices": prices,
        "freshness_table": freshness_table,
        "debug_quotes": quotes,
        "picture_memory": _saved_pictures(),
        "phone_memory": dict(PHONE_MEMORY),
        "group_top": dict(GROUP_TOP),
        "last_good": dict(LAST_GOOD),
    }

    target_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    logger.info(
        "Wrote %s | mode=%s | anchor=%s | ok=%d/%d | 21K=%.2f | global21=%s",
        target_path,
        source_mode,
        anchor_source,
        sources_ok,
        len(quotes),
        k21,
        f"{expected_21k:.2f}" if expected_21k is not None else "none",
    )


def run_bot(output_path: str | Path = "prices.json") -> None:
    global OUTPUT_PATH
    OUTPUT_PATH = Path(output_path)
    asyncio.run(_run_and_exit(OUTPUT_PATH))


async def _run_and_exit(output_path: Path) -> None:
    """Leaves as soon as the prices are saved: asyncio.run() would first wait for image readings that were given up."""
    await main(output_path)
    if os.getenv("GOLD_BOT_FORCE_EXIT", "1") == "1":
        logger.info("Exiting via os._exit(0)")
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Indicative Egyptian gold price collector.")
    parser.add_argument("--output", default="prices.json", help="Output JSON path (default: prices.json)")
    parser.add_argument("--check", action="store_true", help="Validate syntax/imports and exit without fetching")
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    if args.check:
        logger.info("gold_bot.py check OK (sources=%d telegram=%d)", 13 + len(TELEGRAM_SOURCES), len(TELEGRAM_SOURCES))
    else:
        run_bot(args.output)
