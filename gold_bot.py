import asyncio
import json
import logging
import os
import re
import statistics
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
ELAMANA_TG_ENTITY = "elamanaAm"

OUTPUT_PATH = Path("prices.json")
SHOT_PATH = Path("/tmp/gold_era_table.png")
TG_SHOT_PATH = Path("/tmp/elamana_tg.jpg")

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
    # إزالة أحرف التشكيل والفواصل غير المرئية الشائعة في رسائل تليجرام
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

    # 1) صيغ البيع / sell لعيار 21 (المعيار الموحّد)
    sell_patterns = [
        r"(?:البيع|بيع|sell)\s*[:：]?\s*(?:local\s*gold\s*)?عيار\s*21\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(?:local\s*gold\s*)?عيار\s*21\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(?:local\s*gold\s*21|21\s*[kK]|21k|c21)\D{0,45}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
        r"(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)\D{0,30}(?:local\s*gold\s*21|عيار\s*21|21\s*[kK]|21k)",
    ]
    for pat in sell_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val = _clean_num(m.group(1))
            if val is not None and 1500.0 <= val <= 25000.0:
                return round(val, 2)

    # 2) بديل الشراء / buy لعيار 21 إذا لم يتوفر سعر بيع صريح
    buy_patterns = [
        r"(?:الشراء|شراء|buy)\s*[:：]?\s*(?:local\s*gold\s*)?عيار\s*21\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
    ]
    for pat in buy_patterns:
        for m in re.finditer(pat, s, flags=re.IGNORECASE):
            val = _clean_num(m.group(1))
            if val is not None and 1500.0 <= val <= 25000.0:
                return round(val, 2)

    # 3) احتياطي: اشتقاق عيار 21 من عيار 24 إذا لم يرد 21 صراحة
    k24_patterns = [
        r"(?:البيع|بيع|sell|الشراء|شراء|buy)?\s*[:：]?\s*(?:local\s*gold\s*)?(?:عيار\s*24|24\s*[kK]|24k)\D{0,30}(\d{1,2}(?:[.,٬]\d{3})*(?:\.\d{1,2})?)",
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

    # 1) فحص سطري مباشر
    for line in cleaned_text.splitlines():
        norm_line = _normalize_digits(line)
        if any(k in norm_line.lower() for k in ("21", "24", "عيار", "sell", "buy", "egp", "جنيه")):
            val = _extract_21k_from_segment(line)
            if val is not None:
                return val

    # 2) فحص النص المدمج
    val = _extract_21k_from_segment(cleaned_text)
    if val is not None:
        return val

    # 3) مستخرج مرن أخير: أي رقم سعر واقعي (3500 - 9500) في نص يحمل إشارات تسعير واضحة
    norm_all = _normalize_digits(cleaned_text).lower()
    if any(k in norm_all for k in ("البيع", "الشراء", "عيار", "21", "جنيه", "egp")):
        nums: list[float] = []
        for m in re.finditer(r"\b(\d{4}(?:[.,٬]\d{3})?(?:\.\d{1,2})?)\b", norm_all):
            num = _clean_num(m.group(1))
            if num is not None and 3500.0 <= num <= 9500.0:
                nums.append(round(num, 2))
        if nums:
            # غالباً سعر البيع لعيار 21 يكون ضمن القيم المتوسطة/الأعلى من الشراء
            return max(nums)

    return None


def _fetch_html(url: str, timeout: int = 15) -> str:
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
            page.set_default_timeout(20000)

            await page.goto(GOLD_ERA_URL, wait_until="domcontentloaded", timeout=25000)
            try:
                await page.wait_for_selector("table", timeout=8000)
            except Exception:
                pass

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

            await page.wait_for_timeout(1500)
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


def _message_score(txt: str) -> int:
    cleaned = _strip_contact_noise(_normalize_digits(txt))
    low = cleaned.lower()
    score = 0
    if "الأسعار" in cleaned or "اسعار" in cleaned:
        score += 4
    if "البيع" in cleaned or "بيع" in cleaned or "sell" in low:
        score += 5
    if "الشراء" in cleaned or "شراء" in cleaned or "buy" in low:
        score += 3
    if "عيار" in cleaned:
        score += 3
    if "21" in cleaned:
        score += 5
    if "24" in cleaned:
        score += 2
    if "جنيه" in cleaned or "egp" in low:
        score += 2
    return score


async def _fetch_elamana_async() -> dict[str, Any]:
    api_id_raw = (os.getenv("TG_API_ID") or "").strip()
    api_hash = (os.getenv("TG_API_HASH") or "").strip()
    raw_session = os.getenv("TG_SESSION") or ""
    session_str = "".join(raw_session.split())

    if not api_id_raw or not api_hash or not session_str:
        return {"source": "elamana_telegram", "url": ELAMANA_TG_URL, "karat_21": None, "ok": False, "error": "secrets_not_configured"}

    if TelegramClient is None or StringSession is None:
        return {"source": "elamana_telegram", "url": ELAMANA_TG_URL, "karat_21": None, "ok": False, "error": "telethon_not_installed"}

    try:
        api_id = int(api_id_raw)
        logger.info("[elamana_telegram] session_len=%d", len(session_str))
        client = TelegramClient(StringSession(session_str), api_id, api_hash)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                return {"source": "elamana_telegram", "url": ELAMANA_TG_URL, "karat_21": None, "ok": False, "error": "session_unauthorized"}

            entity = await client.get_entity(ELAMANA_TG_ENTITY)
            messages = await client.get_messages(entity, limit=60)

            candidates: list[tuple[float, int, float]] = []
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
                val = _extract_21k_from_text(txt)
                if val is not None:
                    sig_score = _message_score(txt)
                    msg_id = int(getattr(msg, "id", 0) or 0)
                    recency_bonus = max(0.0, 25.0 - (idx * 0.4))
                    total_score = sig_score * 2.5 + recency_bonus
                    candidates.append((total_score, msg_id, val))
                elif getattr(msg, "photo", None) is not None and len(photo_msgs) < 3:
                    photo_msgs.append((idx, msg))

            if candidates:
                candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
                best_val = candidates[0][2]
                logger.info("[elamana_telegram] extracted 21K = %.2f (text_msgs=%d)", best_val, text_msgs_count)
                return {"source": "elamana_telegram", "url": ELAMANA_TG_URL, "karat_21": best_val, "ok": True, "error": None}

            TG_SHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
            for idx, msg in photo_msgs:
                try:
                    downloaded = await client.download_media(msg, file=str(TG_SHOT_PATH))
                    if downloaded:
                        ocr_txt = await asyncio.to_thread(_ocr_table_fast, Path(downloaded))
                        val = _extract_21k_from_text(ocr_txt)
                        if val is not None:
                            logger.info("[elamana_telegram:ocr] extracted 21K = %.2f (idx=%d)", val, idx)
                            return {"source": "elamana_telegram", "url": ELAMANA_TG_URL, "karat_21": val, "ok": True, "error": None}
                except Exception:
                    continue

            logger.info("[elamana_telegram] no_21k (msgs=%d, text_msgs=%d, photos=%d)", len(messages), text_msgs_count, len(photo_msgs))
            return {"source": "elamana_telegram", "url": ELAMANA_TG_URL, "karat_21": None, "ok": False, "error": "karat_21_not_found_in_tg"}
        finally:
            await client.disconnect()
    except Exception as exc:
        logger.warning("[elamana_telegram] error: %s", exc)
        return {"source": "elamana_telegram", "url": ELAMANA_TG_URL, "karat_21": None, "ok": False, "error": str(exc)}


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


def _load_previous_prices() -> dict[str, Any] | None:
    if not OUTPUT_PATH.exists():
        return None
    try:
        return json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


async def main() -> None:
    previous = _load_previous_prices()

    q_bullion = fetch_goldbullioneg()
    q_msa = fetch_msagold()

    era_task = asyncio.wait_for(_fetch_gold_era_async(), timeout=35)
    tg_task = asyncio.wait_for(_fetch_elamana_async(), timeout=30)
    results = await asyncio.gather(era_task, tg_task, return_exceptions=True)

    q_era = (
        results[0]
        if isinstance(results[0], dict)
        else {"source": "gold_era", "url": GOLD_ERA_URL, "karat_21": None, "ok": False, "error": str(results[0])}
    )
    q_tg = (
        results[1]
        if isinstance(results[1], dict)
        else {"source": "elamana_telegram", "url": ELAMANA_TG_URL, "karat_21": None, "ok": False, "error": str(results[1])}
    )

    quotes = [q_bullion, q_msa, q_era, q_tg]
    valid_vals = [q["karat_21"] for q in quotes if q["ok"] and isinstance(q["karat_21"], (int, float))]
    sources_ok = len(valid_vals)

    if valid_vals:
        k21 = _compute_trimmed_mean([float(v) for v in valid_vals])
        prices = _derive_karats(k21)
        source_mode = "local_trimmed_mean" if sources_ok >= 2 else "single_source"
    elif previous and isinstance(previous.get("prices"), dict) and previous["prices"].get("21"):
        k21 = float(previous["prices"]["21"])
        prices = previous["prices"]
        source_mode = "cached_fallback"
    else:
        k21 = 0.0
        prices = _derive_karats(0.0)
        source_mode = "no_data"

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "indicative_only": True,
        "source_mode": source_mode,
        "sources_ok": sources_ok,
        "sources_total": len(quotes),
        "global_ref_21": None,
        "spread_pct": None,
        "prices": prices,
        "debug_quotes": quotes,
    }

    OUTPUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    logger.info("Wrote %s | mode=%s | ok=%d/%d | 21K=%.2f", OUTPUT_PATH, source_mode, sources_ok, len(quotes), k21)


def run_bot(output_path: str | Path = "prices.json") -> None:
    global OUTPUT_PATH
    OUTPUT_PATH = Path(output_path)
    asyncio.run(main())


if __name__ == "__main__":
    run_bot()
