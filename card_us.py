"""뮤즈가 노션에 쓴 미장 마감 글(본문 + card_bullets)로 인스타 카드 6~8장을 그린다. 디자인 부품은 card.py 것.

python card_us.py 본문.txt 카드문구.txt 2026-12-23(글 쓴 한국 날짜) 결과폴더
지수·업종·종목·금리·유가는 야후 종가로 그리고, 뮤즈 숫자와 다르면 Stop 으로 멈춘다. 오름 초록, 내림 빨강(한국 증시 영향만 한국식).
"""
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import card as c
import card_event as e
from card import DIM, GOLD, Stop, base, box, color, minus, num, p, rule, svg
from card_weekly import PCT, us

TITLES = ("표지", "업종", "강약", "이벤트", "지표", "영향")
INDEX = {"다우": "^DJI", "S&P 500": "^GSPC", "나스닥": "^IXIC", "필라델피아 반도체": "^SOX"}
SECTORS = {"XLK": "기술", "XLC": "커뮤니케이션", "XLY": "경기소비재", "XLP": "필수소비재", "XLF": "금융", "XLV": "헬스케어",
           "XLI": "산업재", "XLE": "에너지", "XLU": "유틸리티", "XLB": "소재", "XLRE": "부동산"}
MACRO = {"미국 10년물 금리": "^TNX", "달러인덱스": "DX-Y.NYB", "WTI 유가": "CL=F", "VIX (변동성 지수)": "^VIX"}


# ── 뮤즈 글 읽기 ─────────────────────────────────────

def read_card_text(text):
    card, bad = {"미국종목": [], "한국영향": [], "일정": [], "사진": {}}, []
    fits = lambda v, *limits: len(v) == len(limits) and all(0 < len(a) <= n for a, n in zip(v, limits))
    for line in filter(None, map(str.strip, text.splitlines())):
        key, *v = [part.strip() for part in line.split("|")]
        if key in TITLES:
            ok = fits(v, 16, 16)
            card[key] = v
        elif key == "미국종목":
            ok = fits(v, 16, 14, 6, 9) and bool(re.fullmatch(r"[A-Z.-]+", v[2]) and re.fullmatch(PCT, v[3]))
            card[key].append(v)
        elif key == "이벤트종목":
            ok = fits(v, 14, 6) and bool(re.fullmatch(r"[A-Z.-]+", v[1]))
            card[key] = v
        elif key == "한국영향":
            ok = fits(v, 4, 18, 24, 2) and v[3] in e.TONE
            card[key].append(v)
        elif key == "일정":
            ok = fits(v, 12, 20)
            card[key].append(v)
        elif key == "관전 포인트":
            ok = fits(v, 18)
            card[key] = "".join(v)
        elif key == "사진":
            ok = len(v) == 2 and v[0] in TITLES and v[1] in c.PHOTOS
            if ok:
                card[key][v[0]] = v[1]
        else:
            ok = False
        if not ok:
            bad.append(line)
    missing = [k for k in ("표지", "업종", "지표", "영향", "관전 포인트") if k not in card]
    missing += [] if card["일정"] else ["일정"]
    if ("강약" in card) != bool(card["미국종목"]):
        missing.append("강약과 미국종목 줄은 같이 있어야 함")
    elif "강약" in card and len(card["미국종목"]) != 6:
        bad.append(f"미국종목은 꼭 6개(지금 {len(card['미국종목'])}개)")
    if ("이벤트" in card) != ("이벤트종목" in card):
        missing.append("이벤트와 이벤트종목은 둘 다 있거나 둘 다 없어야 함")
    if not 3 <= len(card["한국영향"]) <= 4:
        bad.append(f"한국영향 줄은 3~4개(지금 {len(card['한국영향'])}개)")
    if len(card["일정"]) > 6:
        bad.append("일정은 6개까지")
    if bad or missing:
        raise Stop("[카드 문구] 틀린 줄: " + " / ".join(bad) + " · 빠진 것: " + ", ".join(missing))
    return card


def read_numbers(body):
    """본문의 지수 줄(값, 하루 등락)."""
    body, found = body.replace("\u3000", " ").replace("−", "-"), {}
    for name in INDEX:
        m = re.search(rf"^{re.escape(name)} +([\d,.]+) +[^\d+-]*([+-][\d.]+%)", body, re.M)
        if not m:
            raise Stop(f"[본문] {name} 숫자를 못 찾음")
        found[name] = (m[1], m[2])
    return found


# ── 시세 ─────────────────────────────────────────────

def closes(symbol, span="3mo", step="1d"):
    r = (c.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={span}&interval={step}")["chart"]["result"] or [{}])[0]
    zone = timezone(timedelta(seconds=r.get("meta", {}).get("gmtoffset", 0)))
    q = r.get("indicators", {}).get("quote", [{}])[0].get("close", [])
    return [(datetime.fromtimestamp(t, zone).date(), v) for t, v in zip(r.get("timestamp", []), q) if v]


def market(written, symbols):
    """글 쓴 한국 날짜 바로 전 미국 거래일의 시세. 날짜마다 마지막 값 하나."""
    with ThreadPoolExecutor(8) as pool:
        minutes = pool.submit(closes, "%5EGSPC", "1mo", "5m")
        data = dict(zip(symbols, map(dict, pool.map(closes, symbols))))
    day = max((d for d in data["^GSPC"] if d < written), default=None)
    if not day or written - day > timedelta(days=3):
        raise Stop(f"[시세] {written:%m/%d} 전 미국 거래일 자료가 없음")
    late = [s for s, v in data.items() if day not in v]
    line = [v for d, v in minutes.result() if d == day]
    if late or len(line) < 30:
        raise Stop(f"[시세] {day:%m/%d} 자료가 아직 없음: " + ", ".join(late or ["S&P 500 5분 값"]))
    return day, {s: [v[d] for d in sorted(v) if d <= day] for s, v in data.items()}, line


move = lambda v: (v[-1] / v[-2] - 1) * 100
pct = lambda v: f"{v:+.2f}%"


def check(card, text, body, numbers, data):
    """뮤즈 숫자가 시세와 같은지, 카드에 쓴 다른 숫자가 본문이나 시세에 있는지."""
    wrong = []
    for name, symbol in INDEX.items():
        v = data[symbol]
        if abs(num(numbers[name][0]) - v[-1]) > 0.02 or abs(num(numbers[name][1]) - move(v)) > 0.011:
            wrong.append(f"{name} {' '.join(numbers[name])} ↔ 시세 {v[-1]:,.2f} {pct(move(v))}")
    for _, name, code, change in card["미국종목"]:
        if abs(num(change) - move(data[code])) > 0.011:
            wrong.append(f"{name}({code}) {change} ↔ 시세 {pct(move(data[code]))}")
    if wrong:
        raise Stop("[숫자 확인] " + " / ".join(wrong))
    drawn = [pct(move(data[s])) for s in (*SECTORS, *MACRO.values())] + [f"{data['^TNX'][-1]:.2f}%", f"{int(data['^TNX'][-1])}%", f"{data['CL=F'][-1]:.2f}달러"]  # «5%대»도 됨
    extra = e.not_in_body(text, "\n".join([body, *drawn]), ("미국종목", "일정"))
    if extra:
        raise Stop("[본문과 다름] 카드의 이 숫자가 본문에 없음: " + ", ".join(dict.fromkeys(extra)))


# ── 그리기 ───────────────────────────────────────────

def sector_bars(data):
    rows = sorted(((name, move(data[s])) for s, name in SECTORS.items()), key=lambda r: -r[1])
    low, high = max(0, -rows[-1][1]), max(0, rows[0][1])
    unit = 360 / (low + high or 1)
    zero, x = 385 + low * unit, ""
    for i, (name, v) in enumerate(rows):
        y, w, up, label = i * 68, abs(v) * unit, v >= 0, pct(v)
        x += (f'<text y="{y + 38}" font-size="32" font-weight="600" fill="#fff">{name}</text>'
              f'<rect x="{zero if up else zero - w:.1f}" y="{y + 10}" width="{w:.1f}" height="40" fill="{color(label)}"/>'
              f'<text x="{zero + w + 14 if up else zero - w - 14:.1f}" y="{y + 41}" text-anchor="{"start" if up else "end"}" '
              f'font-size="32" font-weight="700" fill="{color(label)}">{minus(label)}</text>')
    return svg(920, 760, x + f'<line x1="{zero:.1f}" x2="{zero:.1f}" y2="{len(rows) * 68 - 8}" stroke="{DIM}" stroke-width="2"/>')


def macro(data):
    x = ""
    for i, (name, symbol) in enumerate(MACRO.items()):
        v, y = data[symbol][-21:], 470 + i * 200
        high, low, last = max(v), min(v), v[-1]
        change = f"{(v[-1] - v[-2]) * 100:+.1f}bp" if symbol == "^TNX" else pct(move(v))
        value = {"^TNX": f"{last:.2f}%", "CL=F": f"${last:.2f}"}.get(symbol, f"{last:.2f}")
        spot = lambda q: 16 + (high - q) / (high - low or 1) * 108
        points = " ".join(f"{4 + k * 400 / (len(v) - 1):.0f},{spot(q):.1f}" for k, q in enumerate(v))
        x += rule(y, i == 0) + box(80, y + 34, 480, 150, p(name, 30, 600, DIM)
                                   + p(f'{value} <b style="font-size:32px;color:{DIM};margin-left:16px">{minus(change)}</b>', 36, 600, "#fff", "margin-top:12px"))
        x += box(580, y + 30, 420, 140, svg(420, 140, f'<polyline points="{points}" fill="none" stroke="{GOLD}" stroke-width="4" stroke-linejoin="round"/>'
                                            f'<circle cx="404" cy="{spot(last):.1f}" r="8" fill="{GOLD}"/>'))
    return x + box(80, 1276, 920, 40, p("그래프는 최근 20거래일 흐름", 27, 500, DIM))


def pages(day, card, numbers, data, line, bars, logos):
    page = lambda key, kicker, photo: base(day, card["사진"].get(key, photo), kicker, card[key])
    chart = c.index_line({"line": line, "prev": data["^GSPC"][-2]}).replace("전일 종가", "S&amp;P 500 전일 종가")
    out = [c.cover("us_close", day, card["표지"]),
           us(base(day, card["사진"].get("표지", "금리"), "미국 증시 마감", card["표지"], 1000, True) + box(0, 520, 1080, 520, chart)
              + c.three([(n, *numbers[n]) for n in ("다우", "S&P 500", "나스닥")], 1096, 36)),
           us(page("업종", "업종별 등락", "AI") + box(80, 500, 920, 770, sector_bars(data)))]
    if "강약" in card:
        out.append(us(page("강약", "종목 강약", "반도체") + c.stock_list(card["미국종목"], logos, True, 36)))
    if "이벤트" in card:
        out.append(page("이벤트", "주요 이벤트", "여의도") + e.price(*card["이벤트종목"], bars))
    return [*out, page("지표", "금리·달러·유가", "환율") + macro(data),
            page("영향", "한국 증시 영향", "여의도") + e.table(card["한국영향"], left=170),
            c.closing(day, "주요 일정", card["일정"], card["관전 포인트"])]


def build(body, card_text, written):
    card, numbers = read_card_text(card_text), read_numbers(body)
    codes = [s[2] for s in card["미국종목"]]
    day, data, line = market(written, list(dict.fromkeys([*INDEX.values(), *SECTORS, *MACRO.values(), *codes])))
    check(card, card_text, body, numbers, data)
    bars = e.stock(*card["이벤트종목"], day) if "이벤트" in card else None
    if bars and bars[-1][0] != day:
        raise Stop(f"[시세] {card['이벤트종목'][0]} {day:%m/%d} 주가가 아직 없음")
    with ThreadPoolExecutor(6) as pool:
        logos = dict(zip(codes, pool.map(c.logo, codes)))
    return pages(day, card, numbers, data, line, bars, logos)


if __name__ == "__main__":
    body, text, day, folder = sys.argv[1:5]
    try:
        for f in c.draw(build(Path(body).read_text(encoding="utf-8"), Path(text).read_text(encoding="utf-8"),
                              datetime.strptime(day, "%Y-%m-%d").date()), folder):
            print(f)
    except Stop as e:
        sys.exit(str(e))
