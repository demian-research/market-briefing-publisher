"""노션의 카드 문구(card_bullets)로 인스타 카드를 그려 두고, 그림 주소를 card_images 에 적는다. 인스타 게시는 안 한다.

  check   그릴 행을 찾는다 (노션 읽기)
  build   글·시세를 확인해 카드 내용을 만든다 (비밀값 안 씀)
  draw    그림으로 그린다 (비밀값 안 씀)
  report  card_images 에 주소나 실패 이유를, card_status 에 review·failed 를 적는다

문구나 본문이 바뀌면 다시 그려 review 로 되돌린다. 텔레그램 게시(post.py)와 status 칸은 건드리지 않는다.
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import card
import card_event
import card_us
import card_weekly
import post

KINDS = {"kr_close": card, "us_close": card_us, "weekly": card_weekly, "event_alert": card_event}  # 카드를 그리는 글 종류
WORK, RESULT, OUT = Path("card_work.json"), Path("card_result.json"), Path("card_out")
DAYS = timedelta(days=3)      # 이보다 오래된 글은 안 그린다
RETRY = timedelta(hours=2)    # 시세가 늦게 뜰 수 있어 이동안은 다시 해 본다
COLUMNS = ("title", "type", "status", "published_at", "card_bullets", "card_images", "card_status")


def needs_drawing(key, images, state, age):
    if state == "posted":
        return False
    if key not in images:
        return True
    return bool(re.match(rf"실패 {key} \[(시세|숫자 확인|그리기)\]", images)) and age < RETRY


def check(now):
    query = "&".join(f"filter_properties={c}" for c in COLUMNS)
    rows = post.notion_list("POST", f"/data_sources/{post.cfg['NOTION_DATA_SOURCE_ID']}/query?{query}", {
        "filter": {"and": [{"or": [{"property": "type", "select": {"equals": k}} for k in KINDS]},
                           {"property": "status", "select": {"does_not_equal": "draft"}},
                           {"property": "card_bullets", "rich_text": {"is_not_empty": True}},
                           {"property": "published_at", "date": {"on_or_after": (now - DAYS).isoformat()}}]},
        "sorts": [{"property": "published_at", "direction": "descending"}]})
    for row in rows:
        try:
            when = post.published(row)
            body = "\n".join(map(post.seen, post.read_body(row["id"])))
        except post.Stop as e:
            print(f"{row['id'][-6:]} 건너뜀: {e}")
            continue
        if post.value(row, "type") == "event_alert":
            body = f"{post.value(row, 'title')}\n{body}"  # 표지에 쓸 이벤트 이름
        text = post.value(row, "card_bullets")
        key = hashlib.sha256(f"{when.date()}\n{body}\n{text}".encode()).hexdigest()[:10]
        images = post.value(row, "card_images")
        if needs_drawing(key, images, post.value(row, "card_status"), now - when):
            return {"id": row["id"], "type": post.value(row, "type"), "key": key, "day": f"{when:%Y-%m-%d}", "body": body, "text": text, "images": images}
    return None


def attempt(work, job):
    """job 을 해 보고, 안 되면 이유를 남긴다."""
    try:
        return {"ok": True, **job()}
    except card.Stop as e:
        why = str(e)
    except Exception as e:
        why = f"[그리기] {type(e).__name__}"
    print(why)
    return {"ok": False, "why": why}


def report(work, result, base):
    if result["ok"]:
        text = "\n".join(f"{base}/{work['day'].replace('-', '')}-{work['key']}/{name}" for name in result["files"])
    else:
        text = f"실패 {work['key']} {result['why']}"[:1900]
    if text == work["images"]:
        return
    post.notion("PATCH", f"/pages/{work['id']}", {"properties": {
        "card_images": {"rich_text": [{"text": {"content": text}}]},
        "card_status": {"select": {"name": "review" if result["ok"] else "failed"}}}})


def tell(name, on):
    print(f"{name}={int(on)}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"{name}={int(on)}\n")


def main(step):
    sys.stdout.reconfigure(encoding="utf-8")
    load = lambda p: json.loads(p.read_text(encoding="utf-8"))
    save = lambda p, v: p.write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
    if step in ("check", "report"):
        post.cfg.update({k: os.environ[k] for k in post.KEYS[:2]})
    if step == "check":
        work = check(datetime.now(post.KST))
        if work:
            save(WORK, work)
        tell("work", bool(work))
    elif step == "build":
        work = load(WORK)
        result = attempt(work, lambda: {"html": KINDS[work["type"]].build(work["body"], work["text"], datetime.strptime(work["day"], "%Y-%m-%d").date())})
        save(RESULT, result)
        tell("built", result["ok"])
    elif step == "draw":
        work, html = load(WORK), load(RESULT)["html"]
        folder = OUT / f"{work['day'].replace('-', '')}-{work['key']}"
        result = attempt(work, lambda: {"files": [f.name for f in card.draw(html, folder)]})
        save(RESULT, result)
        tell("drawn", result["ok"])
    elif step == "report":
        report(load(WORK), load(RESULT), os.environ["CARD_BASE"])


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (post.ApiError, post.NoAnswer) as e:
        sys.exit(f"노션 연결 실패: {e}")
