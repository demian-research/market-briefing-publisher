"""노션 market_briefings 에서 승인(approved)된 글을 텔레그램 채널에 올린다. 한 번 돌고 끝난다.

  python post.py            승인된 행 게시
  python post.py --preview  draft·approved 행이 어떻게 나갈지 보기만 (노션·텔레그램에 아무것도 안 씀)

LLM 호출 없음. 두 번 올리는 것보다 안 올리고 멈추는 쪽을 고른다.
"""
import hashlib
import html
import http.client
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from check_notion import ENV, VERSION, read_env

KST = timezone(timedelta(hours=9))
KEYS = ("NOTION_TOKEN", "NOTION_DATA_SOURCE_ID", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHANNEL_ID")
TYPES = {"kr_close", "us_close", "weekly", "event_alert"}  # lecture_note 는 게시 안 함
MARKETS = {"KR", "US", "GLOBAL"}
COLUMNS = ("title", "type", "market", "published_at", "card_headline", "card_bullets", "source_links", "status",
           "telegram_message_id")
MAX_AGE = timedelta(hours=12)
MAX_AGE_WEEKLY = timedelta(days=3)
STUCK = timedelta(minutes=30)
LIMIT = 4096 - 10  # 텔레그램 한도에서 "(1/3)" 자리를 뺀 것
CHECK_CHANNEL = "채널부터 확인: 이미 올라갔으면 status 를 done, 안 올라갔으면 approved 로 바꿔"
cfg = {}


class Stop(Exception):
    """이 행만 failed 로 멈춘다."""


class ApiError(Exception):
    """서버가 거절함 — 요청이 처리되지 않은 게 확실하다."""


class NoAnswer(Exception):
    """답을 못 받음 — 처리됐는지 알 수 없다."""


# ── 통신 ──────────────────────────────────────────────

def call(method, url, body=None, headers=None, repeatable=True):
    """JSON 요청. 429·529 는 기다렸다 최대 3번 다시. 5xx·끊김은 반복해도 되는 요청만 다시."""
    for attempt in range(4):
        request = urllib.request.Request(
            url, method=method, data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **(headers or {})})
        wait = 2 ** attempt
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            try:
                info = json.load(e)
            except ValueError:
                info = {}
            reason = f"{e.code} {info.get('message') or info.get('description') or ''}".strip()
            busy = e.code in (429, 529)
            error = ApiError(reason) if busy or e.code < 500 else NoAnswer(reason)
            if busy:
                wait = int(e.headers.get("Retry-After") or info.get("parameters", {}).get("retry_after") or wait)
            if not busy and (e.code < 500 or not repeatable):
                raise error from None
        except (OSError, ValueError, http.client.HTTPException) as e:  # 끊김·시간 초과·깨진 응답
            error = NoAnswer(type(e).__name__)
            if not repeatable:
                raise error from None
        if attempt == 3 or wait > 120:
            raise error
        time.sleep(wait)


def notion(method, path, body=None):
    return call(method, "https://api.notion.com/v1" + path, body,
                {"Authorization": f"Bearer {cfg['NOTION_TOKEN']}", "Notion-Version": VERSION})


def notion_list(method, path, body=None):
    """여러 쪽으로 나뉜 목록을 끝까지 읽는다."""
    cursor = None
    while True:
        extra = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
        if method == "GET":
            page = notion("GET", f"{path}?{urllib.parse.urlencode(extra)}")
        else:
            page = notion(method, path, {**body, **extra})
        yield from page["results"]
        cursor = page.get("next_cursor")
        if not page.get("has_more"):
            return


def find_rows(statuses):
    query = urllib.parse.urlencode([("filter_properties", c) for c in COLUMNS])
    return list(notion_list("POST", f"/data_sources/{cfg['NOTION_DATA_SOURCE_ID']}/query?{query}", {
        "filter": {"property": "status", "select": {"equals": list(statuses)}},
        "sorts": [{"property": "published_at", "direction": "ascending"}]}))


def update(row_id, status=None, **texts):
    properties = {k: {"rich_text": [{"text": {"content": v[:2000]}}]} for k, v in texts.items()}
    if status:
        properties["status"] = {"select": {"name": status}}
    notion("PATCH", f"/pages/{row_id}", {"properties": properties})


def send(text):
    result = call("POST", f"https://api.telegram.org/bot{cfg['TELEGRAM_BOT_TOKEN']}/sendMessage", {
        "chat_id": cfg["TELEGRAM_CHANNEL_ID"], "text": text, "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True}}, repeatable=False)
    return result["result"]["message_id"]


# ── 노션 행 읽기 ──────────────────────────────────────

def plain(parts):
    return "".join(p["plain_text"] for p in parts)


def value(row, name):
    prop = row["properties"][name]
    kind = prop["type"]
    if kind in ("title", "rich_text"):
        return plain(prop[kind]).strip()
    if kind == "select":
        return (prop["select"] or {}).get("name", "")
    return prop[kind]


def lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


def bold(text):
    return f"<b>{html.escape(text, quote=False)}</b>"


def seen(line):
    """HTML 한 줄 → 눈에 보이는 글자."""
    return html.unescape(re.sub(r"<[^>]+>", "", line))


def html_lines(parts, heading):
    """노션 글 조각 → HTML 줄 목록. 줄 안의 굵은 글씨를 살린다."""
    out = [""]
    for p in parts:
        strong = heading or p.get("annotations", {}).get("bold")
        for i, text in enumerate(p["plain_text"].split("\n")):
            if i:
                out.append("")
            if text:
                out[-1] += bold(text) if strong else html.escape(text, quote=False)
    return [line if seen(line).strip() else "" for line in out]


def read_body(block_id, depth=0):
    """페이지 블록 → HTML 줄 목록. 줄은 붙이고, 제목 블록·빈 문단·구분선 앞에서만 한 줄 띄운다."""
    out, number = [], 0
    for block in notion_list("GET", f"/blocks/{block_id}/children"):
        kind = block["type"]
        if kind == "divider":
            out.append("")
            continue
        if "rich_text" not in block.get(kind, {}):
            raise Stop(f"[validate] 본문: 지원 안 하는 블록({kind})")
        heading = kind.startswith("heading")
        found = html_lines(block[kind]["rich_text"], heading)
        if kind == "quote":
            found = [f"<blockquote>{line}</blockquote>" if line else "" for line in found]
        if kind == "code":  # 고정폭. 안에는 굵은 글씨를 못 넣는다
            found = [f"<pre>{html.escape(seen(line), quote=False)}</pre>" if line else "" for line in found]
        number = number + 1 if kind == "numbered_list_item" else 0
        if kind in ("bulleted_list_item", "numbered_list_item", "to_do"):
            found[0] = "  " * depth + (f"{number}. " if number else "· ") + found[0]
        out += [""] * heading + found
        if block.get("has_children"):
            out += read_body(block["id"], depth + 1)
    return out


def published(row):
    date = value(row, "published_at")
    if not date or "T" not in date["start"]:
        raise Stop("[validate] published_at: 날짜와 시각이 둘 다 있어야 함")
    when = datetime.fromisoformat(date["start"])
    if when.tzinfo is None:
        if date.get("time_zone") not in (None, "Asia/Seoul"):
            raise Stop("[validate] published_at: 한국 시각으로 적어야 함")
        when = when.replace(tzinfo=KST)
    return when.astimezone(KST)


def read_row(row, now):
    """행을 읽고 검증한다. 하나라도 틀리면 Stop."""
    def bad(field, why):
        raise Stop(f"[validate] {field}: {why}")

    kind, market = value(row, "type"), value(row, "market")
    if kind not in TYPES:
        bad("type", f"게시 대상이 아님({kind or '빈칸'})")
    if market not in MARKETS:
        bad("market", "KR·US·GLOBAL 중 하나여야 함")
    title = value(row, "title")
    if not title:
        bad("title", "빈칸")

    when = published(row)
    if when > now + timedelta(minutes=10):
        bad("published_at", "아직 오지 않은 시각")
    if now - when > (MAX_AGE_WEEKLY if kind == "weekly" else MAX_AGE):
        bad("published_at", "너무 오래된 글(12시간, weekly 는 3일)")

    sources = lines(value(row, "source_links"))
    if not sources or not all(re.fullmatch(r"https?://\S+", s) for s in sources):
        bad("source_links", "한 줄에 출처 주소(http…) 하나씩, 1개 이상")

    headline, bullets = value(row, "card_headline"), lines(value(row, "card_bullets"))
    if len(headline) > 20:
        bad("card_headline", "20자 넘음")
    if kind == "event_alert" and not (headline and 1 <= len(bullets) <= 5 and bullets[0][0] not in "[{"):
        bad("card_headline·card_bullets", "카드 제목과, 한 줄에 하나씩 항목 1~5개가 있어야 함")

    body = read_body(row["id"])
    text = "\n".join(map(seen, body))
    if not text.strip():
        bad("본문", "빈칸")
    if "\\n" in text or "**" in text or re.search(r"^\$?#{1,4} ", text, re.M):
        bad("본문", "\\n · ## · ** 이 글자 그대로 들어 있음(노션 블록·굵게로 다시 넣어야 함)")

    digest = hashlib.sha256("\n".join([kind, when.isoformat(), title, " ".join(text.split())]).encode()).hexdigest()
    message = "\n".join([bold(title), "", *body]).rstrip()
    return kind, digest, split(re.sub(r"\n{3,}", "\n\n", message))


def size(line):
    return len(seen(line).encode("utf-16-le")) // 2  # 텔레그램이 세는 방식


def split(message):
    """빈 줄에서 나눈다. 한 덩어리가 한도를 넘으면 줄, 그래도 넘으면 글자 수로 자른다."""
    pieces = []  # (앞에 붙일 구분, 글)
    for section in message.split("\n\n"):
        if size(section) <= LIMIT:
            pieces.append(("\n\n", section))
            continue
        first = "\n\n"
        for line in section.split("\n"):
            text = seen(line)
            cuts = [line] if size(line) <= LIMIT else [
                html.escape(text[i:i + LIMIT // 2], quote=False) for i in range(0, len(text), LIMIT // 2)]
            for i, piece in enumerate(cuts):
                pieces.append((first if i == 0 else "", piece))
                first = "\n"
    parts = [""]
    for gap, piece in pieces:
        if parts[-1] and size(parts[-1] + gap + piece) > LIMIT:
            parts.append("")
        parts[-1] += (gap if parts[-1] else "") + piece
    for tag in ("blockquote", "pre"):  # 이어진 인용·고정폭 줄은 상자 하나로
        parts = [p.replace(f"</{tag}>\n<{tag}>", "\n") for p in parts]
    if len(parts) > 1:
        parts = [f"{p}\n({i}/{len(parts)})" for i, p in enumerate(parts, 1)]
    return parts


# ── 게시 ──────────────────────────────────────────────

def already_posted(row_id, digest):
    same = notion_list("POST", f"/data_sources/{cfg['NOTION_DATA_SOURCE_ID']}/query?"
                       "filter_properties=status&filter_properties=telegram_message_id",
                       {"filter": {"property": "content_hash", "rich_text": {"equals": digest}}})
    return any(r["id"] != row_id and (value(r, "telegram_message_id") or value(r, "status") == "done") for r in same)


def post_row(row, now):
    """telegram_message_id 는 «번호,번호/전체 조각 수». 조각마다 바로 저장해서 이어 보낼 수 있게 한다."""
    row_id = row["id"]
    kind, digest, parts = read_row(row, now)
    if already_posted(row_id, digest):
        update(row_id, "done", error_log="중복 해시로 건너뜀", content_hash=digest)
        return "중복이라 건너뜀"

    saved = value(row, "telegram_message_id")
    ids, _, total = saved.partition("/")
    ids = [i for i in ids.split(",") if i]
    if saved and total and int(total) != len(parts) and len(ids) < int(total):
        raise Stop("[telegram] 일부만 올라간 뒤 글 길이가 바뀜: 채널에 올라간 조각을 지우고 "
                   "telegram_message_id 를 비운 다음 approved 로 바꿔")
    if saved and (not total or len(ids) >= int(total)):
        parts = []  # 이미 다 올라감
    update(row_id, content_hash=digest)

    for part in parts[len(ids):]:
        try:
            ids.append(str(send(part)))
        except ApiError as e:
            raise Stop(f"[telegram] {len(ids) + 1}번째 조각 거절됨: {e}") from None
        except NoAnswer as e:
            raise Stop(f"[telegram] {len(ids) + 1}번째 조각의 답을 못 받음({e}). {CHECK_CHANNEL}") from None
        try:
            update(row_id, telegram_message_id=f"{','.join(ids)}/{len(parts)}")
        except (ApiError, NoAnswer):
            raise Stop(f"[telegram] 채널에는 올라갔는데(번호 {ids[-1]}) 노션에 번호를 못 적음. {CHECK_CHANNEL}") from None
    update(row_id, "posted_telegram")
    if kind == "event_alert":
        return "텔레그램 게시됨(인스타는 Phase 3)"
    update(row_id, "done")
    return "텔레그램 게시됨"


def run(now):
    """실패한 행 수를 돌려준다."""
    failed = 0
    for row in find_rows(["approved", "posting", "posted_telegram"]):
        row_id, status = row["id"], value(row, "status")
        try:
            if status == "posted_telegram":
                if value(row, "type") == "event_alert":
                    continue
                update(row_id, "done")
                result = "마무리(done)"
            elif status == "posting":
                if now - datetime.fromisoformat(row["last_edited_time"]) < STUCK:
                    continue
                raise Stop(f"[posting] 게시 중에 멈춤. {CHECK_CHANNEL}")
            else:
                update(row_id, "posting")  # 이게 실패하면 아무것도 안 보낸다
                result = post_row(row, now)
        except Exception as e:  # 한 행의 실패가 다른 행을 막지 않게
            failed += 1
            result = str(e) if isinstance(e, (Stop, ApiError, NoAnswer)) else f"[프로그램 오류] {type(e).__name__}"
            if status == "approved" and not isinstance(e, Stop):
                result += f" — {CHECK_CHANNEL}"
            try:
                update(row_id, "failed", error_log=result)
            except (ApiError, NoAnswer) as e2:
                result += f" (노션에 failed 도 못 적음: {e2})"
        print(f"{row_id[-6:]} {result}")
    return failed


def preview(now):
    for row in find_rows(["draft", "approved"]):
        print(f"\n===== {value(row, 'title')} [{value(row, 'status')}]")
        try:
            print("\n----- 다음 조각 -----\n".join(read_row(row, now)[2]))
        except Stop as e:
            print(f"게시 안 됨 → {e}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    cfg.update({**(read_env(ENV) if ENV.exists() else {}), **{k: os.environ[k] for k in KEYS if os.environ.get(k)}})
    only_look = "--preview" in sys.argv
    for key in KEYS[:2] if only_look else KEYS:
        text = cfg.get(key, "")
        if not text or not re.fullmatch(r"[!-~]+", text):  # 이상한 글자가 오류문에 토큰째 찍히는 것 방지
            print(f"{key} 값이 비었거나 한글·공백이 섞여 있어. .env(GitHub 이면 Secrets)를 확인해.")
            return 1
    now = datetime.now(KST)
    try:
        if only_look:
            preview(now)
            return 0
        with socket.socket() as lock:  # 동시 실행 방지. 꺼지면 저절로 풀린다
            try:
                lock.bind(("127.0.0.1", 48733))
            except OSError:
                print("이전 실행이 아직 안 끝나서 이번엔 건너뜀")
                return 0
            failed = run(now)
    except (ApiError, NoAnswer) as e:
        print(f"노션 조회 실패: {e}")
        return 1
    print(f"{now:%Y-%m-%d %H:%M} 끝 · 실패 {failed}개")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
