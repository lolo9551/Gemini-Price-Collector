"""The prices in the pictures of two gold apps, taken by the phone: Sagha Online and Souq El Dahb (see phone.py).

Only plain fixed rules, no AI. A picture is used only when the right tab (gold or silver) is open and the lines of the table fit each
other: 24K, 21K and 18K, or silver 999 and 925. Everything else, such as a pop-up or half a table, gives {}.
The same file is used by both bots. Needs Pillow.
"""
import io, re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")
LIMITS = {"gold": (2000, 30000, 0.03), "silver": (20, 1000, 0.08)}      # sensible range, largest buy-sell gap
GRID_W, GRID_H = 10, 14
# Each digit drawn on a small grid, how full each square is (0 to 9), and its width divided by its height. Souq El Dahb's are made from its font
# (Roboto), Sagha's from its own pictures.
SHAPES = {
    "roboto bold": [
        ("0", 0.678, "00589986100699999981499722699479920019987991001898899000189999900018999990001899899000189979910018987992001998499722699406999999710058998510"),
        ("1", 0.444, "00000236890247999999899999999999643499991000029999000002999900000299990000029999000002999900000299990000029999000002999900000299990000029999"),
        ("2", 0.704, "01599986101899999970599522799399800049964430004994000000799200000399600000599700000299820000289820000289820000289932222279999999997999999999"),
        ("3", 0.686, "01799996201899999981799522699677700019980000002996000234898100099999200006789972000000399600000008988870000898899522599739999999810279999610"),
        ("4", 0.73, "00000699300000299930000079993000059999300029959930007953993004981399301894039930597114994189999999998999999999000003993000000399300000039930"),
        ("5", 0.678, "19999999932999999993399633333149940000005992232000699999982069987899911341016996000000299800000009999990002997799622799428999999700169998510"),
        ("6", 0.687, "00015798000049999800039995320018992000005993133000899799993089999999939995116997998100089989810008997992001998499722699506999999710058999610"),
        ("7", 0.713, "99999999999999999998222222399400000069910000019950000004991000001896000000599300000089800000049940000008980000003996000000798200000299600000"),
        ("8", 0.669, "02699996102899999981599722799579930039986994004996289955998202999999202799779972799500499699800018989981001899799622699738999999930279999620"),
        ("9", 0.678, "00589994000699999960499722699479920019979991000899899100089969960039992999879999028999799900033129960000017991002358995000799994000079852000"),
    ],
    "roboto": [
        ("0", 0.647, "01499993101699449951586100299379200005947810000299981000029998100002999810000299981000029978100002997920000594586100299316994499410149999300"),
        ("1", 0.389, "00012337990467899999899875799943210048990000004899000000489900000048990000004899000000489900000048990000004899000000489900000048990000004899"),
        ("2", 0.678, "01389994101698449961496200299389200004932200000493000000089300000089400000049700000029800000029700000049610000049600000039943333333999999999"),
        ("3", 0.629, "00389997201498437983397000059957400001890000000299000000489300068899300002445973000000149800000000796730000079597000039916984379830149999720"),
        ("4", 0.726, "00000399000000189900000059990000049689000008818900008921890001960189000681018900392001890099544599447777779977000001890000000189000000018900"),
        ("5", 0.629, "05999999991698777774179200000028810000003983333100399899972027764579930220000699000000039900000002896730000399597000079816984489710149999510"),
        ("6", 0.629, "00126996000168985200169821000039810000006933555100998988994099840159929930000697981000039998100003998930000499597200089316984489710149999410"),
        ("7", 0.678, "99999999993333333499000000049400000008710000005940000001980000000595000000189100000039600000008800000002950000000792000000396000000079200000"),
        ("8", 0.647, "01499993102799449951696100299379400006937940000893278600795102898897101597449831695100169388100002998810000299796100169428994499720249999410"),
        ("9", 0.629, "00379994101499648971399300079559500002998920000079893000007949800002892797204899028998989900155532890000000695000001598100146997100049963100"),
    ],
    "sagha pay": [
        ("0", 0.758, "00479974000399999930399999999359981189956996006996699600699689960069988996006999699600699769960069966998008996399999999305999999500079999700"),
        ("1", 0.512, "00003799990069999999799999999989998699993932049999000004999900000499990000049999000004999900000499990000049999000004999900000499990000049999"),
        ("2", 0.636, "46799975009999999982999999999632000499990000028999000003999800003899940002899960000899920002899830002899830000999999999999999999999999999999"),
        ("3", 0.642, "66899976009999999982999999999720000389980000017998023335999606999999700699999982023335999900000069990000017999999999999999999999947999999840"),
        ("4", 0.759, "00799810000099960000029994000004999100000699600000289930332049990299806996039980899635998399999999999999999999666667999600000499800000049980"),
        ("5", 0.719, "69999999936999999993699999999369920000006990010000799667663079999999917999999997256333899900000049990000008998899668999699999999816799999720"),
        ("6", 0.72, "00379996620499999993299999999279961000008993000000999569830099999999819999999995999300499789930029987994003997499977999616999999810059999610"),
        ("7", 0.656, "99999999999999999999999999999933333599990000039997000006999200003999700000699920000389980000059994000009998000005999500000899820000269960000"),
        ("8", 0.737, "00679986102799999982699988999769960059986996004998699701899716999999721599999950699933899789940049999994003999899966899849999999940289999830"),
        ("9", 0.697, "00489972002899999960799999999299940059979990003999999100199989996689994999999999049999999900022039990000005997698668999269999999604899999400"),
    ],
    "sagha get": [
        ("0", 0.696, "00399952001599999840399333798299700009939930000993993000099799300009999930000999993000099899300009939970000993399333798215999999400039995300"),
        ("1", 0.455, "00000369990006699999339999999999966399993330009999000000999900000099990000009999000000999900000099990000009999000000999900000099990000009999"),
        ("2", 0.609, "23499963107999999962233334899500000049990000004998000000599500000499820000289940000389820000399610000499710000499842222189999888879999999999"),
        ("3", 0.621, "33899963108999999972233334899400000049950000004995000036998204999999300499999972000001799600000019990000003998333334899699999999723499997310"),
        ("4", 0.714, "00399700000059940000008981000001995000000598200000069600232028930059504981006950895000796099999999989999999998333333897300000189500000018950"),
        ("5", 0.682, "39999999933999999993398666666249600000004960000000497399952079999999825886667998022000179900000006990000001799666666799599999999503359997300"),
        ("6", 0.685, "00249995310489999993289833333159800000009940000000997666661099999999829983336994994000089699400006986970000796289533499404999999610036996300"),
        ("7", 0.636, "99999999999999999999666666799900000049960000017982000004996000000899400000399800000069920000028960000006983000002996000000999300000035800000"),
        ("8", 0.696, "01399993102799779972699311399799500007998950000799399400499404999999401599999951598100399699300006999930000699899311399838997799830239999320"),
        ("9", 0.652, "00379973002699999951799533599399600006999960000699996000069979953348993999999999046666689900000006990000002899133333799339999999511399993300"),
    ],
    "sagha name": [
        ("1", 0.512, "00003799990069999999799999999989998699993932049999000004999900000499990000049999000004999900000499990000049999000004999900000499990000049999"),
        ("2", 0.621, "56899985109999999992899999999500000199990000008999000001999600001699920000699850001599840001699830001999710000899953333399999999999999999999"),
        ("4", 0.75, "00499930000069960000009993000004997100000699600000089930466009960069906994006990899303999099999999999999999999899999999800000399900000039990"),
        ("5", 0.714, "69999999936999999993699999999169900000006990000000899699962099999999929999999993233000799900000069990000006995966667999399999999903999999510"),
        ("8", 0.724, "00699986004999999990899845999699930039998993003997599633699418999999502899999950799633699599910029999991001999999533799969999999940699999840"),
        ("9", 0.716, "00689974000899999950699957998099920049949990002997999100299889974479994999999999046998699800033229970000004996233336999069999999504999998400"),
    ],
}


def blobs(img, box, fits):
    """Joined dots of a part of the picture as [left, top, right, bottom, {dots}]. fits(r, g, b): is this dot part of the writing?"""
    x0, y0, x1, y1 = box
    part = img.crop(box)
    raw, w, h = part.tobytes(), x1 - x0, y1 - y0
    on = bytearray(fits(r, g, b) for r, g, b in zip(raw[::3], raw[1::3], raw[2::3]))
    out = []
    for start in range(w * h):
        if not on[start]:
            continue
        on[start] = 0
        stack, dots = [start], []
        while stack:
            p = stack.pop()
            dots.append(p)
            x = p % w
            for q in (p - w, p + w, p - 1 if x else -1, p + 1 if x < w - 1 else -1):
                if 0 <= q < w * h and on[q]:
                    on[q] = 0
                    stack.append(q)
        if len(dots) >= 5:
            xs, ys = [p % w for p in dots], [p // w for p in dots]
            out.append([min(xs) + x0, min(ys) + y0, max(xs) + 1 + x0, max(ys) + 1 + y0, {(p % w + x0, p // w + y0) for p in dots}])
    return out


def grid(blob):
    x0, y0, x1, y1, dots = blob
    w, h, out = x1 - x0, y1 - y0, []
    for gy in range(GRID_H):
        for gx in range(GRID_W):
            out.append(sum((x0 + int((gx + (sx + .5) / 3) * w / GRID_W), y0 + int((gy + (sy + .5) / 3) * h / GRID_H)) in dots for sy in range(3) for sx in range(3)))
    return out


def digit(blob, font):
    """The digit whose saved shape is nearest, or '?' if none is clearly near."""
    s, wide, near = grid(blob), (blob[2] - blob[0]) / (blob[3] - blob[1]), {}
    for d, ratio, saved in SHAPES[font]:
        near[d] = sum(abs(a - int(b)) for a, b in zip(s, saved)) / (9 * len(s)) + abs(wide - ratio) * 0.5
    (best, d), (second, _) = sorted((v, k) for k, v in near.items())[:2]
    return d if best < 0.17 and second - best > 0.015 else "?"


def words(all_blobs, tall, font, gap):
    """Lines of writing as [(middle, left, word, blobs)]. tall: (least, most) height of a digit. Marks stand as . , - and :"""
    big = sorted((b for b in all_blobs if tall[0] <= b[3] - b[1] <= tall[1]), key=lambda b: b[1] + b[3])
    lines, out = [], []
    for b in big:
        if lines and (b[1] + b[3]) / 2 - lines[-1][0] < tall[0] * 0.35:
            lines[-1][1].append(b)
        else:
            lines.append(((b[1] + b[3]) / 2, [b]))
    for mid, line in lines:
        top, base = sorted(b[1] for b in line)[len(line) // 2], sorted(b[3] for b in line)[len(line) // 2]
        h = base - top
        marks = [b for b in all_blobs if b[3] - b[1] < h * .5 and b[2] - b[0] < h * .75 and top <= b[1] and b[3] <= base + h * .4]
        word, left, last, used = "", None, None, []
        for b in sorted(line + marks):
            if last is not None and b[0] - last > h * gap:
                out.append((mid, left, word, used))
                word, used = "", []
            if not word:
                left = b[0]
            if b[3] - b[1] >= tall[0]:
                word += digit(b, font)
            elif b[2] - b[0] > (b[3] - b[1]) * 1.6:
                word += "-"
            else:
                word += "," if b[3] > base + h * .08 else "." if b[1] > base - h * .4 else "'"
            used.append(b)
            last = max(last or 0, b[2])
        out.append((mid, left, word, used))
    return out


def number(word):
    """5630 of "5,630", 78.0 of "78.00". None for everything else."""
    return float(word.replace(",", "")) if re.fullmatch(r"\d{1,3}(,\d{3})+|\d{2,5}(\.\d\d?)?", word) else None


def fit(metal, table):
    """{pay, get, k}, when the lines fit each other. table: {24: (price, price), ...} or {999: ..., 925: ...}."""
    low, high, gap = LIMITS[metal]
    main, others = (21, (24, 18)) if metal == "gold" else (999, (925,))
    if any(k not in table or None in table[k] for k in (main, *others)):
        return None
    for k in (main, *others):
        a, b = table[k]
        if not (low * .7 <= b <= high * 1.2 and b < a <= b * (1 + gap)):
            return None
        for side in (0, 1):
            if abs(table[main][side] * k / main - table[k][side]) > (2 if metal == "gold" else table[k][side] * 0.012):
                return None
    pay, get = table[main]
    if not low <= pay <= high:
        return None
    out = {"pay": pay, "get": get}
    if metal == "gold":
        out["k"] = {str(k): list(table[k]) for k in (24, 21, 18)}
    return out


def open_image(data):
    from PIL import Image
    img = Image.open(io.BytesIO(data)).convert("RGB")
    if not 1.9 < img.height / img.width < 2.4:
        return None
    return img if img.width == 1080 else img.resize((1080, round(img.height * 1080 / img.width)), Image.LANCZOS)


def sagha(img, metal):
    """Sagha Online, page Prices. The open tab is a light box; the table stands under it, a line for each karat."""
    def beige(p):
        return abs(p[0] - 224) < 26 and abs(p[1] - 203) < 26 and abs(p[2] - 150) < 34

    left, right = (85, 350) if metal == "gold" else (405, 670)
    tab, run = None, 0
    for y in range(96, min(1500, img.height)):
        if beige(img.getpixel((left, y))) and beige(img.getpixel((right, y))):
            run += 1
        else:
            if 90 <= run <= 135:
                tab = y - run / 2
                break
            run = 0
    if tab is None:
        return {}
    light = lambda r, g, b: r > 128 and g > 128
    top, end = round(tab + 330), min(1906, img.height)
    names, sell, buy = [], [], []
    for mid, x, word, _ in words(blobs(img, (70, top, 330, end), light), (20, 34), "sagha name", .32):
        found = re.fullmatch(r"(24|22|21|18|14)\?|(999|925)", word)
        if found:
            names.append((mid, int(found[1] or found[2])))
    for b in [blobs(img, (520, top, 872, end), light)]:
        strong = [x for x in b if sum(img.getpixel(p)[0] - img.getpixel(p)[2] for p in list(x[4])[:40]) > 14 * min(40, len(x[4]))]      # yellowish: the price you pay
        faint = [x for x in b if x not in strong]
        sell = [(mid, number(word)) for mid, _, word, _ in words(strong, (28, 40), "sagha pay", .33) if number(word)]
        buy = [(mid, number(word)) for mid, _, word, _ in words(faint, (19, 29), "sagha get", .45) if number(word)]
    table = {}
    for mid, k in names:
        a = [n for y, n in sell if -50 < y - mid < 16]
        b = [n for y, n in buy if 16 < y - mid < 80]
        if len(a) == len(b) == 1 and k not in table:
            table[k] = (a[0], b[0])
    return fit(metal, table) or {}


def souq(img, metal, seen=None):
    """Souq El Dahb. The open tab is yellow; under it a time and then a box for each karat, the higher price on the left."""
    yellow = lambda p: p[0] > 225 and 165 < p[1] < 215 and p[2] < 100
    left, right = (850, 1000) if metal == "gold" else (612, 762)
    rows = [y for y in range(200, 620) if yellow(img.getpixel((left, y))) and yellow(img.getpixel((right, y)))]
    if not 90 <= len(rows) <= 150 or rows[-1] - rows[0] > 160:
        return {}
    tab, table = (rows[0] + rows[-1]) / 2, {}
    for i, k in enumerate((24, 21, 18) if metal == "gold" else (999, 925, 800)):
        y, line = round(tab + 336 + 138 * i), []
        for x0, x1 in ((110, 430), (555, 865)):
            found = [number(w) for _, _, w, _ in words(blobs(img, (x0, y - 45, x1, y + 45), lambda r, g, b: r < 120 and g < 105 and b < 105), (32, 46), "roboto bold", .4)]
            line.append(found[0] if len(found) == 1 else None)
        table[k] = tuple(line)
    price = fit(metal, table)
    if price and metal == "silver" and (None in table[800] or abs(table[999][0] * .8 - table[800][0]) > 1.5):
        return {}
    if price and seen:
        price["at"] = souq_time(img, round(tab + 194), seen)
    return price or {}


def souq_time(img, y, seen):
    """"11:0 , 26-12-2026" is 11 o'clock on 26 December. The app does not say morning or evening, so it is the last one before the picture."""
    found = words(blobs(img, (18, y - 17, 285, y + 17), lambda r, g, b: r > 130 and g > 130 and b > 130), (17, 25), "roboto", .9)
    text = "".join(w for _, _, w, _ in found)
    m = re.fullmatch(r"(\d\d?)['.]{2}(\d\d?),(\d\d?)-(\d\d?)-(20\d\d)", text)
    if not m:
        return None
    hour, minute, day, month, year = map(int, m.groups())
    try:
        times = [datetime(year, month, day, h, minute, tzinfo=CAIRO) for h in ({hour} if hour > 12 else {hour % 12, hour % 12 + 12})]
    except ValueError:
        return None
    return max((t.astimezone(timezone.utc) for t in times if t <= seen + timedelta(minutes=5)), default=None)


def prices(data, app, metal, seen=None):
    """{metal: {pay, get, k, at}} of one picture, or {}."""
    img = open_image(data)
    price = {} if img is None else sagha(img, metal) if app == "sagha" else souq(img, metal, seen)
    return {metal: price} if price else {}
