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
GLOBAL_BAND_TOL = 0.05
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


def _fetch_json(url: str, headers: dict[str, str] | None = None, timeout: int = 10) -> dict[str, Any] | None:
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
    """Compute indicative 21K EGP/g from spot XAU/USD and USD/EGP."""
    spot_usd_oz: float | None = None
    usd_egp: float | None = None
    spot_src: str | None = None
    fx_src: str | None = None

    goldapi_key = (os.getenv("GOLDAPI_KEY") or "").strip()
    if goldapi_key:
        data = _fetch_json(
            "https://www.goldapi.io/api/XAU/USD",
            headers={"x-access-token": goldapi_key},
        )
        if isinstance(data, dict) and isinstance(data.get("price"), (int, float)) and data["price"] > 1000:
            spot_usd_oz = float(data["price"])
            spot_src = "goldapi"

    if spot_usd_oz is None:
        # Stooq XAU/USD CSV fallback
        try:
            req = urllib.request.Request("https://stooq.com/q/l/?s=xauusd&f=sd2t2ohlcv&h&e=csv")
            with urllib.request.urlopen(req, timeout=10) as resp:
                lines = resp.read().decode("utf-8", errors="ignore").splitlines()
            if len(lines) >= 2:
                parts = lines[1].split(",")
                if len(parts) >= 7:
                    val = _clean_num(parts[6])
                    if val is not None and 1000.0 <= val <= 15000.0:
                        spot_usd_oz = val
                        spot_src = "stooq_xauusd"
        except Exception:
            pass

    fx_data = _fetch_json("https://api.frankfurter.dev/v1/latest?base=USD&symbols=EGP")
    if isinstance(fx_data, dict):
        rates = fx_data.get("rates")
        if isinstance(rates, dict) and isinstance(rates.get("EGP"), (int, float)) and rates["EGP"] > 10:
            usd_egp = float(rates["EGP"])
            fx_src = "frankfurter"

    if usd_egp is None:
        fx_alt = _fetch_json("https://open.er-api.com/v6/latest/USD")
        if isinstance(fx_alt, dict):
            rates = fx_alt.get("rates")
            if isinstance(rates, dict) and isinstance(rates.get("EGP"), (int, float)) and rates["EGP"] > 10:
                usd_egp = float(rates["EGP"])
                fx_src = "er_api"

    if spot_usd_oz is None or usd_egp is None:
        return {
            "ok": False,
            "expected_21k": None,
            "spot_usd_oz": spot_usd_oz,
            "usd_egp": usd_egp,
            "spot_src": spot_src,
            "fx_src": fx_src,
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
    }


def _match_karat_to_expected(val: float, expected_21k: float | None, tol: float = GLOBAL_BAND_TOL) -> tuple[float | None, str | None]:
    """Match a raw value to 21K scale (direct, 24K->21K, or 18K->21K) inside expected_21k +/- tol."""
    if not (1500.0 <= val <= 25000.0):
        return None, None

    if expected_21k is None or expected_21k <= 0:
        if 4200.0 <= val <= 6150.0:
            return round(val, 2), "unanchored_21k"
        return None, None

    candidates = [
        (round(val, 2),
