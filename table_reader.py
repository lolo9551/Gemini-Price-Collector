"""Reads the 24K, 21K and 18K lines of a shop's price picture by the shapes of its digits.
Copied unchanged from collector.py of gold-test, so that both bots read the same picture in the same way.
A price is taken only when the three lines fit each other to 2 EGP."""
import io, re, statistics

LIMITS = {                        # sensible range, distance from the middle, buy-sell gap
    "gold":   {"low": 2000, "high": 30000, "far": 0.015, "gap": 0.03, "digits": 0},
    "silver": {"low": 20,   "high": 1000,  "far": 0.04,  "gap": 0.08, "digits": 2},
}
GRID_W, GRID_H = 10, 14
WIDE = 900                        # every picture is first brought to this width
SHAPES = {                        # digit, width/height, how full each small square is
    "black": [
        ("0", 0.655, "00378973001489999951289954898369960049967994002898898300189999820017998982001799898200189979940028986996004995289943898314898899510036997400"),
        ("1", 0.628, "00028971001258998200699999820099879982006622898200000289820000028982000002898200000289820000028982000002898200133589953238899999883899999998"),
        ("2", 0.695, "00478883001499999941289844898249930049942651003994010000598300000289710000279930000389830000389830000389830000389973222289999888877999999997"),
        ("3", 0.674, "01478874101699889962499633699448710028951210003894000046896200028998200001689962000000389644200007999961001898699522699627998899720157898510"),
        ("4", 0.748, "00000588200000489830000179983000049998300018879830017952883004981288301795028830598103993089988899969999999999354557997300000399300000028820"),
        ("5", 0.688, "17999999612899999961289622221028930000003894222000499999984159998899833664125997000000189822100017988861002797799633699537998899520168998510"),
        ("6", 0.694, "00268974100389999951179853798349950016736983000000898356641099999999619998758995898300189879810008995994001898289832599603898889620037998510"),
        ("7", 0.721, "89999999978999999999222222599700000058940000017972000004993000001797100000489410000189810000049940000017981000003994000001797200000299300000"),
        ("8", 0.681, "00589984101599879961389621599339930029952894003993169866896101899999201599889951698500299699600007998972000798599622699727998899630158998510"),
        ("9", 0.699, "01689862002699889830699524897299610049949960001896997200399759974689982799999999005765289700000028965630004994798424897237987898300268986200"),
    ],
    "single": [
        ("0", 0.714, "00158862000289999840089977998149960059957993002997899100199999900018999990001899899100199979920029985996005995199966999103999999300037996200"),
        ("1", 0.648, "00159980000389999000799999910069869991001202999100000199910000029991000001999100000199900000019991000002999100355699965479999999997999999999"),
        ("2", 0.69, "02699998304999999992399434999702200029990000003999000000499500000199920000179950000189960000189980000089981000069996333269999999998999999999"),
        ("3", 0.643, "02589973106899999982597645999501100069960000008994000347996000499997000026789993000001799700000049990100006998386557999589999999612478975300"),
        ("4", 0.786, "00059920000029980000006995000000899100000299700000049930682007980199302995029930599536996289999999988999999997122225994000000399200000039920"),
        ("5", 0.649, "29999999943999999994399955454039990000003999000000399977631029999999810233469997000000599900000039990000006999385447999589999999714689987300"),
        ("6", 0.689, "00058999500179999960059963231029960000006993000000799899983099999999929982003997998100089989810008997994002998399855899404999999600027997300"),
        ("7", 0.691, "79999999988999999998344446999300000499600000199910000059940000029980000006994000002998100000799600000089930000029992000004998000000599500000"),
        ("8", 0.722, "00379974000499999960199933899119970069931999207980049997983000699994000389899960499702799679920039998992002999799843899718999999810158998510"),
        ("9", 0.703, "00599982001899999950699733899289900039959970002997998000289979940049992999999997028999799500111049920000007981012227995007999995000689873000"),
    ],
    "color": [
        ("0", 0.699, "00378984000499999950299622699359910029967980000998898000089899700007989970000798998000089889800009976992002994399633798106999999200048997200"),
        ("1", 0.614, "00038950000289996000699999600054339960000003996000000399600000039960000003996000000399600000039960000003996000033599833179999999986999999998"),
        ("2", 0.659, "04699986006999999980685458999210000099940000009993000002998100002799400000799700000799800000699820000799410000699843443299999999996889899988"),
        ("3", 0.652, "04899996106999999970442223999200000089920000009980002247994006999994000366789970000001899600000039980000004998743334899599999999602689986200"),
        ("4", 0.741, "00004999200001899930000598993000399399300079429930029802993006930299303970029930793002993099999999986666689986000002993000000299300000017820"),
        ("5", 0.648, "39999999804999999991499433333049910000004990000000499766630049999999701433469996000000499800000019990000003997743334899399999999502699986200"),
        ("6", 0.665, "00159999600189999991189832233049920000007980000000997467761099999999929994115997997000089999800008997991000898499633699407999999600057886300"),
        ("7", 0.673, "89999999989999999999344444799700000079930000029970000006993000003999000000799500000299910000069960000029991000007996000002999200000498500000"),
        ("8", 0.687, "01489986100799999981499511599469920029944996005992189976995001799995000389899960399712899489910019989970000899899412499639999999810168997510"),
        ("9", 0.67, "01588985001899999970699422699489800019979960000899998000089979962369992899999999015776389800000008960000004993233234997049999997101699974000"),
    ],
}


def in_range(metal, value):
    return LIMITS[metal]["low"] <= value <= LIMITS[metal]["high"]


def two_sides(prices):
    """The higher price is always what you pay, the lower what you get."""
    if not prices:
        return None
    pay, get = max(prices), min(prices)
    return {"pay": pay, "get": get if get < pay else None}


def fit_exactly(k):
    """24K, 21K and 18K, each with the same count of prices, fit each other to 2 EGP."""
    return all(len(k.get(n, ())) == len(k[21]) and all(abs(b * n / 21 - x) <= 2 for b, x in zip(sorted(k[21]), sorted(k[n]))) for n in (24, 18))


def blobs(mask, width, height):
    """Joined dots of the mask as [left, top, right, bottom, dots]."""
    seen, out = bytearray(mask), []
    for start in range(len(seen)):
        if not seen[start]:
            continue
        seen[start] = 0
        stack, dots = [start], []
        while stack:
            p = stack.pop()
            dots.append(p)
            x = p % width
            for q in (p - width, p + width, p - 1 if x else -1, p + 1 if x < width - 1 else -1):
                if 0 <= q < len(seen) and seen[q]:
                    seen[q] = 0
                    stack.append(q)
        if len(dots) >= 6:
            xs, ys = [p % width for p in dots], [p // width for p in dots]
            out.append([min(xs), min(ys), max(xs) + 1, max(ys) + 1, dots])
    return out


def shape(blob, width):
    """The blob drawn on a small grid: how full each square is, 0 to 9."""
    x0, y0, x1, y1, dots = blob
    w, h = x1 - x0, y1 - y0
    full = {}
    for p in dots:
        full[(p % width - x0, p // width - y0)] = 1
    out = []
    for gy in range(GRID_H):
        for gx in range(GRID_W):
            hit = n = 0
            for sy in range(3):
                for sx in range(3):
                    px = int((gx + (sx + .5) / 3) * w / GRID_W)
                    py = int((gy + (sy + .5) / 3) * h / GRID_H)
                    hit += full.get((px, py), 0)
                    n += 1
            out.append(hit)
    return out


def digit(blob, width, kind):
    """The digit whose saved shape is nearest, or '?' if none is clearly near."""
    s, wide = shape(blob, width), (blob[2] - blob[0]) / (blob[3] - blob[1])
    near = {}
    for d, ratio, saved in SHAPES[kind]:
        far = sum(abs(a - int(b)) for a, b in zip(s, saved)) / (9 * len(s)) + abs(wide - ratio) * 0.5
        near[d] = min(far, near.get(d, 9))
    (best, d), (second, _) = sorted((v, k) for k, v in near.items())[:2]
    return d if best < 0.20 and second - best > 0.015 else "?"


def rows_of_numbers(mask, width, height, kind):
    """Every line of the picture as [(left, number), ...] from left to right."""
    all_blobs = blobs(mask, width, height)
    tall = [b for b in all_blobs if 0.015 * width < b[3] - b[1] < 0.08 * width and b[2] - b[0] < b[3] - b[1]]
    small = [b for b in all_blobs if b[3] - b[1] <= 0.02 * width and b[2] - b[0] <= 0.02 * width]
    lines = []
    for b in sorted(tall, key=lambda b: (b[1] + b[3]) / 2):
        mid = (b[1] + b[3]) / 2
        if lines and mid - lines[-1][0] < (b[3] - b[1]) * 0.35:
            lines[-1][1].append(b)
        else:
            lines.append((mid, [b]))
    out = []
    for mid, line in lines:
        line.sort()
        numbers, text, last = [], "", None
        for b in line:
            h = b[3] - b[1]
            dot = last and b[0] - last[2] < h and any(
                last[2] - 2 <= s[0] and s[2] <= b[0] + 2 and abs(s[3] - b[3]) < h * .15
                and h * .1 < min(s[2] - s[0], s[3] - s[1]) and s[3] - s[1] < h * .35 for s in small)
            if dot:
                text += "."
            elif last and (b[0] - last[2] > h * 0.55 or not 0.8 < h / (last[3] - last[1]) < 1.25):
                numbers.append((left, text))
                text = ""
            if not text:
                left = b[0]
            text += digit(b, width, kind)
            last = b
        numbers.append((left, text))
        out.append((mid, [(x, float(t)) for x, t in numbers if re.fullmatch(r"\d{2,7}(\.\d\d?)?", t)]))
    return out


def table_prices(numbers, single=False, card=False):
    """Finds the 24K, 21K and 18K lines among (line, left, number)."""
    lines = []
    for y, x, n in sorted(numbers):
        if lines and y - lines[-1][0] < 10:
            lines[-1][1].append(n)
        else:
            lines.append((y, [n]))
    gold = [(y, sorted(x for x in ns if in_range("gold", x))) for y, ns in lines]
    if single:                           # one price a line: all three lines must fit each other
        gold = [(y, ns[0]) for y, ns in gold if len(ns) == 1]
        for (_, a), (_, b), (_, c) in zip(gold, gold[1:], gold[2:]):
            if abs(b * 24 / 21 - a) <= 2 and abs(b * 18 / 21 - c) <= 2:
                return {"gold": {"pay": b, "get": None}}
        return {}
    gold = [(y, ns) for y, ns in gold if len(ns) == 2]
    if card:                             # the card of "Gold 2 Today" has its lines in the order 21, 18, 24
        return next(({"gold": two_sides(b)} for (_, b), (_, c), (_, a) in zip(gold, gold[1:], gold[2:])
                     if fit_exactly({21: b, 18: c, 24: a}) and 0 < b[1] / b[0] - 1 < LIMITS["gold"]["gap"]), {})
    for (_, a), (_, b), (last, c) in zip(gold, gold[1:], gold[2:]):
        if all(abs(n * 24 / 21 - x) <= 2 and abs(n * 18 / 21 - z) <= 2 for x, n, z in zip(a, b, c)) \
                and 0 < b[1] / b[0] - 1 < LIMITS["gold"]["gap"]:
            out = {"gold": two_sides(b)}
            s = next((sorted(ns) for y, ns in lines if y > last and len(ns) == 2), [])
            if s and all(in_range("silver", x) for x in s) and 0 < s[1] / s[0] - 1 < LIMITS["silver"]["gap"]:
                out["silver"] = two_sides(s)
            return out
    return {}


def picture_prices(data, single=False, card=False):
    """The 24K, 21K and 18K lines must fit each other, else nothing is taken."""
    from PIL import Image
    img = Image.open(io.BytesIO(data)).convert("RGB")
    img = img.resize((WIDE, round(img.height * WIDE / img.width)), Image.LANCZOS)
    w, h = img.size
    if not 0.4 < w / h < 2.5:
        return {}
    raw = img.tobytes()
    px = list(zip(raw[::3], raw[1::3], raw[2::3]))
    color = [bytearray((r > 120 and g < 95 and b < 95) or (r < 95 and 75 < g < 170 and b < 120) for r, g, b in px)]
    black = (bytearray(r < dark and g < dark and b < dark for r, g, b in px) for dark in (125, 100, 150, 80, 60, 170))
    for kind, looks in ((("single", black),) if single else (("black", black),) if card else (("color", color), ("black", black))):
        spots = []                           # [line, left, numbers read there so far]
        for mask in looks:
            for y, row in rows_of_numbers(mask, w, h, kind):
                for x, n in row:
                    spot = next((s for s in spots if abs(s[0] - y) < 8 and abs(s[1] - x) < 8), None)
                    if not spot:
                        spots.append(spot := [y, x, []])
                    spot[2].append(n)
            found = table_prices([(y, x, statistics.mode(ns)) for y, x, ns in spots], single, card)
            if found:
                return found
    return {}
