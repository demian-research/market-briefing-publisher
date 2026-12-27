"""뮤즈가 노션에 쓴 주간 글(본문 + card_bullets)로 인스타 카드 6~9장을 그린다. 디자인 부품은 card.py 것.

python card_weekly.py 본문.txt 카드문구.txt 2026-12-26(글 쓴 날) 결과폴더
지수·종목 숫자는 네이버·야후 시세와 맞춰 보고, 다르면 Stop 으로 멈춘다. 미국은 오름 초록, 내림 빨강.
"""
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import card as c
from card import DIM, DOWN, GOLD, LINE, UP, Stop, base, box, color, esc, minus, num, p, rule, svg

TITLES = ("표지", "수급", "국내", "강약", "미국", "미국강약", "이벤트")
US = {"다우": "^DJI", "S&P 500": "^GSPC", "나스닥": "^IXIC", "필라델피아 반도체": "^SOX"}
PCT = r"[+-]?\d+\.\d\d%"
us = lambda x: x.replace(UP, "#5CCB93").replace(DOWN, UP)


# ── 뮤즈 글 읽기 ─────────────────────────────────────

def read_card_text(text):
    card, bad = {"종목": [], "미국종목": [], "사건": [], "일정": [], "사진": {}}, []
    short = lambda v, *limits: len(v) == len(limits) and all(0 < len(a) <= n for a, n in zip(v, limits))
    for line in filter(None, map(str.strip, text.splitlines())):
        key, *v = [part.strip() for part in line.split("|")]
        if key in TITLES:
            ok = short(v, 16, 16)
            card[key] = v
        elif key == "종목":
            ok = short(v, 16, 14, 6, 9) and bool(re.fullmatch(r"[0-9A-Z]{6}", v[2]) and re.fullmatch(PCT, v[3]))
            card[key].append(v)
        elif key == "미국종목":
            ok = short(v, 14, 6, 9) and bool(re.fullmatch(r"[A-Z.-]+", v[1]) and re.fullmatch(PCT, v[2]))
            card[key].append(["", *v])
        elif key == "사건":
            ok = short(v, 6, 22, 26)
            card[key].append(v)
        elif key == "일정":
            ok = short(v, 12, 20)
            card[key].append(v)
        elif key == "관전 포인트":
            ok = short(v, 18)
            card[key] = "".join(v)
        elif key == "사진":
            ok = len(v) == 2 and v[0] in TITLES and v[1] in c.PHOTOS
            if ok:
                card[key][v[0]] = v[1]
        else:
            ok = False
        if not ok:
            bad.append(line)
    missing = [k for k in ("표지", "수급", "국내", "미국", "관전 포인트") if k not in card]
    missing += [] if card["일정"] else ["일정"]
    for title, rows, low, high in (("강약", "종목", 6, 6), ("미국강약", "미국종목", 6, 6), ("이벤트", "사건", 3, 5)):
        n = len(card[rows])
        if (title in card) != bool(n):
            missing.append(f"{title}과 {rows} 줄은 같이 있어야 함")
        elif n and not low <= n <= high:
            bad.append(f"{rows} 줄은 {low if low == high else f'{low}~{high}'}개(지금 {n}개)")
    if len(card["일정"]) > 6:
        bad.append("일정은 6개까지")
    if bad or missing:
        raise Stop("[카드 문구] 틀린 줄: " + " / ".join(bad) + " · 빠진 것: " + ", ".join(missing))
    return card


def read_numbers(body):
    """본문에서 지수·환율(값, 주간 등락)과 코스피 수급을 가져온다."""
    body = body.replace("\u3000", " ").replace("−", "-")
    found = {}
    for name in ("코스피", "코스닥", "원·달러", *US):
        m = re.search(rf"^{re.escape(name)} +([\d,.]+원?) +[^\d+-]*([+-][\d,.]+(?:%|원))", body, re.M)
        if not m:
            raise Stop(f"[본문] {name} 주간 숫자를 못 찾음")
        found[name] = (m[1], m[2])
    return found, c.read_flows(body)


# ── 시세 ─────────────────────────────────────────────

def week_of(written, days):
    """글 쓴 날 기준으로 마지막으로 끝난 주의 거래일과 그 전 거래일. 월·화에 쓰면 지난주."""
    if written.weekday() < 2:
        written -= timedelta(days=written.weekday() + 1)
    monday = written - timedelta(days=written.weekday())
    week, before = [d for d in days if monday <= d <= written], [d for d in days if d < monday]
    if not week or not before:
        raise Stop(f"[시세] {monday:%m/%d} 주의 자료가 없음")
    return week, before[-1]


def index_days(market):
    rows = c.get(f"https://m.stock.naver.com/api/index/{market}/price?pageSize=20&page=1")
    return {datetime.strptime(r["localTradedAt"][:10], "%Y-%m-%d").date(): num(r["closePrice"]) for r in reversed(rows)}


def yahoo_days(symbol):
    r = (c.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1mo&interval=1d")["chart"]["result"] or [{}])[0]
    zone = timezone(timedelta(seconds=r.get("meta", {}).get("gmtoffset", 0)))
    closes = r.get("indicators", {}).get("quote", [{}])[0].get("close", [])
    return {datetime.fromtimestamp(t, zone).date(): v for t, v in zip(r.get("timestamp", []), closes) if v}


def change(prices, written):
    week, before = week_of(written, sorted(prices))
    return prices[week[-1]], (prices[week[-1]] / prices[before] - 1) * 100


def market(written):
    kospi, kosdaq = index_days("KOSPI"), index_days("KOSDAQ")
    week, before = week_of(written, sorted(kospi))
    minutes = c.get("https://api.stock.naver.com/chart/domestic/index/KOSPI/minute?"
                    f"startDateTime={week[0]:%Y%m%d}0900&endDateTime={week[-1]:%Y%m%d}1532")
    line = [m["currentPrice"] for m in minutes]
    if len({m["localDateTime"][:8] for m in minutes}) != len(week) or len(line) < 100 * len(week):
        raise Stop("[시세] 코스피 분봉이 모자람")
    steps = lambda prices: [(prices[b] / prices[a] - 1) * 100 for a, b in zip([before, *week], week)]
    return {"week": week, "prev": kospi[before], "line": line, "코스피": kospi, "코스닥": kosdaq,
            "days": {"코스피": steps(kospi), "코스닥": steps(kosdaq)}}


def check(card, numbers, k, prices, written):
    """뮤즈가 쓴 주간 숫자가 시세와 같은지, 국내 종목 이름과 코드가 맞는지."""
    wrong = []
    for name in ("코스피", "코스닥", *US):
        price, move = change(k[name] if name in k else prices[US[name]], written)
        if abs(num(numbers[name][0]) - price) > 0.02 or abs(num(numbers[name][1]) - move) > 0.011:
            wrong.append(f"{name} {numbers[name][0]} {numbers[name][1]} ↔ 시세 {price:,.2f} {move:+.2f}%")
    for _, name, code, pct in card["종목"] + card["미국종목"]:
        move = change(prices[code], written)[1]
        if abs(num(pct) - move) > 0.011:
            wrong.append(f"{name} 주간 {pct} ↔ 시세 {move:+.2f}%")
    for _, name, code, _ in card["종목"]:
        real = c.get(f"https://m.stock.naver.com/api/stock/{code}/basic")["stockName"]
        if name.replace(" ", "") != real.replace(" ", ""):
            wrong.append(f"{name}({code}) ↔ 실제 이름 {real}")
    if wrong:
        raise Stop("[숫자 확인] " + " / ".join(wrong))


# ── 그리기 ───────────────────────────────────────────

day_name = lambda d: f"{d.day}일 ({'월화수목금토일'[d.weekday()]})"


def week_line(k):
    chart, n = c.index_line(k).replace('height="520"', 'height="590"', 1), len(k["week"])
    chart = chart[:chart.index('<line x1="80" x2="124"')]
    for i, d in enumerate(k["week"]):
        x = 1000 / n * i
        chart += f'<line x1="{x:.0f}" x2="{x:.0f}" y1="18" y2="434" stroke="{LINE}" stroke-width="2"/>' if i else ""
        chart += f'<text x="{max(x + 500 / n, 122):.0f}" y="488" text-anchor="middle">{day_name(d)}</text>'
    return (chart + f'<line x1="80" x2="124" y1="540" y2="540" stroke="{DIM}" stroke-width="2" stroke-dasharray="4 8"/>'
            f'<text x="138" y="550">전주 종가 {k["prev"]:,.2f}</text></svg>')


def day_bars(values, unit):
    zero, step, x = 52 + max(0, *values) * unit, 920 / len(values), ""
    for i, v in enumerate(values):
        label, cx, h = f"{v:+.2f}%", step * (i + .5), abs(v) * unit
        x += f'<rect x="{cx - 50:.1f}" y="{zero - h if v > 0 else zero:.1f}" width="100" height="{h:.1f}" fill="{color(label)}"/>'
        x += (f'<text x="{cx:.1f}" y="{zero - h - 14 if v > 0 else zero + h + 38:.1f}" text-anchor="middle" font-size="32" '
              f'font-weight="700" fill="{color(label)}">{minus(label)}</text>')
    return svg(920, 330, x + f'<line x2="920" y1="{zero:.1f}" y2="{zero:.1f}" stroke="{DIM}" stroke-width="2"/>')


def two_markets(k, numbers):
    unit = min(45, *(225 / (max(0, *v) - min(0, *v) or 1) for v in k["days"].values()))
    x = ""
    for name, y in (("코스피", 490), ("코스닥", 890)):
        move = numbers[name][1]
        x += (box(80, y, 920, 44, f'<div style="display:flex;justify-content:space-between">{p(name, 33, 700, GOLD)}'
                  f'<p style="font-size:32px;font-weight:600">주간 <b style="color:{color(move)}">{minus(move)}</b></p></div>')
              + box(80, y + 50, 920, 330, day_bars(k["days"][name], unit)))
    cells = "".join(p(day_name(d), 29, 500, DIM, "text-align:center") for d in k["week"])
    return x + box(80, 1262, 920, 40, f'<div style="display:grid;grid-template-columns:repeat({len(k["week"])},1fr)">{cells}</div>')


def side_bars(numbers):
    top, x = max(abs(num(numbers[n][1])) for n in US) or 1, ""
    for i, name in enumerate(US):
        (price, move), y = numbers[name], i * 186
        w, up = abs(num(move)) / top * 300, move[0] != "-"
        x += (f'<text y="{y + 40}" font-size="36" font-weight="600" fill="#fff">{esc(name)}</text>'
              f'<text x="920" y="{y + 40}" text-anchor="end" font-size="32">{price}</text>'
              f'<rect x="{460 if up else 460 - w:.1f}" y="{y + 66}" width="{w:.1f}" height="52" fill="{color(move)}"/>'
              f'<text x="{460 + w + 18 if up else 460 - w - 18:.1f}" y="{y + 104}" text-anchor="{"start" if up else "end"}" '
              f'font-size="34" font-weight="700" fill="{color(move)}">{minus(move)}</text>'
              f'<line x1="460" x2="460" y1="{y + 58}" y2="{y + 126}" stroke="{DIM}" stroke-width="2"/>')
    return svg(920, 186 * len(US), x)


def events(rows):
    h, x = min(190, 780 // len(rows)), ""
    for i, (day, what, why) in enumerate(rows):
        x += rule(476 + i * h, i == 0) + box(80, 476 + i * h, 920, h, f'<b style="width:170px;font-size:33px;color:{GOLD}">{esc(day)}</b><div>'
             + p(minus(what), 36, 600) + p(minus(why), 29, 500, DIM, "margin-top:4px") + "</div>", "display:flex;align-items:center")
    return x + rule(476 + h * len(rows))


def pages(card, numbers, flows, k, logos):
    first, last = k["week"][0], k["week"][-1]
    span = f"{first:%Y.%m.%d} – {last:%m.%d}"
    page = lambda key, kicker, photo: base(span, card["사진"].get(key, photo), kicker, card[key])
    out = [c.cover("weekly", span, card["표지"]),
           base(span, card["사진"].get("표지", "표지"), "주간 시황", card["표지"], 1000, True) + box(0, 490, 1080, 590, week_line(k))
           + c.three([(n, *numbers[n]) for n in ("코스피", "코스닥", "원·달러")], 1120, 36),
           page("수급", "코스피 주간 수급", "수급") + box(80, 520, 920, 740, c.flow_bars(flows, 36)),
           page("국내", "국내 증시", "여의도") + two_markets(k, numbers)]
    if "강약" in card:
        out.append(page("강약", "국내 종목 강약", "여의도") + c.stock_list(card["종목"], logos, True, 36))
    out.append(us(page("미국", "미국 증시", "AI") + box(80, 510, 920, 760, side_bars(numbers))))
    if "미국강약" in card:
        out.append(us(page("미국강약", "미국 종목 강약", "반도체") + c.stock_list(card["미국종목"], logos, True, 36)))
    if "이벤트" in card:
        out.append(page("이벤트", "주요 이벤트", "여의도") + events(card["사건"]))
    return [*out, c.closing(span, "다음 주 주요 일정", card["일정"], card["관전 포인트"])]


def build(body, card_text, written):
    card, (numbers, flows) = read_card_text(card_text), read_numbers(body)
    korea, america = [s[2] for s in card["종목"]], [s[2] for s in card["미국종목"]]
    korean = lambda code: {b[0]: b[4] for b in c.daily(code, k["week"][-1])}
    with ThreadPoolExecutor(6) as pool:
        k, yahoo, logos = pool.submit(market, written), pool.map(yahoo_days, [*US.values(), *america]), pool.map(c.logo, korea + america)
        k = k.result()
        prices = {**dict(zip([*US.values(), *america], yahoo)), **dict(zip(korea, pool.map(korean, korea)))}
        logos = dict(zip(korea + america, logos))
    check(card, numbers, k, prices, written)
    return pages(card, numbers, flows, k, logos)


if __name__ == "__main__":
    body, text, day, folder = sys.argv[1:5]
    try:
        for f in c.draw(build(Path(body).read_text(encoding="utf-8"), Path(text).read_text(encoding="utf-8"),
                              datetime.strptime(day, "%Y-%m-%d").date()), folder):
            print(f)
    except Stop as e:
        sys.exit(str(e))
