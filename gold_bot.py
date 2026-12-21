import argparse
import asyncio
import json
import logging
import os
import re
import statistics
import sys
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
GLOBAL_BAND_TOL = 0.07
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
        if any(k in norm_line.lower() for k in ("21", "24", "عيار", "sell", "buy", "egp", "جنيه")):
            line_candidates.extend(_extract_21k_candidates_from_segment(line, expected_21k))

    if line_candidates:
        return max(line_candidates)

    seg_candidates = _extract_21k_candidates_from_segment(cleaned_text, expected_21k)
    if seg_candidates:
        return max(seg_candidates)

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


def _fetch_html(url: str, timeout: int = 15, retries: int = 1) -> str:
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
                time.sleep(1.0)
    raise last_exc or RuntimeError(f"failed to fetch {url}")


def _strip_tags(html: str) -> str:
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def fetch_goldbullioneg(expected_21k: float | None = None) -> dict[str, Any]:
    try:
        html = _fetch_html(GOLDBULLION_URL)
        text = _strip_tags(html)
        val = _extract_21k_from_text(text, expected_21k=expected_21k)
        if val is not None:
            logger.info("[goldbullioneg] extracted 21K = %.2f from %s", val, GOLDBULLION_URL)
            return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": val, "ok": True, "error": None}
        return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": "21k_not_found"}
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[goldbullioneg] fetch error: %s", err_txt)
        return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": err_txt}


def fetch_msagold(expected_21k: float | None = None) -> dict[str, Any]:
    try:
        html = _fetch_html(MSAGOLD_URL)
        text = _strip_tags(html)
        val = _extract_21k_from_text(text, expected_21k=expected_21k)
        if val is not None:
            logger.info("[msagold] extracted 21K = %.2f from %s", val, MSAGOLD_URL)
            return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": val, "ok": True, "error": None}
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
                """() => Array.from(document.querySelectorAll('table tr'))
                    .map(r => (r.innerText || '').replace(/\\t+/g, ' | ').trim())
                    .join('\\n')"""
            )
            val = _extract_21k_from_text(rows_text, expected_21k=expected_21k)
            if val is not None:
                logger.info("[msagold:playwright] extracted 21K = %.2f", val)
                return {"source": "msagold", "url": MSAGOLD_URL, "karat_21": val, "ok": True, "error": None}

            logger.info("[msagold] 21k_not_found in HTML (expected_21k=%s)", expected_21k)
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


def _goldbot_image_regions(base: Image.Image, channel_name: str) -> list[tuple[str, Image.Image]]:
    """Small bounded set of table crops for reliable runtime on Telegram polling."""
    w, h = base.size
    if w / max(h, 1) > 1.15:
        return [("left_table", base.crop((0, 0, int(w * .54), h))),
                ("right_table", base.crop((int(w * .46), 0, w, h)))]
    return [("upper_table", base.crop((0, 0, w, int(h * .76)))),
            ("middle_table", base.crop((0, int(h * .14), w, int(h * .90))))]


def _goldbot_tsv_rows(proc: Image.Image, lang: str, psm: int) -> list[dict[str, Any]]:
    """Read word boxes, then group numeric tokens by visual text line."""
    try:
        data = pytesseract.image_to_data(
            proc, lang=lang, config=f"--oem 3 --psm {psm} -c preserve_interword_spaces=1",
            output_type=pytesseract.Output.DICT,
        )
    except Exception:
        return []
    groups: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
    n = len(data.get("text", []))
    for i in range(n):
        word = (data["text"][i] or "").strip()
        if not word:
            continue
        try:
            conf = float(data["conf"][i])
        except Exception:
            conf = -1
        if conf < 5:
            continue
        key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        groups.setdefault(key, []).append({
            "text": word, "x": int(data["left"][i]), "y": int(data["top"][i]),
            "w": int(data["width"][i]), "h": int(data["height"][i]), "conf": conf,
        })
    rows = []
    for words in groups.values():
        words.sort(key=lambda z: z["x"])
        line = " ".join(z["text"] for z in words)
        nums = []
        for z in words:
            raw = _normalize_digits(z["text"]).replace(",", "")
            if re.fullmatch(r"\d{3,6}(?:\.\d{1,2})?", raw):
                try:
                    v = float(raw)
                    if 3500 <= v <= 30000:
                        nums.append((z["x"], v, z["conf"]))
                except ValueError:
                    pass
        if nums:
            rows.append({"y": sum(z["y"] + z["h"] / 2 for z in words) / len(words),
                         "line": line, "nums": nums, "conf": sum(z["conf"] for z in words) / len(words)})
    return sorted(rows, key=lambda r: r["y"])


def _goldbot_geometry_candidates(proc: Image.Image, lang: str, psm: int,
                                  expected_21k: float | None,
                                  rows: list[dict[str, Any]] | None = None) -> list[tuple[float, float]]:
    """Candidates from labelled 21K rows or three mutually consistent karat rows."""
    rows = rows if rows is not None else _goldbot_tsv_rows(proc, lang, psm)
    out: list[tuple[float, float]] = []
    labelled: list[tuple[float, float]] = []
    for row in rows:
        line = _normalize_digits(row["line"]).lower()
        # Require a standalone karat token; substring matching mistakes prices like 216x.
        has_21_label = bool(re.search(r"(?<!\d)21(?!\d)", line)) or "عيار21" in line.replace(" ", "")
        if has_21_label and row["nums"]:
            vals = [v for _, v, _ in row["nums"]]
            plausible = [v for v in vals if 4200 <= v <= 9000]
            mapped = []
            for v in plausible:
                m, _ = _match_karat_to_expected(v, expected_21k)
                if m is not None:
                    mapped.append(m)
            if mapped:
                labelled.append((max(mapped), min(0.99, row["conf"] / 100)))
    # Karat table: three consecutive rows, each with a buy/sell pair. The middle row is 21K.
    pair_rows = []
    for row in rows:
        vals = sorted(v for _, v, _ in row["nums"] if 4200 <= v <= 9000)
        # If twin tables were not split, keep only the two most coherent adjacent values.
        if len(vals) >= 2:
            pairs = []
            for a, b in zip(vals, vals[1:]):
                if 0 < b / a - 1 < 0.12:
                    pairs.append((a, b))
            if pairs:
                pair_rows.append((row["y"], pairs, row["conf"]))
    for i in range(len(pair_rows) - 2):
        r24, r21, r18 = pair_rows[i:i+3]
        # Use the pair with best cross-karat proportional fit.
        for a24, b24 in r24[1]:
            for a21, b21 in r21[1]:
                for a18, b18 in r18[1]:
                    err = max(abs(a24 / a21 - 24/21), abs(a18 / a21 - 18/21),
                              abs(b24 / b21 - 24/21), abs(b18 / b21 - 18/21))
                    if err < 0.025:
                        mid = max(a21, b21)  # higher quote = customer pay side
                        mapped, _ = _match_karat_to_expected(mid, expected_21k)
                        if mapped is not None:
                            conf = min(r24[2], r21[2], r18[2]) / 100
                            out.append((mapped, min(.98, conf * (1 - err * 8))))
    # A complete 24K/21K/18K table is stronger evidence than a possibly misread label.
    return out if out else labelled


def _smart_ocr_photo(img_path: Path, expected_21k: float | None = None, channel_name: str = "") -> dict[str, Any]:
    """Hybrid OCR: multi-region Tesseract + word geometry + consensus, optimized for price tables."""
    try:
        with Image.open(img_path) as im:
            base = im.convert("RGB")
        w, h = base.size
        if w < 10 or h < 10:
            return {"text": "", "val": None, "origin": None, "band": None, "confidence": 0.0}
        # Upscale modest images before making regions; avoid huge memory growth.
        if max(w, h) < 1300:
            scale = min(2.2, 1300 / max(w, h))
            base = base.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        votes: list[tuple[float, float, str, str]] = []
        snippets: list[str] = []
        regions = _goldbot_image_regions(base, channel_name)
        # Two table regions, one OCR pass each. Retry with thresholding only after a complete miss.
        for mode in ("clean",):
            for region_name, region in regions:
                proc = _prepare_ocr_variant(region, mode)
                rows = _goldbot_tsv_rows(proc, "eng+ara", 6)
                if not rows:
                    continue
                txt = "\n".join(row["line"] for row in rows)
                if len(snippets) < 12:
                    snippets.append(" ".join(txt.split())[:240])
                val = _extract_21k_from_text(txt, expected_21k=expected_21k, allow_loose_fallback=False)
                if val is not None:
                    votes.append((val, .68, f"text:{region_name}:{mode}:tsv:eng+ara", txt))
                for gv, gc in _goldbot_geometry_candidates(proc, "eng+ara", 6, expected_21k, rows):
                    votes.append((gv, gc, f"geometry:{region_name}:{mode}:tsv:eng+ara", txt))
        if not votes:
            for region_name, region in regions[:1]:
                proc = _prepare_ocr_variant(region, "binarized")
                rows = _goldbot_tsv_rows(proc, "eng+ara", 6)
                if rows:
                    txt = "\n".join(row["line"] for row in rows)
                    val = _extract_21k_from_text(txt, expected_21k=expected_21k, allow_loose_fallback=False)
                    if val is not None:
                        votes.append((val, .68, f"text:{region_name}:binarized:tsv:eng+ara", txt))
                    for gv, gc in _goldbot_geometry_candidates(proc, "eng+ara", 6, expected_21k, rows):
                        votes.append((gv, gc, f"geometry:{region_name}:binarized:tsv:eng+ara", txt))
        if not votes:
            return {"text": " | ".join(snippets[:4]), "val": None, "origin": None,
                    "band": None, "confidence": 0.0}
        # Cluster readings within 0.35%; require either repeated agreement or strong geometry.
        clusters: list[list[tuple[float, float, str, str]]] = []
        for vote in sorted(votes, key=lambda z: z[0]):
            cluster = next((c for c in clusters if abs(vote[0] - statistics.median(x[0] for x in c)) /
                            max(1.0, statistics.median(x[0] for x in c)) <= .0035), None)
            (cluster if cluster is not None else clusters.append([vote]) or clusters[-1]).append(vote) if cluster is not None else None
        if not clusters:
            clusters = [[v] for v in votes]
        ranked = []
        for c in clusters:
            distinct = len({x[2].split(":")[1] + ":" + x[2].split(":")[2] for x in c})
            score = sum(x[1] for x in c) + min(distinct, 5) * .12
            ranked.append((score, c))
        ranked.sort(key=lambda z: z[0], reverse=True)
        best_score, best = ranked[0]
        val = round(statistics.median(x[0] for x in best), 2)
        confidence = min(.99, best_score / 2.0)
        # Disagreement is a reason to reject, not to select the first plausible number.
        if len(ranked) > 1:
            second = statistics.median(x[0] for x in ranked[1][1])
            if abs(second - val) / max(val, 1) > .012 and len(best) < 2:
                return {"text": " | ".join(snippets[:4]), "val": None, "origin": None,
                        "band": None, "confidence": confidence, "ambiguous": True}
        if len(best) < 2 and not any(x[2].startswith("geometry:") and x[1] >= .75 for x in best):
            return {"text": " | ".join(snippets[:4]), "val": None, "origin": None,
                    "band": None, "confidence": confidence, "ambiguous": True}
        origins = sorted({x[2] for x in best})
        chosen_text = next((x[3] for x in best if x[3]), "")
        origin = "hybrid_table:" + ";".join(origins[:3])
        logger.info("[%s:hybrid_ocr] value=%.2f votes=%d confidence=%.2f origin=%s",
                    channel_name or "tg", val, len(best), confidence, origin[:220])
        return {"text": chosen_text[:1200], "val": val, "origin": origin,
                "band": "multi_region", "confidence": confidence, "votes": len(best)}
    except Exception as exc:
        logger.info("[%s:hybrid_ocr_err] %s", channel_name or "tg", _fmt_exc(exc))
        return {"text": "", "val": None, "origin": None, "band": None, "confidence": 0.0}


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
        return pytesseract.image_to_string(img, config="--psm 6 -l eng")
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
        txt = pytesseract.image_to_string(img, config="--psm 6 -l eng")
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
                txt = pytesseract.image_to_string(img, config=f"--psm 6 -l {lang}")
                if _extract_21k_from_text(txt, expected_21k=expected_21k) is not None:
                    return txt
            except Exception:
                continue
        return ""
    except Exception:
        return ""


async def _fetch_gold_era_async(expected_21k: float | None = None) -> dict[str, Any]:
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
            page.set_default_timeout(15000)

            await page.goto(GOLD_ERA_URL, wait_until="domcontentloaded", timeout=20000)
            try:
                await page.wait_for_selector("table", timeout=6000)
            except Exception:
                pass

            for _ in range(2):
                rows_text = await page.evaluate(
                    """() => {
                        const rows = Array.from(document.querySelectorAll('table tr'));
                        return rows.map(r => (r.innerText || '').replace(/\\t+/g, ' | ').trim()).join('\\n');
                    }"""
                )
                val = _extract_21k_from_text(rows_text, expected_21k=expected_21k)
                if val is not None:
                    logger.info("[gold_era:dom_table] extracted 21K = %.2f", val)
                    return {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": val, "ok": True, "error": None}
                await page.wait_for_timeout(800)

            SHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
            table_loc = page.locator("table").first
            if await table_loc.count() > 0:
                await table_loc.scroll_into_view_if_needed()
                await table_loc.screenshot(path=str(SHOT_PATH))
            else:
                await page.screenshot(path=str(SHOT_PATH), full_page=False)

        ocr_text = await asyncio.to_thread(_ocr_table_fast, SHOT_PATH, expected_21k)
        val = _extract_21k_from_text(ocr_text, expected_21k=expected_21k)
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


async def _fetch_web_sources_isolated(expected_21k: float | None = None) -> list[dict[str, Any]]:
    async def _safe_bullion() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(asyncio.to_thread(fetch_goldbullioneg, expected_21k), timeout=30)
        except Exception as exc:
            err_txt = _fmt_exc(exc)
            return {"source": "goldbullioneg", "url": GOLDBULLION_URL, "karat_21": None, "ok": False, "error": f"isolated_err:{err_txt}"}

    async def _safe_msa() -> dict[str, Any]:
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
            return await asyncio.wait_for(_fetch_gold_era_async(expected_21k), timeout=35)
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
                candidates.append((total_score, msg_id, val, origin))
            if getattr(msg, "photo", None) is not None and len(photo_msgs) < 12:
                photo_msgs.append((idx, msg))

        # Second pass on text messages with loose fallback so channels don't get stuck on OCR
        if not candidates and text_msgs_count > 0:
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
                    candidates.append((sig_score * 2.5 + recency_bonus, msg_id, val, origin))

        image_priority_channels = ("omar_reda_telegram", "younan_telegram", "mahmoud_heaba_telegram")
        if candidates and cfg.name not in image_priority_channels:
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

        if photo_msgs and (text_msgs_count < 10 or cfg.name in ("omar_reda_telegram", "younan_telegram", "mahmoud_heaba_telegram")):
            cfg.photo_shot_path.parent.mkdir(parents=True, exist_ok=True)
            ocr_deadline = time.monotonic() + 20.0
            for idx, msg in photo_msgs[:10]:
                if time.monotonic() >= ocr_deadline:
                    break
                downloaded_path: Path | None = None
                msg_id = int(getattr(msg, "id", 0) or 0)
                try:
                    downloaded = await asyncio.wait_for(
                        client.download_media(msg, file=str(cfg.photo_shot_path)),
                        timeout=4,
                    )
                    if downloaded:
                        downloaded_path = Path(downloaded)
                        rem = max(1.0, min(10.0, ocr_deadline - time.monotonic()))
                        ocr_res = await asyncio.wait_for(
                            asyncio.to_thread(_smart_ocr_photo, downloaded_path, expected_21k, cfg.name),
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
                                "tg_ocr_confidence": ocr_res.get("confidence"),
                                "tg_ocr_votes": ocr_res.get("votes", 0),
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

        # Image-first channels fall back to caption/text only when table reading fails.
        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
            best_score, best_msg_id, best_val, best_origin = candidates[0]
            logger.info("[%s] image OCR missed; using text fallback %.2f (msg_id=%d)",
                        cfg.name, best_val, best_msg_id)
            return {
                "source": cfg.name, "url": cfg.url, "tg_channel": cfg.entity,
                "tg_msg_id": best_msg_id, "karat_21": best_val,
                "tg_extract_origin": "text_fallback:" + best_origin,
                "tg_price_side": "higher_of_pair", "ok": True, "error": None,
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


async def _fetch_telegram_sources_async(expected_21k: float | None = None) -> list[dict[str, Any]]:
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
                            _fetch_telegram_channel_async(client, cfg, expected_21k=expected_21k),
                            timeout=32,
                        )
                    except Exception as exc:
                        err_txt = _fmt_exc(exc)
                        logger.warning(
                            "[%s] isolated timeout/error: %s",
                            cfg.name,
                            err_txt,
                        )
                        return {
                            "source": cfg.name,
                            "url": cfg.url,
                            "tg_channel": cfg.entity,
                            "karat_21": None,
                            "ok": False,
                            "error": f"isolated_err:{err_txt}",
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
                await asyncio.wait_for(client.disconnect(), timeout=5)
            except Exception:
                pass
    except Exception as exc:
        err_txt = _fmt_exc(exc)
        logger.warning("[telegram] client error: %s", err_txt)
        return [
            {
                "source": cfg.name,
                "url": cfg.url,
                "tg_channel": cfg.entity,
                "karat_21": None,
                "ok": False,
                "error": err_txt,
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

    global_ref = await asyncio.to_thread(_fetch_global_expected_21k)
    expected_21k: float | None = global_ref.get("expected_21k") if global_ref.get("ok") else None

    web_task = asyncio.create_task(_fetch_web_sources_isolated(expected_21k=expected_21k))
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
        ]

    if isinstance(tg_res, list):
        tg_quotes = tg_res
    else:
        err = str(tg_res)
        tg_quotes = [
            {"source": cfg.name, "url": cfg.url, "tg_channel": cfg.entity, "karat_21": None, "ok": False, "error": err}
            for cfg in TELEGRAM_SOURCES
        ]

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

    quotes = [*web_quotes, *normalized_tg_quotes]
    valid_vals = [
        float(q["karat_21"])
        for q in quotes
        if q.get("ok") and isinstance(q.get("karat_21"), (int, float))
    ]
    sources_ok = len(valid_vals)

    if valid_vals:
        k21 = _compute_trimmed_mean(valid_vals)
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
        "prices": prices,
        "debug_quotes": quotes,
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
    asyncio.run(main(OUTPUT_PATH))
    sys.stdout.flush()
    sys.stderr.flush()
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
        logger.info("gold_bot.py check OK (sources=%d telegram=%d)", 3 + len(TELEGRAM_SOURCES), len(TELEGRAM_SOURCES))
    else:
        run_bot(args.output)
