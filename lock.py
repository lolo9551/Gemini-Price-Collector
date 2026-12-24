"""Locks prices.json with a password, so that only its owner can read the prices. The bot itself knows nothing of it.

python lock.py open  prices.json   before the bot runs: makes the file readable again
python lock.py close prices.json   after the bot ran: locks it
python lock.py hide  -             prints the bot's log, line by line as it comes in, without its numbers (the logs of a public repository are public)

The password is the repository secret PRICE_PASSWORD (Settings > Secrets and variables > Actions). Without it the file
stays as it is, but a file that is already locked is never replaced by an open one.
AES-256 (openssl) with a key made by PBKDF2, and HMAC-SHA256 to notice a wrong password or a changed file.
index.html opens the same format in the browser.
"""
import base64, hashlib, hmac, io, json, os, re, subprocess, sys

ROUNDS = 600000
SHORTEST = 16


def password():
    p = os.environ.get("PRICE_PASSWORD", "").strip()
    if p and len(p) < SHORTEST:
        raise SystemExit(f"PRICE_PASSWORD is too short: use {SHORTEST} characters or more.")
    return p


def openssl(data, word, *way):
    return subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", str(ROUNDS), "-md", "sha256", "-pass", "env:LOCK_WORD", *way],
                          input=data, capture_output=True, check=True, env={**os.environ, "LOCK_WORD": word}).stdout


def seal(data, word):
    # openssl takes the first 48 bytes for its key and start value, the next 16 are left out, and the last 32 are for the seal
    return hmac.new(hashlib.pbkdf2_hmac("sha256", word.encode(), data[8:16], ROUNDS, 96)[64:], data, "sha256").hexdigest()


def is_locked(text):
    try:
        return json.loads(text).get("locked") == 1
    except (ValueError, AttributeError):
        return False


def close(text, word):
    data = openssl(text.encode(), word, "-salt")
    return json.dumps({"locked": 1, "data": base64.b64encode(data).decode(), "seal": seal(data, word)}) + "\n"


def unlock(text, word):
    """The open text. ValueError: wrong password, or the file was changed."""
    j = json.loads(text)
    data = base64.b64decode(j["data"])
    if not hmac.compare_digest(seal(data, word), j["seal"]):
        raise ValueError("wrong password for prices.json")
    return openssl(data, word, "-d").decode()


KEEP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:,\d+)?|ok=\d+/\d+|HTTP(?:Error)?(?: Error)?[ :]*\d{3}(?!\d)|(?i:status)\W{0,3}\d{3}(?!\d)|\b21K\b|line \d+", re.M)
NUMBER = re.compile(r"\d(?:[\d.,٫٬،]*\d)?")


def hide(text):
    out, at = [], 0
    for m in KEEP.finditer(text):
        out += [NUMBER.sub("#", text[at:m.start()]), m[0]]
        at = m.end()
    return "".join(out) + NUMBER.sub("#", text[at:])


def main(do, path):
    if do == "hide" and path == "-":
        for line in io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace"):
            print(hide(line), end="", flush=True)
        return
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    if do == "hide":
        sys.stdout.write(hide(text))
        return
    word = password()
    if do == "open" and is_locked(text):
        if not word:
            raise SystemExit("prices.json is locked and the secret PRICE_PASSWORD is missing. Nothing was changed.")
        try:
            text = unlock(text, word)
        except ValueError:                 # the password was changed: the bot starts without its last prices
            print("prices.json was locked with another password: starting without the last prices.")
            text = "{}\n"
    elif do == "close" and word and not is_locked(text):
        text = close(text, word)
        print("prices.json is locked.")
    elif do == "close" and not word:
        print("PRICE_PASSWORD is not set yet: prices.json stays open.")
    else:
        return
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


if __name__ == "__main__":
    main(*sys.argv[1:3])
