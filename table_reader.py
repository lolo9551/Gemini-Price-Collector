"""Reads the 24K, 21K and 18K lines of a shop's price picture by the shapes of its digits.
Copied unchanged from collector.py of gold-test, so that both bots read the same picture in the same way.
A price is taken only when the three lines fit each other to 2 EGP."""
import io, re, statistics
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")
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
    # the two designs of Yousif: dark digits on white, and thick white digits on black
    "yousif": [
        ("0", 0.638, "00379974000599999950199822899148950049957992002997899200199899920019999991001999899200199869930028974995004994199822899105999998500037997300"),
        ("1", 0.442, "00000199990000289999002799999968999999999998449999852003999900000399990000039999000003999900000399990000039999000003999900000399990000039999"),
        ("2", 0.649, "00479984100699999981389833699668820009971330000997000000598400000499910000598930000699820000699820000699810000299975555569999999989888888888"),
        ("3", 0.655, "01689975001798799930379423887146900068930000018881000057983000019743000001348782000000399500000006987770001796398633896317697589300045941500"),
        ("4", 0.7, "00000499200000199920000079992000049999200029969920007963992004981399202993039920698224994299999999999999999999111113993100000399200000029920"),
        ("5", 0.652, "03999999910699999991079944444009960000000995454000199999994039996699921460004996000000099900000009997990002996499723899208999999600148997300"),
        ("6", 0.647, "00268985100499999980199832699349930005427990000000899489962099999999819996104995899200089879910008994994000998199842699405999999700036898410"),
        ("7", 0.66, "99999999999999999999666666899600000199600000089910000029950000008980000003995000000799000000199500000059930000007990000000999000000099900000"),
        ("8", 0.631, "01478873000699999960399722899259920049944993004992089966996001899997101898668981799200299699800008989990000898699600699618999999800148998410"),
        ("9", 0.625, "00579963000899999950499433899179900039959990000998799000199949930169990899799999014998499900000009964660003994299735899008999999300147975100"),
    ],
    "yousif white": [
        ("0", 0.874, "00379983000399999940189977999149990089956996006997899600699999950059999995005999899600699869960069964998008994199966999104999999300048997300"),
        ("1", 0.773, "00059991000169999200699999910099999991008738999100100899910000089991000008999100000899910000089991000009999100666999976689999999996988888888"),
        ("2", 0.891, "00379985100799999991399977999669950189981362007999000002999600001899920001899950002899930002899920002899931221799999999989999999998998888887"),
        ("3", 0.848, "00379975000599999970299857999426840099950010019994000258997000049999100003699992000001899713400069998993008998599967999517999999710047996400"),
        ("4", 0.955, "00001999400000699950000499995000189999500059869950029926995008940699504970069950897558998599999999998888899998000007995000000799400000079940"),
        ("5", 0.897, "07999999940799999994099988888309970000000996266400299899997039998999941475018998000000699900200069998994019996699968999317999999400047886200"),
        ("6", 0.87, "00168985000289999970079975899439980035316996000000899559983099999999929999549997999600599979950039995997005998299965999404999999700047998500"),
        ("7", 0.891, "99999999999999999998999999999600000199930000089970000059981000019995000006999100001999600000699940000079992000019999000005999900000699980000"),
        ("8", 0.91, "00488986100599999981299832799549970049963998206995089987997101999999200699899992699702899789930049999994004998699844899627999999600168997400"),
        ("9", 0.886, "01599995001799999950599834999289960079959994006999999600799969997799992999999999026663699700000069950233019992289836998008999998100279996200"),
    ],
    # the date and time under the card of "Gold 2 Today" (its 9 is the 6 turned around: no picture with a 9 was at hand)
    "time": [
        ("0", 0.735, "01599995100899999980399733899379920029968990000997898000089899700007999970000799898000089889800009977992002996399855899307999999700057997400"),
        ("1", 0.496, "00002589960026999999379999999989996699993651019999000001999900000199990000019999000001999900000199990000019999000001999900000199990000018998"),
        ("2", 0.665, "58999996208999999980333335899600000049970000003997000001799300000599800000499820000499810000599720000599800000599931232099999999989999999998"),
        ("3", 0.662, "58999997208999999981233334899400000059960000006994003336997003999999300289999961000001699600000039980000004998564346999699999999815679997510"),
        ("4", 0.757, "00089800000039960000006993000000896000000399400000079900244009970069803994007980699100798089966699949999999999566666999600000089800000008980"),
        ("5", 0.685, "49999999945999999995698656445269600000006960000000698666651079999999936996668997000000289900000007990000002898564335899599999999604667997510"),
        ("6", 0.719, "00489999820499999993299843333169910000007970000000898678751089999999938996447996896000089879700007996981000898299843799503999999800036997500"),
        ("7", 0.655, "89999999989999999999566666899900000049960000017991000005996000000899300000499700000199920000049970000007995000005997100000899400000077810000"),
        ("8", 0.757, "03799997202999999991599633699669900009966992002996299833899206999999601899669970699300399699900008989970000899799733799619999999910268998620"),
        ("9", 0.719, "00579963000899999930599734899289800018969970000797898000069869974469983999999998015787689800000007970000001996133334899239999999402899998400"),
    ],
    # the age of a post in the Facebook app on the phone, like "6h" or "26m": the font Roboto
    "age": [
        ("0", 0.604, "00469964000598667960396000069469300003988930000099993000009999300000999930000099993000009989300001996930000397296000069405986679600036896400"),
        ("1", 0.392, "00002335892368999999999643799941000069990000006999000000699900000069990000006999000000699900000069990000006999000000699900000069990000006999"),
        ("2", 0.673, "01369863000897669950495000099079100006903300000690000000098000000069300000069300000039600000069300000049600000039600000039933333336999999999"),
        ("3", 0.623, "01368863100698668960494000059346100002960000000295000000278100046898200004669950000000159400000000975600000098593000039508986679600136886410"),
        ("4", 0.725, "00000189000000089900000039890000019569000006906900004930690000960069000691006900293000690089666689666666668966000000690000000069000000006900"),
        ("5", 0.615, "06999999930986666662096000000019400000003930000000398999960059833379700210000794000000049600000003996600000496793000079418976689600146986300"),
        ("6", 0.615, "00034696000059976300059600000029600000005930000000895899961099953349819940000595990000039999100000997930000397296000069403986689600026896400"),
        ("7", 0.667, "99999999993333333397000000039300000008700000005950000000881000000294000000088000000049400000009910000003950000000781000000495000000088100000"),
        ("8", 0.604, "00368964100698668980396000069569300003964940000595178310388100799996100697335960594000049699200000999920000099694000049808976679810146996410"),
        ("9", 0.615, "00469862000797669930594000089199100005959900000396990000039979300005993983124897039999959600033205940000000791000000694000467994000069643000"),
        ("m", 1.359, "61783048619699949995980299508694008900489100660009900066000990006600099000660009900066000990006600099000660009900066000990006600099000660009"),
        ("h", 0.556, "99000000009900000000990000000099000000009905999940998733499399500004989910000399990000039999000003999900000399990000039999000003999900000399"),
        ("d", 0.582, "00000000990000000099000000009900003200990049998399069733489939600001996930000099993000009989300000996930000099296000039904976668990026985256"),
        ("w", 1.316, "93006600396300660036650088005656028920653703663063390366309319264461910736336370063911936006780095600396006930039600693002930039200093003800"),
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


def karats(price, k):
    """Keeps what a page shows for each karat beside its 21K price, for the log of all karats (karats.py): {"24": [pay, get], ...}.
    get is None where only one price is shown. Nothing is calculated."""
    return dict(price, k={str(n): [max(k[n]), min(k[n]) if min(k[n]) < max(k[n]) else None] for n in (24, 21, 18) if k.get(n)})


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


def cut_in_two(blob, width, kind):
    """Two digits that touch each other in a small picture, like the 44 of 6440, cut where they are thinnest. Only if both can then be read."""
    x0, y0, x1, y1, dots = blob
    if not 1.05 < (x1 - x0) / (y1 - y0) < 1.75:
        return []
    count = [0] * (x1 - x0)
    for p in dots:
        count[p % width - x0] += 1
    a, b = round(len(count) * .4), round(len(count) * .6)
    cut = x0 + min(range(a, b + 1), key=lambda x: (count[x], abs(x - len(count) / 2)))
    out = []
    for part in ([p for p in dots if p % width < cut], [p for p in dots if p % width >= cut]):
        xs, ys = [p % width for p in part], [p // width for p in part]
        out.append([min(xs), min(ys), max(xs) + 1, max(ys) + 1, part])
    return out if all(digit(b, width, kind) != "?" for b in out) else []


def rows_of_numbers(mask, width, height, kind, cut=False):
    """Every line of the picture as [(left, number), ...] from left to right. cut: digits that touch each other are cut apart."""
    all_blobs, wide = blobs(mask, width, height), 1.25 if kind == "yousif white" else 1
    top = 0.11 if kind.startswith("yousif") else 0.08     # since 29 Dec 2026 a post of Yousif can have digits of 0.09
    if cut:
        all_blobs += [half for b in all_blobs if 0.015 * width < b[3] - b[1] < 0.08 * width for half in cut_in_two(b, width, kind)]
    tall = [b for b in all_blobs if 0.015 * width < b[3] - b[1] < top * width and b[2] - b[0] < (b[3] - b[1]) * wide]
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
                return {"gold": karats({"pay": b, "get": None}, {24: [a], 21: [b], 18: [c]})}
        return {}
    gold = [(y, ns) for y, ns in gold if len(ns) == 2]
    if card:                             # the card of "Gold 2 Today" has its lines in the order 21, 18, 24
        return next(({"gold": karats(two_sides(b), {24: a, 21: b, 18: c})} for (_, b), (_, c), (_, a) in zip(gold, gold[1:], gold[2:])
                     if fit_exactly({21: b, 18: c, 24: a}) and 0 < b[1] / b[0] - 1 < LIMITS["gold"]["gap"]), {})
    for (_, a), (_, b), (last, c) in zip(gold, gold[1:], gold[2:]):
        if all(abs(n * 24 / 21 - x) <= 2 and abs(n * 18 / 21 - z) <= 2 for x, n, z in zip(a, b, c)) \
                and 0 < b[1] / b[0] - 1 < LIMITS["gold"]["gap"]:
            out = {"gold": karats(two_sides(b), {24: a, 21: b, 18: c})}
            s = next((sorted(ns) for y, ns in lines if y > last and len(ns) == 2), [])
            if s and all(in_range("silver", x) for x in s) and 0 < s[1] / s[0] - 1 < LIMITS["silver"]["gap"]:
                out["silver"] = two_sides(s)
            return out
    return {}


def card_time(img, y, seen):
    """The time printed under the card of "Gold 2 Today": السبت 26 ديسمبر 2026 - 6:47 مساء. y: its 21K line, seen: when the picture was
    taken. None when it cannot be read. The day must fit, and the hour is the last one before the picture was taken."""
    from PIL import Image
    one = img.width / 1080                   # the card is as wide as the phone's screen, so everything stands at fixed places
    box = [round(n * one) for n in (150, y / one + 777, 950, y / one + 837)]
    if box[3] > img.height:
        return None
    raw = img.crop(box).resize((1600, 120), Image.LANCZOS).tobytes()
    here = seen.astimezone(CAIRO)
    for dark in (95, 75, 120):
        line = sorted(blobs(bytearray(r < dark and g < dark and b < dark for r, g, b in zip(raw[::3], raw[1::3], raw[2::3])), 1600, 120))
        text = ""
        for b in line:
            w, h, mid = b[2] - b[0], b[3] - b[1], (b[1] + b[3]) / 2
            if 30 <= h <= 44 and 12 <= w <= 34 and 60 < mid < 80:
                text += digit(b, 1600, "time")
            elif 5 <= h <= 11 and 5 <= w <= 11 and 58 < mid < 92:
                text += "."                  # the two dots between hour and minutes
            elif h <= 9 and 11 <= w <= 22 and 66 < mid < 82:
                text += "-"
        found = re.search(r"(?<!\d)(1[0-2]|[1-9])\.\.([0-5]\d)-(20\d\d)\D*([0-3]\d)(?!\d)", text)
        if found:
            hour, minute, year, day = map(int, found.groups())
            times = [datetime(d.year, d.month, d.day, hour % 12 + half, minute, tzinfo=CAIRO)
                     for d in (here - timedelta(days=n) for n in range(40)) for half in (12, 0) if (d.year, d.day) == (year, day)]
            return next((t.astimezone(timezone.utc) for t in times if t <= seen + timedelta(minutes=3)), None)
    return None


def most(numbers):
    """What was read most often at one spot. Half a number (64 of 6411) never outvotes a whole gold price."""
    return statistics.mode([n for n in numbers if in_range("gold", n)] or numbers)


def post_age(img, y):
    """How long ago Facebook says a post was made: the "6h" in "AI content . 6h . (globe)" under its name. img: the phone's whole screen,
    y: a line of the picture in the post. (least, most) as timedelta, or None. The nearest such line above the picture is taken."""
    one = img.width / 1080
    box = [round(n * one) for n in (165, 235, 700, y / one)]
    if box[3] - box[1] < 40 * one:
        return None
    part = img.crop(box).resize((535, round((box[3] - box[1]) / one)), 1)
    raw, (width, height) = part.tobytes(), part.size
    for dark in (170, 150, 185):
        all_blobs = [b for b in blobs(bytearray(r < dark and g < dark and b < dark for r, g, b in zip(raw[::3], raw[1::3], raw[2::3])), width, height)
                     if b[2] - b[0] <= 45 and b[3] - b[1] <= 45]
        dots = [b for b in all_blobs if b[2] - b[0] <= 8 and b[3] - b[1] <= 8]
        for dot in sorted(dots, key=lambda b: -b[1]):
            mid, edge, text = (dot[1] + dot[3]) / 2, dot[0], ""
            globe = any(8 <= b[0] - dot[2] <= 24 and 26 <= b[2] - b[0] <= 40 and 26 <= b[3] - b[1] <= 40 and abs((b[1] + b[3]) / 2 - mid) < 5 for b in all_blobs)
            for b in sorted((b for b in all_blobs if b[2] <= dot[0] and b[1] < mid < b[3] and 17 <= b[3] - b[1] <= 32), key=lambda b: -b[2]) if globe else ():
                if edge - b[2] > (28 if not text else 13):
                    break
                text, edge = digit(b, width, "age") + text, b[0]
            found = re.fullmatch(r"([1-9]\d?)([mhdw])", text)
            if found:
                unit = {"m": timedelta(minutes=1), "h": timedelta(hours=1), "d": timedelta(days=1), "w": timedelta(days=7)}[found[2]]
                return int(found[1]) * unit, (int(found[1]) + 1) * unit
    return None


def picture_prices(data, single=False, card=False, yousif=False, seen=None):
    """The 24K, 21K and 18K lines must fit each other, else nothing is taken. seen: when the phone took this picture of the
    card, to read the time on it too. For Yousif it gives "posted": the earliest and latest time at which the post can have been made."""
    from PIL import Image
    whole = Image.open(io.BytesIO(data)).convert("RGB")
    img = whole.resize((WIDE, round(whole.height * WIDE / whole.width)), Image.LANCZOS)
    w, h = img.size
    if not 0.4 < w / h < 2.5:
        return {}
    raw = img.tobytes()
    px = list(zip(raw[::3], raw[1::3], raw[2::3]))
    color = [bytearray((r > 120 and g < 95 and b < 95) or (r < 95 and 75 < g < 170 and b < 120) for r, g, b in px)]
    black = (bytearray(r < dark and g < dark and b < dark for r, g, b in px) for dark in (125, 100, 150, 80, 60, 170))
    if yousif:
        near = (bytearray(r < dark and g < dark and b < dark for r, g, b in px) for dark in (110, 90, 130, 70))
        white = (bytearray(r > light and g > light and b > light for r, g, b in px) for light in (190, 170, 210, 150))
    for kind, looks in ((("yousif", near), ("yousif white", white)) if yousif else (("single", black),) if single else (("black", black),) if card else (("color", color), ("black", black))):
        spots = []                           # [line, left, numbers read there so far]
        for mask in looks:
            for y, row in rows_of_numbers(mask, w, h, kind, card):
                for x, n in row:
                    spot = next((s for s in spots if abs(s[0] - y) < 8 and abs(s[1] - x) < 8), None)
                    if not spot:
                        spots.append(spot := [y, x, []])
                    spot[2].append(n)
            if yousif:                       # a Story shows an old picture, smaller than a post: its first column stands further to the right
                spots = [s for s in spots if any(abs(s[0] - o[0]) < 10 and o[1] < 0.13 * w for o in spots)]
            found = table_prices([(y, x, most(ns)) for y, x, ns in spots], single, card)
            if found and yousif:
                age = post_age(whole, min(a[0] for a in spots) * whole.width / WIDE) if seen else None
                found["gold"]["posted"] = [seen - age[1], seen - age[0]] if age else None
            elif found and seen:
                pay, get = found["gold"]["pay"], found["gold"]["get"]
                y = min(a[0] for a in spots for b in spots if abs(a[0] - b[0]) < 10 and most(a[2]) == pay and most(b[2]) == get)
                found["gold"]["at"] = card_time(whole, y * whole.width / WIDE, seen)
                if not found["gold"]["at"]:      # the card writes its time in a new way: then the age that Facebook shows, like "3m"
                    age = post_age(whole, y * whole.width / WIDE)
                    found["gold"]["at"] = seen - (age[0] + age[1]) / 2 if age else None
            if found:
                return found
    return {}
