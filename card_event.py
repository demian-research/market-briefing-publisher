"""뮤즈가 노션에 쓴 주요 이벤트 글(본문 + card_bullets)로 인스타 카드 3~10장을 그린다. 디자인 부품은 card.py 것.

python card_event.py 본문.txt 카드문구.txt 2026-12-27(글 쓴 날) 결과폴더
본문 첫 줄 = 글 제목(표지에 이벤트 이름으로 들어감). 표지와 마지막 장은 늘 있고, 가운데 '장'은 뮤즈가 글에 맞는 모양(문구·점·막대·그래프·표·영향·주가)을 고른다.
카드의 숫자는 본문에 있는 것이어야 한다. 주가는 야후 시세로 그린다.
"""
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import card as c
from card import DIM, DOWN, GOLD, LINE, NAVY, UP, Stop, base, box, esc, minus, p, rule, svg
from card_weekly import us

GRAY = "#8C99B0"
TONE = {"긍정": UP, "중립": DIM, "부담": DOWN}
TURN = {"인상": UP, "긴축": UP, "인하": DOWN, "완화": DOWN}
ROWS = {"문구": (2, 3), "점": (2, 10), "막대": (1, 3), "그래프": (1, 1), "표": (3, 4), "영향": (3, 4), "주가": (1, 1)}  # 장 하나의 줄 수
BAR = r"(\S{1,6}) ([+-]?[\d,]+(?:\.\d+)?)(\D{0,5})"


# ── 뮤즈 글 읽기 ─────────────────────────────────────

def read_card_text(text):
    card, bad = {"장": [], "일정": []}, []
    now, fits = None, lambda v, *limits: len(v) == len(limits) and all(0 < len(a) <= n for a, n in zip(v, limits))
    for line in filter(None, map(str.strip, text.splitlines())):
        key, *v = [part.strip() for part in line.split("|")]
        if key in ("표지", "장"):
            name = [v.pop(0)] if key == "장" and v else ["주요 이벤트"]
            photo = v.pop() if len(v) == 3 else ("표지" if key == "표지" else "여의도")
            ok = fits(name + v, 14, 16, 16) and photo in (*c.PHOTOS, "표지") and (key == "장" or key not in card)
            now = {"이름": name[0], "제목": v, "사진": photo}
            if key == "장":
                card["장"].append(now)
            else:
                card["표지"] = now
        elif key == "일정":
            ok = fits(v, 12, 20)
            card[key].append(v)
        elif key == "관전 포인트":
            ok = fits(v, 18)
            card[key] = "".join(v)
        elif now is None:
            ok = False
        else:
            ok = {"문구": lambda: fits(v, 14, 44, 6), "표": lambda: fits(v, 5, 20, 26), "설명": lambda: fits(v, 30),
                  "점": lambda: fits(v[:2], 6, 2) and v[1].isdigit() and 0 < int(v[1]) and len(v) in (2, 3) and len("".join(v[2:])) <= 8,
                  "막대": lambda: 3 <= len(v) <= 4 and len(v[0]) <= 16 and all(re.fullmatch(BAR, a) for a in v[1:])
                  and len({re.fullmatch(BAR, a)[3].strip() for a in v[1:]}) == 1,
                  "영향": lambda: fits(v, 4, 18, 24, 2) and v[3] in TONE, "주가": lambda: fits(v, 14, 6) and bool(re.fullmatch(r"[0-9A-Z.-]+", v[1])),
                  "그래프": lambda: fits(v, 20, 2) and v[1] in ("계단", "선"), "수치": lambda: fits(v, 10, 10),
                  "값": lambda: fits(v, 8, 10) and bool(re.fullmatch(r"[+-]?[\d,]+(\.\d+)?\D{0,4}", v[1]))}.get(key, lambda: False)()
            now.setdefault(key, []).append(v)
        if not ok:
            bad.append(line)
    if not bad:
        bad = [f"{s['이름']}: {why}" for s in ([card["표지"]] if "표지" in card else []) + card["장"] for why in [shape(s, s is card.get("표지"))] if why]
    missing = [k for k in ("표지", "장", "일정", "관전 포인트") if not card.get(k)]
    if len(card["장"]) > 7 or len(card["일정"]) > 6:
        bad.append("장은 7개, 일정은 6개까지")
    if bad or missing:
        raise Stop("[카드 문구] 틀린 줄: " + " / ".join(bad) + " · 빠진 것: " + ", ".join(missing))
    return card


def shape(s, cover):
    """장 하나에 담긴 줄이 맞게 짝지어졌는지. 틀리면 이유."""
    kinds, values = [k for k in ROWS if k in s], s.get("값", [])
    if cover:
        if set(kinds) - {"그래프"} or "설명" in s:
            return "표지에는 그래프와 수치만"
        if "수치" in s and not 2 <= len(s["수치"]) <= 3:
            return "수치는 2~3개"
    else:
        main = [k for k in kinds if k != "표"] or kinds
        if len(main) != 1 or "수치" in s:
            return "장마다 모양은 하나만(문구·점·막대·그래프·표·영향·주가)"
        low, high = ROWS[main[0]]
        if not low <= len(s[main[0]]) <= high:
            return f"{main[0]} 줄은 {low}~{high}개"
        if main[0] != "표" and "표" in s and len(s["표"]) > {"막대": 2, "그래프": 1}.get(main[0], 0):
            return "표는 막대 아래 2줄, 그래프 아래 1줄까지"
        if main[0] == "점" and len(s["점"]) > 5 and any(len("".join(r[2:])) > 4 for r in s["점"]):
            return "점이 6칸 이상이면 표시는 4자까지"
        if "설명" in s and (main[0] not in ("점", "막대") or len(s["설명"]) > 1):
            return "설명은 점·막대 장에 한 줄만"
        if main[0] == "막대" and len(s["막대"]) == 1 and "표" not in s:
            return "막대가 하나면 표 1~2줄을 같이"
        if main[0] == "막대" and bars_height(s) > 800 - 48 * ("설명" in s):
            return "막대가 너무 많음"
    if bool(values) != ("그래프" in s):
        return "그래프와 값 줄은 같이 있어야 함"
    if values:
        step = s["그래프"][0][1] == "계단"
        if len({re.sub(r"[\d,.+-]", "", v) for _, v in values}) > 1 or not (2 if step else 4) <= len(values) <= (12 if step else 24):
            return "값은 단위가 같아야 하고 계단 2~12개, 선 4~24개"
        if step and not all(re.fullmatch(r"20\d\d\.(1[0-2]|[1-9])", when) for when, _ in values):
            return "계단의 때는 2026.7 처럼"


def not_in_body(text, body, skip):
    """카드 문구의 숫자 중 본문에 없는 것. skip 으로 시작하는 줄은 안 본다."""
    clean = lambda s: s.replace("\u3000", " ").replace("−", "-")
    unit = r"(?<![\d.,])([+-]?)(\d[\d,]*(?:\.\d+)?)\s*(%p|%|bp|원|달러|조|억|만|배)"
    have, wrong = {("".join(m[1:]), m[0]) for m in re.findall(unit, clean(body))}, []
    for line in clean(text).splitlines():
        for sign, n, u in re.findall(unit, "" if line.strip().startswith(skip) else line):
            if not any(k == n + u and (s == sign or not s or not sign) for k, s in have):
                wrong.append(sign + n + u)
    return wrong


def check(card, text, body):
    """카드에 쓴 숫자가 본문에도 있는지. 그래프의 지난 값은 본문에 없어도 된다."""
    wrong, plain = not_in_body(text, body, ("값", "일정")), set(re.findall(r"\d[\d,]*(?:\.\d+)?", body))
    for s in [card["표지"], *card["장"]]:
        for value in [v[1] for v in s.get("점", [])] + [a for v in s.get("막대", []) for a in v[1:]] + [v[1] for v in s.get("값", [])[-1:]]:
            n = re.findall(r"\d[\d,]*(?:\.\d+)?", value)[-1]
            if n not in plain:
                wrong.append(value)
    if wrong:
        raise Stop("[본문과 다름] 카드의 이 숫자가 본문에 없음: " + ", ".join(dict.fromkeys(wrong)))


# ── 시세 ─────────────────────────────────────────────

def stock(name, code, day):
    """끝난 거래일까지의 일봉. 숫자로 시작하면 국내, 영문자면 미국."""
    korean = code[0].isdigit()
    for symbol in (f"{code}.KS", f"{code}.KQ") if korean else (code,):
        try:
            r = (c.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=6mo&interval=1d")["chart"]["result"] or [{}])[0]
        except Stop:
            continue
        meta, q = r.get("meta", {}), r.get("indicators", {}).get("quote", [{}])[0]
        zone = timezone(timedelta(seconds=meta.get("gmtoffset", 0)))
        bars = [(datetime.fromtimestamp(t, zone).date(), *v) for t, *v in
                zip(r.get("timestamp", []), *(q.get(k, []) for k in ("open", "high", "low", "close"))) if all(v)]
        end = datetime.fromtimestamp(meta.get("currentTradingPeriod", {}).get("regular", {}).get("end", 0), zone)
        bars = [b for b in bars if b[0] <= day and not (b[0] == end.date() and datetime.now(zone) < end)]
        if len(bars) > 20 and day - bars[-1][0] < timedelta(days=7):
            break
    else:
        raise Stop(f"[시세] {name}({code}) 주가를 못 받음")
    if korean:
        real = c.get(f"https://m.stock.naver.com/api/stock/{code}/basic")["stockName"]
        if name.replace(" ", "") != real.replace(" ", ""):
            raise Stop(f"[카드 문구] {name}({code}) ↔ 실제 이름 {real}")
    return bars


# ── 그리기 ───────────────────────────────────────────

num = lambda s: float(re.sub(r"[^\d.+-]", "", s))


def graph(name, kind, values, day):
    """계단 = 바뀐 달만 받아 계단으로, 선 = 점마다 이어서."""
    v = [num(x) for _, x in values]
    top, low = max(v), min(v)
    y = lambda a: 60 + (top - a) / (top - low or 1) * 320
    if kind == "계단":
        month = lambda s: int(s.split(".")[0]) * 12 + int(s.split(".")[1])
        first, last = month(values[0][0]), max(day.year * 12 + day.month, month(values[-1][0]) + 1)
        x = lambda q: 80 + (q - first) / (last - first) * 840
        at = [x(month(when)) for when, _ in values] + [x(last)]
        points = [(at[i + k], y(a)) for i, a in enumerate(v) for k in (0, 1)]
        middle = [(at[i] + at[i + 1]) / 2 for i in range(len(v))]
        middle[0], middle[-1] = 80, 1000
        ticks = [(x(q), f"{q // 12}년") for q in range(first, last + 1) if q % 12 == 1 or q == first]
        ticks = [t for i, t in enumerate(ticks) if i + 1 == len(ticks) or ticks[i + 1][0] - t[0] > 110]
        anchor = "start"
    else:
        middle = [110 + 860 * i / (len(v) - 1) for i in range(len(v))]
        points, anchor = list(zip(middle, map(y, v))), "middle"
        gap = -(-len(v) // 6)
        ticks = [(middle[i], values[i][0]) for i in range(len(v) - 1, -1, -gap)]
    shown = range(len(v)) if kind == "선" and len(v) <= 7 else {0, len(v) - 1, v.index(top), v.index(low)}
    out = "".join(f'<line x1="{q:.0f}" x2="{q:.0f}" y1="434" y2="446" stroke="{DIM}" stroke-width="2"/>'
                  f'<text x="{q:.0f}" y="484" text-anchor="{anchor}">{esc(t)}</text>' for q, t in ticks)
    for i in shown:
        under = v[i] == low and low != top and i not in (0, len(v) - 1) or kind == "선" and 0 < i < len(v) - 1 and v[i] < min(v[i - 1], v[i + 1])
        edge = {0: ("start", 80), len(v) - 1: ("end", 1000)}.get(i) if kind == "계단" or len(values[i][1]) > 5 else None
        a, at_x = edge or ("middle", middle[i])
        out += (f'<text x="{at_x:.0f}" y="{y(v[i]) + (46 if under else -22):.0f}" text-anchor="{a}" font-size="32" font-weight="700" '
                f'fill="#fff">{minus(values[i][1])}</text>')
    line = " ".join(f"{a:.1f},{b:.1f}" for a, b in points)
    return (box(80, 520, 920, 40, p(esc(name), 29, 500, DIM)) + box(0, 572, 1080, 500, svg(1080, 500,
            f'<defs><linearGradient id="g" x2="0" y2="1"><stop stop-color="{GOLD}" stop-opacity=".26"/><stop offset="1" stop-color="{GOLD}" '
            f'stop-opacity=".03"/></linearGradient></defs><polygon points="{points[0][0]:.1f},434 {line} {points[-1][0]:.1f},434" fill="url(#g)"/>'
            f'<line x1="80" x2="1000" y1="434" y2="434" stroke="{LINE}" stroke-width="2"/>'
            f'<polyline points="{line}" fill="none" stroke="{GOLD}" stroke-width="5" stroke-linejoin="round"/>'
            f'<circle cx="{points[-1][0]:.0f}" cy="{points[-1][1]:.0f}" r="10" fill="{GOLD}"/>{out}')))


def numbers(rows):
    cells = "".join(f'<div style="{"border-left:2px solid " + LINE if i else ""}">{p(esc(a), 29, 500, DIM)}'
                    f'{p(minus(b), 36, 600, "#fff", "margin-top:10px")}</div>' for i, (a, b) in enumerate(rows))
    return box(80, 1140, 920, 120, f'<div style="display:grid;grid-template-columns:repeat({len(rows)},1fr);text-align:center">{cells}</div>')


def words(rows):
    x = box(98, 520, 4, 250 * (len(rows) - 1), "", f"background:{LINE}")
    for i, (when, text, tag) in enumerate(rows):
        y, col = 490 + i * 250, TURN.get(tag, GOLD)
        x += box(86, y + 18, 28, 28, "", f"border-radius:50%;background:{col if i == len(rows) - 1 else NAVY};border:4px solid {col}")
        x += box(160, y, 840, 200, '<div style="display:flex;justify-content:space-between;align-items:center;height:64px">'
                 + p(esc(when), 30, 600, DIM) + p(esc(tag), 32, 700, col) + "</div>"
                 + p(f"“{minus(text)}”", 38, 600, "#fff", "margin-top:6px;line-height:1.4;white-space:normal;text-wrap:balance"))
    return x


def dots(rows, note):
    x, w, top = "", 920 / len(rows), max(int(r[1]) for r in rows)
    gap, now = min(58, 490 / top, w * .9), next((r[0] for r in rows if "현재" in "".join(r[2:])), None)
    small = min(36, round((w - 10) / (.7 * max(len(r[0]) for r in rows))))
    for i, (name, n, *mark) in enumerate(rows):
        cx, n = w * (i + .5), int(n)
        x += "".join(f'<circle cx="{cx:.0f}" cy="{582 - gap * (k + .38):.1f}" r="{gap * .38:.1f}" fill="{GRAY if name == now else GOLD}"/>' for k in range(n))
        x += (f'<text x="{cx:.0f}" y="{582 - n * gap - 8:.0f}" text-anchor="middle" font-size="{min(small, 32)}" font-weight="600" fill="#fff">{n}개</text>'
              f'<text x="{cx:.0f}" y="652" text-anchor="middle" font-size="{small}" font-weight="600" fill="#fff">{esc(name)}</text>')
        x += f'<text x="{cx:.0f}" y="696" text-anchor="middle" font-size="29">{esc(mark[0])}</text>' if mark else ""
    return (box(80, 490, 920, 720, svg(920, 720, x + f'<line x2="920" y1="600" y2="600" stroke="{DIM}" stroke-width="2"/>'))
            + (box(80, 1236, 920, 40, p(minus(note), 29, 500, DIM, "text-align:center")) if note else ""))


bars_height = lambda s, rows=True: sum(108 + 54 * (len(r) - 1) for r in s["막대"]) + 144 * len(s.get("표", [])) * rows


def bars(s, note):
    y = 548 if note else 500
    room = min(1.7, (1290 - y - 144 * len(s.get("표", []))) / bars_height(s, False))
    x = box(80, 476, 920, 40, p(minus(note), 29, 500, DIM)) if note else ""
    for name, *cells in s["막대"]:
        found = [re.fullmatch(BAR, a) for a in cells]
        values, left = [num(m[2]) for m in found], max(80, 26 + 29 * max(len(m[1]) for m in found))
        low, high = min(0, *values), max(0, *values)
        room_left = max([0] + [36 + 19 * len(m[2] + m[3]) for m, v in zip(found, values) if v < 0])
        unit = (920 - left - 210 - room_left) / (high - low or 1)
        zero = left + room_left - low * unit
        x += box(80, y, 920, 44, p(minus(name), 34, 600))
        for k, (m, v) in enumerate(zip(found, values)):
            top, h = y + 62 * room + k * 54 * room, 36 * room
            text = f"left:{zero + v * unit + 18:.0f}px" if v >= 0 else f"right:{920 - zero - v * unit + 18:.0f}px"
            col = GOLD if k == len(values) - 1 else GRAY
            x += box(80, top, 920, h, f'<span style="font-size:29px;font-weight:500;color:{DIM}">{esc(m[1])}</span>'
                     f'<i style="position:absolute;left:{zero + min(v, 0) * unit:.0f}px;width:{max(abs(v) * unit, 3):.0f}px;height:{h:.0f}px;background:{col}"></i>'
                     f'<span style="position:absolute;{text};font-size:33px;font-weight:600">{minus(m[2] + m[3])}</span>', "display:flex;align-items:center")
        y += (108 + 54 * len(values)) * room
    return x + (table(s["표"], y + 4, 144) if "표" in s else "")


def table(rows, y=476, h=None, left=190):
    """(이름, 내용, 설명) 또는 (자산, 영향, 근거, 방향)"""
    x, h = "", h or min(230, 800 // len(rows) - 10)
    for i, (name, what, why, *tag) in enumerate(rows):
        x += rule(y + i * h, i == 0) + box(80, y + i * h, 920, h, f'<b style="width:{left}px;font-size:33px;color:{GOLD}">{esc(name)}</b><div>'
             + p(minus(what), 36, 600) + p(minus(why), 29, 500, DIM, "margin-top:6px") + "</div>"
             + (f'<b style="margin-left:auto;font-size:32px;color:{TONE[tag[0]]}">{tag[0]}</b>' if tag else ""), "display:flex;align-items:center")
    return x + rule(y + h * len(rows))


def price(name, code, b):
    won = (lambda v: f"{v:,.0f}원") if code[0].isdigit() else (lambda v: f"${v:,.2f}")
    pct = f"{(b[-1][4] / b[-2][4] - 1) * 100:+.2f}%"
    x = (box(80, 466, 920, 40, p(f"{esc(name)} 일봉, 최근 3개월", 30, 500, "#D5DCE8")) + box(80, 520, 920, 540, c.candles(b))
         + c.three([(f"{b[-2][0].day}일 종가", won(b[-2][4]), "#ffffff"), (f"{b[-1][0].day}일 종가", won(b[-1][4]), "#ffffff"),
                    ("하루 등락", pct, c.color(pct))], 1116).replace("font-size:44px", "font-size:36px"))
    return x if code[0].isdigit() else us(x)


def draw_one(s, day, stocks):
    note = s.get("설명", [[""]])[0][0]
    if "문구" in s:
        return words(s["문구"])
    if "점" in s:
        return dots(s["점"], note)
    if "막대" in s:
        return bars(s, note)
    if "그래프" in s:
        return graph(*s["그래프"][0], s["값"], day) + (table(s["표"], 1110, 150) if "표" in s else "")
    if "주가" in s:
        return price(*s["주가"][0], stocks[s["주가"][0][1]])
    return table(s["영향"], left=170) if "영향" in s else table(s["표"])


def build(body, card_text, day):
    card = read_card_text(card_text)
    check(card, card_text, body)
    stocks = {code: stock(name, code, day) for s in card["장"] for name, code in s.get("주가", [])}
    cover, name = card["표지"], re.sub(r"\s*\([^()]*\)\s*$", "", body.strip().splitlines()[0])
    out = [c.cover("event_alert", day, cover["제목"], name)]
    if "그래프" in cover or "수치" in cover:
        out.append(
            base(day, cover["사진"], cover["이름"], cover["제목"], 1000 if "그래프" in cover else 1350, True)
            + (graph(*cover["그래프"][0], cover["값"], day) if "그래프" in cover else "") + (numbers(cover["수치"]) if "수치" in cover else ""))
    out += [base(day, s["사진"], s["이름"], s["제목"]) + draw_one(s, day, stocks) for s in card["장"]]
    return [*out, c.closing(day, "주요 일정", card["일정"], card["관전 포인트"])]


if __name__ == "__main__":
    body, text, day, folder = sys.argv[1:5]
    try:
        for f in c.draw(build(Path(body).read_text(encoding="utf-8"), Path(text).read_text(encoding="utf-8"),
                              datetime.strptime(day, "%Y-%m-%d").date()), folder):
            print(f)
    except Stop as e:
        sys.exit(str(e))
