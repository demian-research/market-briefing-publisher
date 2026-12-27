"""뮤즈가 노션에 쓴 국장 마감 글(본문 + card_bullets)로 인스타 카드 5~7장을 그린다.

python card.py 본문.txt 카드문구.txt 2026-12-24 결과폴더
숫자는 네이버·야후 시세와 맞춰 보고, 다르면 Stop 으로 멈춘다(카드를 만들지 않음).
"""
import base64, html, json, os, re, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).parent
PHOTOS = "여의도 반도체 자동차 배터리 은행 조선 에너지 AI 로봇 의료 건설 금 환율 금리".split()
TITLES = ("표지", "수급", "섹터", "강약", "이벤트", "시황")  # 섹터·강약은 하나만, 둘 다 없으면 그 장을 뺀다
SHORT = {"상승 요인": 20, "하락 요인": 20, "지수 방어": 20, "관전 포인트": 18}
NAVY, GOLD, CREAM = "#12203A", "#E8AE3C", "#F3E9D6"
DIM, LINE, UP, DOWN = "#B9C3D5", "rgba(255,255,255,.2)", "#FF857A", "#8DBBFF"
esc = html.escape


class Stop(Exception):
    """카드를 만들지 않고 멈춘다."""


# ── 뮤즈 글 읽기 ─────────────────────────────────────

def read_card_text(text):
    card, bad = {"종목": [], "일정": [], "사진": {}}, []
    for line in filter(None, map(str.strip, text.splitlines())):
        key, *v = [part.strip() for part in line.split("|")]
        ok = all(v) and bool(v)
        if key in TITLES:
            ok = ok and len(v) == 2 and max(map(len, v)) <= 16
            card[key] = v
        elif key in SHORT:
            ok = ok and len(v) == 1 and len(v[0]) <= SHORT[key]
            card[key] = v[0] if v else ""
        elif key == "종목":
            ok = ok and len(v) == 4 and len(v[0]) <= 16 and bool(re.fullmatch(r"\d{6}", v[2]) and re.fullmatch(r"[+-]?\d+\.\d\d%", v[3]))
            card[key].append(v)
        elif key == "이벤트종목":
            ok = ok and len(v) == 2 and bool(re.fullmatch(r"\d{6}", v[1]))
            card[key] = v
        elif key == "일정":
            ok = ok and len(v) == 2 and len(v[0]) <= 12 and len(v[1]) <= 20
            card[key].append(v)
        elif key == "사진":
            ok = ok and len(v) == 2 and v[0] in TITLES and v[1] in PHOTOS
            if ok:
                card[key][v[0]] = v[1]
        else:
            ok = False
        if not ok:
            bad.append(line)
    missing = [k for k in ("표지", "수급", "시황", "관전 포인트") if k not in card]
    missing += [] if card["일정"] else ["일정"]
    if "섹터" in card and "강약" in card:
        bad.append("섹터와 강약은 하루에 하나만")
    if bool(card["종목"]) != ("섹터" in card or "강약" in card):
        missing.append("종목 줄은 섹터나 강약 제목과 같이 있어야 함")
    if "섹터" in card and len({s[0] for s in card["종목"]}) > 3:
        bad.append("주도 섹터는 업종 3개까지(더 많으면 강약으로)")
    if ("이벤트" in card) != ("이벤트종목" in card):
        missing.append("이벤트와 이벤트종목은 둘 다 있거나 둘 다 없어야 함")
    if card["종목"] and len(card["종목"]) != 6:
        bad.append(f"종목은 꼭 6개(지금 {len(card['종목'])}개)")
    if len(card["일정"]) > 6:
        bad.append("일정은 6개까지")
    if bad or missing:
        raise Stop("[카드 문구] 틀린 줄: " + " / ".join(bad) + " · 빠진 것: " + ", ".join(missing))
    return card


def read_numbers(body):
    """본문에서 지수·환율·코스피 수급을 가져온다."""
    body = body.replace("\u3000", " ").replace("−", "-")
    found = {}
    for name in ("코스피", "코스닥", "원·달러"):
        m = re.search(rf"^{name} +([\d,.]+원?) +\S* *([+-][\d,.]+(?:%|원))", body, re.M)
        if not m:
            raise Stop(f"[본문] {name} 숫자를 못 찾음")
        found[name] = (m[1], m[2])
    return found, read_flows(body)


def read_flows(body):
    flows = []
    for name in ("기관", "개인", "외국인"):  # 처음 나오는 것이 코스피
        m = re.search(rf"^{name}[ |]+([+-](?:(\d+)조 ?)?(?:([\d,]+)억)?)", body, re.M)
        if not m or not (m[2] or m[3]):
            raise Stop(f"[본문] 코스피 {name} 수급을 못 찾음")
        amount = int(m[2] or 0) * 10000 + int((m[3] or "0").replace(",", ""))
        flows.append((name, -amount if m[1][0] == "-" else amount, m[1]))
    return flows


# ── 시세 ─────────────────────────────────────────────

def get(url, raw=False):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            data = urllib.request.urlopen(request, timeout=20).read()
            return data if raw else json.loads(data)
        except (OSError, ValueError) as e:
            error = e
    raise Stop(f"[시세] 못 받음: {url.split('?')[0]} ({error})")


num = lambda s: float(re.sub(r"[^\d.+-]", "", str(s)))


def kospi(day):
    rows = get("https://m.stock.naver.com/api/index/KOSPI/price?pageSize=20&page=1")
    i = next((i for i, r in enumerate(rows) if r["localTradedAt"][:10] == f"{day:%Y-%m-%d}"), None)
    if i is None or i + 1 >= len(rows):
        raise Stop(f"[시세] 코스피 {day:%Y-%m-%d} 자료가 없음")
    minutes = get("https://api.stock.naver.com/chart/domestic/index/KOSPI/minute?"
                  f"startDateTime={day:%Y%m%d}0900&endDateTime={day:%Y%m%d}1532")
    line = [m["currentPrice"] for m in minutes if m["localDateTime"][:8] == f"{day:%Y%m%d}"]
    if len(line) < 100:
        raise Stop("[시세] 코스피 분봉이 모자람")
    return {"close": num(rows[i]["closePrice"]), "high": num(rows[i]["highPrice"]),
            "prev": num(rows[i + 1]["closePrice"]), "line": [num(rows[i]["openPrice"]), *line]}


def foreign_days(day, today):
    """최근 20거래일 코스피 외국인 순매수(억원). 오늘 값은 뮤즈 글의 숫자를 쓴다(수급 카드와 같게)."""
    rows = get("https://stock.naver.com/api/domestic/market/trend/daily?tradeType=KRX&marketType=KOSPI"
               f"&bizdate={day:%Y%m%d}&startIdx=0&pageSize=25")["content"]
    past = [(datetime.strptime(r["bizdate"], "%Y%m%d").date(),
             sum(int(a["diffValue"]) for a in r["netAmounts"] if a["investorGubun"] in ("9000", "9001")) / 1e8) for r in rows]
    past = sorted(v for v in past if v[0] < day)[-19:]
    if len(past) < 19:
        raise Stop("[시세] 외국인 날짜별 순매수가 모자람")
    return [*past, (day, today)]


def daily(code, day):
    """정규장 일봉(야후). 네이버 일봉은 저녁 거래가 섞여 종가가 다르다."""
    for market in ("KS", "KQ"):
        try:
            r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.{market}?range=6mo&interval=1d")
        except Stop:
            continue
        r = (r["chart"]["result"] or [{}])[0]
        q = r.get("indicators", {}).get("quote", [{}])[0]
        bars = [(datetime.fromtimestamp(s, timezone(timedelta(hours=9))).date(), *p) for s, *p in
                zip(r.get("timestamp", []), *(q.get(k, []) for k in ("open", "high", "low", "close"))) if all(p)]
        bars = [b for b in bars if b[0] <= day]
        if len(bars) > 1 and bars[-1][0] == day:
            return bars
    raise Stop(f"[시세] {code} 일봉에 {day} 이 없음")


def check(card, numbers, k, bars):
    """뮤즈 숫자가 시세와 같은지, 종목 이름과 코드가 맞는지."""
    wrong = []
    price, change = numbers["코스피"]
    if abs(num(price) - k["close"]) > 0.011 or abs(num(change) - (k["close"] / k["prev"] - 1) * 100) > 0.011:
        wrong.append(f"코스피 {price} {change} ↔ 시세 {k['close']:,}")
    stocks = [(name, code, pct) for _, name, code, pct in card["종목"]]
    if "이벤트종목" in card:
        stocks.append((*card["이벤트종목"], None))
    with ThreadPoolExecutor(4) as pool:
        names = list(pool.map(lambda s: get(f"https://m.stock.naver.com/api/stock/{s[1]}/basic")["stockName"], stocks))
    for (name, code, pct), real in zip(stocks, names):
        if name.replace(" ", "") != real.replace(" ", ""):
            wrong.append(f"{name}({code}) ↔ 실제 이름 {real}")
        actual = (bars[code][-1][4] / bars[code][-2][4] - 1) * 100
        if pct and abs(num(pct) - actual) > 0.011:
            wrong.append(f"{name} {pct} ↔ 시세 {actual:+.2f}%")
    if wrong:
        raise Stop("[숫자 확인] " + " / ".join(wrong))


# ── 그리기 ───────────────────────────────────────────

minus = lambda s: esc(str(s)).replace("-", "−")
color = lambda s: DOWN if str(s)[0] in "-−" else UP
uri = lambda data, kind: f"data:image/{kind};base64," + base64.b64encode(data).decode()
LOGO = (HERE / "로고/4_날아오르는_새.svg").read_text(encoding="utf-8").replace(
    'width="1024" height="1024">', 'width="100%" height="100%">', 1)


def box(x, y, w, h, inner, style=""):
    return f'<div class="b" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;{style}">{inner}</div>'


def p(text, size, weight=500, col="#fff", more=""):
    return f'<p style="font-size:{size}px;font-weight:{weight};color:{col};{more}">{text}</p>'


rule = lambda y, strong=False: box(80, y, 920, 2, "", f"background:{'rgba(255,255,255,.55)' if strong else LINE}")


def base(day, photo, kicker, title, height=620, cover=False):
    shade = (f"rgba(18,32,58,.8) 0,rgba(18,32,58,.76) 24%,rgba(18,32,58,.5) 52%,{NAVY} 99%" if cover else
             f"rgba(18,32,58,.8) 0,rgba(18,32,58,.84) 45%,rgba(18,32,58,.92) 75%,{NAVY} 99%")
    src = uri((HERE / f"사진/{photo}.jpg").read_bytes(), "jpeg")
    x = box(0, 0, 1080, height, f'<img src="{src}" style="width:1080px;height:{height}px;object-fit:cover;object-position:50% 60%">'
            f'<div style="position:absolute;inset:0;background:linear-gradient(180deg,{shade})"></div>')
    x += box(80, 60, 50, 50, f'<div style="width:50px;height:50px;border-radius:50%;border:2px solid {GOLD};padding:3px">'
             f'<i style="display:block;width:40px;height:40px;border-radius:50%;overflow:hidden">{LOGO}</i></div>')
    x += box(144, 60, 400, 50, p("데미안 리서치", 29, 700, "#fff", "line-height:50px"))
    x += box(700, 60, 300, 50, p(day if isinstance(day, str) else f"{day:%Y.%m.%d}", 26, 500, DIM, "line-height:50px;text-align:right"))
    head = "<br>".join(map(minus, title))
    if kicker:
        x += box(80, 196, 920, 40, p(kicker, 29, 700, GOLD, "text-align:center"))
    return x + box(80, 248 if kicker else 190, 920, 190 if kicker else 100, f"<h2>{head}</h2>")


COVERS = {  # 글 종류: 이름, 사진, 색, 새 아래 그림
    "kr_close": ("국장 브리핑", "표지", GOLD,
        '<path d="M252 716C330 712 372 690 396 650H628C652 690 694 712 772 716L752 756H272Z"/>'
        '<rect x="316" y="776" width="52" height="114" rx="4"/><rect x="656" y="776" width="52" height="114" rx="4"/>'
        '<rect x="316" y="776" width="392" height="34" rx="4"/><rect x="430" y="776" width="34" height="114" rx="4"/>'
        '<rect x="560" y="776" width="34" height="114" rx="4"/>'),
    "us_close": ("미장 브리핑", "금리", "#7FB2E5",
        '<rect x="292" y="656" width="190" height="116" rx="8"/>'
        f'<polygon points="387.0,670.0 398.4,700.4 430.7,701.8 405.4,722.0 414.0,753.2 387.0,735.3 360.0,753.2 368.6,722.0 343.3,701.8 375.6,700.4" fill="{NAVY}"/>'
        '<rect x="500" y="656" width="232" height="26" rx="6"/><rect x="500" y="700" width="232" height="26" rx="6"/>'
        '<rect x="500" y="744" width="232" height="26" rx="6"/><rect x="292" y="788" width="440" height="26" rx="6"/>'
        '<rect x="292" y="832" width="440" height="26" rx="6"/>'),
    "weekly": ("주간 브리핑", "수급", "#86C9A4",
        '<rect x="292" y="650" width="440" height="236" rx="26"/><rect x="376" y="622" width="30" height="62" rx="15"/>'
        '<rect x="618" y="622" width="30" height="62" rx="15"/>'
        f'<rect x="322" y="768" width="60" height="72" rx="10" fill="{NAVY}"/>'
        f'<rect x="400" y="768" width="60" height="72" rx="10" fill="{NAVY}"/>'
        f'<rect x="478" y="768" width="60" height="72" rx="10" fill="{NAVY}"/>'
        f'<rect x="556" y="768" width="60" height="72" rx="10" fill="{NAVY}"/>'
        f'<rect x="634" y="768" width="60" height="72" rx="10" fill="{NAVY}"/>'),
    "event_alert": ("주요 이벤트", "여의도", "#EE8E74",
        '<path d="M330 726H430L620 646V880L430 800H330Z"/><rect x="372" y="800" width="62" height="88" rx="12"/>'
        '<path d="M668 716A64 64 0 0 1 668 810" fill="none" stroke="currentColor" stroke-width="26" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M712 676A120 120 0 0 1 712 850" fill="none" stroke="currentColor" stroke-width="26" stroke-linecap="round" stroke-linejoin="round"/>'),
}
BIRD = re.search(r"<g .*?</g>", LOGO, re.S)[0]


def cover(kind, day, title, event=""):
    """맨 앞 표지. event = 주요 이벤트 이름(길면 두 줄)."""
    name, photo, col, icon = COVERS[kind]
    x = base("", photo, "", [""], 1350, True) + box(430, 190, 220, 260, '<svg viewBox="190 130 644 762" width="220" height="260">'
        + BIRD.replace(GOLD, col) + f'<g fill="{col}" color="{col}">{icon}</g></svg>')
    x += box(80, 470, 920, 160, p(name, 120, 800, col, "text-align:center;letter-spacing:-.05em"))
    x += box(80, 646, 920, 50, p(day if isinstance(day, str) else f"{day:%Y.%m.%d}", 36, 600, "#D5DCE8", "text-align:center"))
    if not event:
        return x + box(80, 1030, 920, 150, f'<h2 style="font-size:50px">{"<br>".join(map(minus, title))}</h2>')
    width = lambda s: sum(.95 if ch >= "가" else .3 if ch == " " else .65 for ch in s)
    words, lines = event.split(), [event]
    if width(event) > 22 and len(words) > 1:
        lines = min(([" ".join(words[:i]), " ".join(words[i:])] for i in range(1, len(words))), key=lambda v: max(map(width, v)))
    size = min(48, int(920 / max(map(width, lines))))
    return x + box(80, 960, 920, 260, "".join(p(minus(s), size, 700, "#fff", "text-align:center;line-height:1.35") for s in lines)
                   + "".join(p(minus(s), 38, 500, "#D5DCE8", f"text-align:center;line-height:1.4;margin-top:{0 if i else 16}px") for i, s in enumerate(title)),
                   "display:flex;flex-direction:column;justify-content:flex-end")


def three(items, y, size=40):
    """(이름, 큰 숫자, 색) 또는 (이름, 값, 등락)"""
    cells = ""
    for i, (name, value, last) in enumerate(items):
        cells += f'<div style="{"border-left:2px solid " + LINE if i else ""}">' + p(name, 29, 500, DIM)
        cells += (p(minus(value), 44, 700, last, "margin-top:10px") if last.startswith("#") else
                  p(minus(value), 36, 600, "#fff", "margin-top:10px") + p(minus(last), size, 700, color(last), "margin-top:4px")) + "</div>"
    return box(80, y, 920, 180, f'<div style="display:grid;grid-template-columns:repeat(3,1fr);text-align:center">{cells}</div>')


def svg(w, h, inner, size=30):
    return f'<svg width="{w}" height="{h}" font-size="{size}" font-weight="500" fill="{DIM}">{inner}</svg>'


def index_line(k):
    values, prev = k["line"], k["prev"]
    top, low = max(*values, prev), min(*values, prev)
    y = lambda v: 18 + (top - v) / (top - low) * 416
    points = " ".join(f"{i / (len(values) - 1) * 1000:.1f},{y(v):.1f}" for i, v in enumerate(values))
    return svg(1080, 520, f'<defs><linearGradient id="g" x2="0" y2="1"><stop stop-color="{GOLD}" stop-opacity=".26"/>'
               f'<stop offset="1" stop-color="{GOLD}" stop-opacity=".04"/></linearGradient></defs>'
               f'<polygon points="0,{y(prev):.1f} {points} 1000,{y(prev):.1f}" fill="url(#g)"/>'
               f'<line x2="1080" y1="{y(prev):.1f}" y2="{y(prev):.1f}" stroke="{DIM}" stroke-width="2" stroke-dasharray="4 8"/>'
               f'<polyline points="{points}" fill="none" stroke="{GOLD}" stroke-width="5" stroke-linejoin="round"/>'
               f'<circle cx="1000" cy="{y(values[-1]):.1f}" r="10" fill="{GOLD}"/>'
               f'<line x1="80" x2="124" y1="474" y2="474" stroke="{DIM}" stroke-width="2" stroke-dasharray="4 8"/>'
               f'<text x="138" y="484">전일 종가 {prev:,.2f}</text>')


def flow_bars(flows, size=42):
    up, down = max([v for _, v, _ in flows] + [0]), max([-v for _, v, _ in flows] + [0])
    k = 550 / (up + down or 1)
    zero, x = 70 + up * k, ""
    for i, (name, v, label) in enumerate(flows):
        cx, h, col = 920 * (i + .5) / 3, abs(v) * k, color(label)
        top = zero - h if v > 0 else zero
        x += f'<rect x="{cx - 66:.0f}" y="{top:.0f}" width="132" height="{h:.0f}" fill="{col}"/>'
        x += (f'<text x="{cx:.0f}" y="{top - 18 if v > 0 else top + h + 46:.0f}" text-anchor="middle" font-size="{size}" '
              f'font-weight="700" letter-spacing="-1.6" fill="{col}">{minus(label)}</text>')
        x += (f'<text x="{cx:.0f}" y="{zero + 40 if v > 0 else zero - 18:.0f}" text-anchor="middle" font-weight="600" '
              f'fill="#fff">{name}</text>')
    return svg(920, 740, x + f'<line x2="920" y1="{zero:.0f}" y2="{zero:.0f}" stroke="{DIM}" stroke-width="2"/>')


def candles(bars):
    bars = bars[-60:]
    top, low = max(b[2] for b in bars), min(b[3] for b in bars)
    step = next(s * 10 ** e for e in range(7) for s in (1, 2, 5) if top // (s * 10 ** e) - -(-low // (s * 10 ** e)) < 3)
    right = 920 - int(len(f"{top:,.0f}") * 16.5) - 22
    y = lambda v: 12 + (top - v) / (top - low) * 462
    x, v, w = "", -(-low // step) * step, right / len(bars)
    while v <= top:
        x += (f'<line x2="{right}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{LINE}" stroke-width="2"/>'
              f'<text x="920" y="{y(v) + 11:.1f}" text-anchor="end">{v:,.0f}</text>')
        v += step
    for i, (day, o, h, l, c) in enumerate(bars):
        cx, col = w * (i + .5), UP if c >= o else DOWN
        if i > 2 and day.month != bars[i - 1][0].month:
            x += f'<text x="{min(cx, right - 30):.1f}" y="532" text-anchor="middle">{day.month}월</text>'
        x += (f'<line x1="{cx:.1f}" x2="{cx:.1f}" y1="{y(h):.1f}" y2="{y(l):.1f}" stroke="{col}" stroke-width="2.5"/>'
              f'<rect x="{cx - w / 3:.1f}" y="{y(max(o, c)):.1f}" width="{w * .66:.1f}" height="{max(abs(y(o) - y(c)), 2.5):.1f}" fill="{col}"/>')
    return svg(920, 540, x, 32).replace(f'fill="{DIM}"', 'fill="#D5DCE8" style="font-weight:600"', 1)


def won(v):
    """억원 숫자 → «-8조 1,234억»"""
    jo, eok = divmod(round(abs(v)), 10000)
    return ("-" if v < 0 else "+") + (f"{jo}조 " if jo else "") + f"{eok:,}억"


def foreign_line(days, h):
    """날짜별 순매수를 쌓은 누적선. 0 에서 시작한다."""
    total, sums = 0, [0]
    for _, v in days:
        total += v
        sums.append(total)
    top, low, col = max(sums), min(sums), UP if total > 0 else DOWN
    x, y = lambda i: i * 800 / len(days), lambda v: 14 + (top - v) / (top - low or 1) * (h - 76)
    step = next(s * 10000 for s in (.1, .2, .5, 1, 2, 5, 10, 20, 50) if (top - low) / (s * 10000) < 4)  # 눈금 2~4개
    ticks = [i * step for i in range(-4, 5) if low <= i * step <= top]
    axis = "".join(f'<text x="920" y="{y(v) + 10:.1f}" text-anchor="end" font-size="28" fill="{"#fff" if v == 0 else "#D5DCE8"}">'
                   + (minus(f"{v / 10000:+g}조") if v else "0") + "</text>"
                   + (f'<line x2="822" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{LINE}" stroke-width="2"/>' if v else "") for v in ticks)
    line = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(sums))
    dates = "".join(f'<text x="{x(i + 1):.0f}" y="{h - 4}" text-anchor="{a}" font-size="27">{days[i][0].month}/{days[i][0].day}</text>'
                    for i, a in ((0, "start"), (len(days) // 2, "middle"), (len(days) - 1, "end")))
    return total, svg(920, h, f'<defs><linearGradient id="f" x2="0" y2="1"><stop stop-color="{col}" stop-opacity=".04"/>'
                      f'<stop offset="1" stop-color="{col}" stop-opacity=".3"/></linearGradient></defs>'
                      f'<polygon points="{x(0):.1f},{y(0):.1f} {line} {x(len(days)):.1f},{y(0):.1f}" fill="url(#f)"/>'
                      f'{axis}<line x2="822" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="#fff" stroke-width="2" stroke-dasharray="4 8"/>'
                      f'<polyline points="{line}" fill="none" stroke="{col}" stroke-width="5" stroke-linejoin="round"/>'
                      f'<circle cx="{x(len(days)):.1f}" cy="{y(total):.1f}" r="10" fill="{col}"/>{dates}')


def table(rows, y, height, left):
    x = ""
    for i, (a, b) in enumerate(rows):
        x += rule(y + i * height, i == 0) + box(80, y + i * height, 920, height,
            f'<b style="width:{left}px;font-size:33px;color:{GOLD}">{esc(a)}</b><span style="font-size:36px;font-weight:600">{minus(b)}</span>',
            "display:flex;align-items:center")
    return x


def stock_list(stocks, logos, mixed, size=41):
    """주도 섹터 = 업종별 묶음. 종목 강약(mixed) = 강세·약세로 나누고 이름 아래에 이유."""
    groups, y, x = {}, 492, rule(468, True)
    for tag, *stock in sorted(stocks, key=lambda s: s[3][0] == "-") if mixed else stocks:
        groups.setdefault(("약세" if stock[2][0] == "-" else "강세") if mixed else tag, []).append((*stock, tag if mixed else ""))
    row = min(120, (840 - 80 * len(groups)) // 6)
    for i, (head, items) in enumerate(groups.items()):
        x += (rule(y - 20, True) if i else "") + box(80, y, 920, 40, p(esc(head), 29, 700, GOLD))
        for j, (name, code, pct, why) in enumerate(items):
            icon = (f'<img src="{logos[code]}" style="width:58px;height:58px;border-radius:50%">' if logos.get(code) else
                    f'<i style="width:58px;height:58px;border-radius:50%;background:{CREAM};color:{NAVY};font:700 28px/58px SUIT;text-align:center">{esc(name[0])}</i>')
            x += box(80, y + 42 + j * row, 920, row, f'{icon}<div style="margin-left:22px">{p(esc(name), 36, 600)}'
                     + (p(minus(why), 28, 500, DIM, "margin-top:2px") if why else "") +
                     f'</div><b style="margin-left:auto;font-size:{size}px;color:{color(pct)}">{minus(pct)}</b>',
                     "display:flex;align-items:center;" + (f"border-top:2px solid {LINE}" if j else ""))
        y += 42 + row * len(items) + 38
    return x


def closing(day, title, rows, point):
    """마지막 장: 일정 + 관전 포인트"""
    ink = "text-align:center"
    links = "".join(f'<span>{a}<b style="color:{NAVY};margin-left:14px">{b}</b></span>' for a, b in
                    (("텔레그램", "t.me/demianresearch"), ("블로그", "blog.naver.com/demian_research")))
    return (base(day, "일정", "", [title], 400) + table(rows, 346, 106, 250)
            + box(0, 1030, 1080, 320, "", f"background:{CREAM}") + box(80, 1072, 920, 40, p("관전 포인트", 29, 700, "#7E560A", ink))
            + box(80, 1124, 920, 70, p(minus(point), 48, 700, NAVY, ink + ";letter-spacing:-.03em"))
            + box(80, 1222, 920, 2, "", "background:rgba(18,32,58,.18)")
            + box(80, 1248, 920, 44, f'<div style="display:flex;justify-content:space-between;font-size:27px;font-weight:500;color:#5D6677">{links}</div>'))


def pages(day, card, numbers, flows, k, bars, logos, foreign):
    photo = lambda key, default: card["사진"].get(key, default)
    out = [cover("kr_close", day, card["표지"]),
           base(day, photo("표지", "표지"), "국장 마감", card["표지"], 1000, True) + box(0, 520, 1080, 520, index_line(k))
           + three([(n, *numbers[n]) for n in ("코스피", "코스닥", "원·달러")], 1096),
           base(day, photo("수급", "수급"), "코스피 수급", card["수급"]) + box(80, 520, 920, 740, flow_bars(flows))]
    for key, kicker in (("섹터", "주도 섹터"), ("강약", "종목 강약")):
        if key in card:
            out.append(base(day, photo(key, "여의도"), kicker, card[key]) + stock_list(card["종목"], logos, key == "강약"))
    if "이벤트" in card:
        name, code = card["이벤트종목"]
        b = bars[code]
        pct = f"{(b[-1][4] / b[-2][4] - 1) * 100:+.2f}%"
        out.append(base(day, photo("이벤트", "여의도"), "주요 이벤트", card["이벤트"])
                   + box(80, 466, 920, 40, p(f"{esc(name)} 일봉, 최근 3개월", 30, 500, "#D5DCE8")) + box(80, 520, 920, 540, candles(b))
                   + three([("전일 종가", f"{b[-2][4]:,.0f}원", "#ffffff"), (f"{day.day}일 종가", f"{b[-1][4]:,.0f}원", "#ffffff"),
                            ("하루 등락", pct, color(pct))], 1116))
    high = f"{(k['high'] / k['prev'] - 1) * 100:+.2f}%"
    side = lambda a, v, c: "<div>" + p(a, 29, 500, DIM) + p(v, 36, 600, "#fff", "margin-top:10px") + p(minus(c), 44, 700, color(c), "margin-top:4px") + "</div>"
    arrow = (f'<svg width="120" height="40" fill="none" stroke="{GOLD}" stroke-width="4" stroke-linecap="round" '
             'stroke-linejoin="round" style="margin-top:44px"><path d="M14 20H106M92 7l14 13-14 13"/></svg>')
    reasons = [(n, card[n]) for n in ("상승 요인", "하락 요인", "지수 방어") if n in card]
    top, first, height = (470, 1292 - 84 * len(reasons), 84) if foreign else (504, 770, 150)
    chart = ""
    if foreign:
        total, line = foreign_line(foreign, first - 742)
        chart = (box(80, 672, 920, 40, p("외국인 코스피 누적 순매수, 최근 20거래일", 29, 500, DIM))
                 + box(80, 666, 920, 46, p(minus(won(total)), 34, 700, color(won(total)), "text-align:right")) + box(80, 712, 920, first - 742, line))
    out.append(base(day, photo("시황", "여의도"), "마감 시황", card["시황"]) + chart
               + box(180, top, 720, 190, '<div style="display:grid;grid-template-columns:1fr 120px 1fr;align-items:center;text-align:center">'
                     + side("코스피 장중 고점", f"{k['high']:,.2f}", high) + arrow + side("코스피 마감", *numbers["코스피"]) + "</div>")
               + table(reasons, first, height, 210) + (rule(first + height * len(reasons)) if reasons else ""))
    out.append(closing(day, "주요 일정", card["일정"], card["관전 포인트"]))
    return out


CSS = f"""*{{box-sizing:border-box;margin:0;font-style:normal}}body{{font-family:SUIT;word-break:keep-all;font-variant-numeric:tabular-nums;
letter-spacing:-.025em}}.c{{width:1080px;height:1350px;position:relative;overflow:hidden;background:{NAVY};color:#fff}}.b{{position:absolute}}
b{{font-weight:700}}p,span{{white-space:nowrap}}svg,img{{display:block;flex:none}}svg text{{font-family:SUIT}}
h2{{font-size:66px;line-height:1.36;letter-spacing:-.03em;font-weight:700;text-align:center;white-space:nowrap}}"""
FONT = "https://cdn.jsdelivr.net/gh/sun-typeface/SUIT@2/fonts/static/woff2/SUIT.css"
LOOK = """()=>{const o=[];if(![...document.fonts].some(f=>f.family.includes('SUIT')&&f.status=='loaded'))o.push('글꼴을 못 받음');
document.querySelectorAll('h2,p,span,b,svg text').forEach(e=>{const r=document.createRange();r.selectNodeContents(e);const q=r.getBoundingClientRect();
if(q.width&&(q.left<60||q.right>1020||q.bottom>1340))o.push('넘침: '+e.textContent.slice(0,20))});
document.querySelectorAll('img').forEach(e=>{if(!e.naturalWidth)o.push('그림이 안 열림')});return o}"""


def draw(htmls, folder):
    from playwright.sync_api import sync_playwright
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    files, trouble = [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge" if os.name == "nt" else None)
        page = browser.new_page(viewport={"width": 1080, "height": 1350})
        for i, x in enumerate(htmls, 1):
            page.set_content(f'<link rel="stylesheet" href="{FONT}"><style>{CSS}</style><div class="c">{x}</div>', wait_until="networkidle")
            page.evaluate("document.fonts.ready.then(()=>1)")
            trouble += [f"{i}장 {t}" for t in page.evaluate(LOOK)]
            files.append(folder / f"{i}.jpg")
            page.screenshot(path=str(files[-1]), type="jpeg", quality=94)
        browser.close()
    if trouble:
        raise Stop("[그리기] " + " / ".join(trouble))
    return files


def logo(code):
    try:
        return uri(get(f"https://static.toss.im/png-icons/securities/icn-sec-fill-{code}.png", raw=True), "png")
    except Stop:
        return None


def build(body, card_text, day):
    """글과 시세로 카드 HTML 을 만든다(브라우저 없이)."""
    card, (numbers, flows) = read_card_text(card_text), read_numbers(body)
    codes = list(dict.fromkeys([s[2] for s in card["종목"]] + ([card["이벤트종목"][1]] if "이벤트종목" in card else [])))
    with ThreadPoolExecutor(4) as pool:
        k, bars, logos = pool.submit(kospi, day), pool.map(lambda c: daily(c, day), codes), pool.map(logo, codes)
        k, bars, logos = k.result(), dict(zip(codes, bars)), dict(zip(codes, logos))
    check(card, numbers, k, bars)
    sold = flows[2][1] < 0 and "외국인" in " ".join([*card["시황"], card.get("하락 요인", "")])  # 외국인 매도가 이유인 날만
    foreign = foreign_days(day, flows[2][1]) if sold else None
    return pages(day, card, numbers, flows, k, bars, logos, foreign)


def make(body, card_text, day, folder):
    return draw(build(body, card_text, day), folder)


if __name__ == "__main__":
    body, text, day, folder = sys.argv[1:5]
    try:
        for f in make(Path(body).read_text(encoding="utf-8"), Path(text).read_text(encoding="utf-8"),
                      datetime.strptime(day, "%Y-%m-%d").date(), folder):
            print(f)
    except Stop as e:
        sys.exit(str(e))
