"""노션 연결 확인 (읽기만). market_briefings 를 1번 조회해 상태 코드와 행 수만 출력한다.

토큰 값은 어떤 경우에도 출력하지 않는다.
주소·버전: https://developers.notion.com/reference/query-a-data-source (2026-12-24 확인)
"""
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ENV = Path(__file__).with_name(".env")
VERSION = "2026-12-01"
MEANING = {
    400: "요청 형식이 틀림 — NOTION_DATA_SOURCE_ID 를 다시 확인해.",
    401: "토큰이 틀림 — 통합 화면에서 다시 복사해 .env 에 넣어.",
    403: "통합에 읽기 권한이 없음 — 통합 설정에서 Read content 를 켜.",
    404: "DB가 이 통합에 공유 안 됨(또는 ID가 틀림) — 노션 DB 화면에서 통합을 연결해.",
    429: "요청이 너무 많음 — 잠시 뒤 다시 돌려.",
}


def read_env(path):
    env = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip("\"'")
    return env


def main():
    if not ENV.exists():
        print("시황게시 폴더에 .env 가 없어. .env.example 을 복사해 이름을 .env 로 바꾸고 토큰을 넣어.")
        if ENV.with_name(".env.txt").exists():
            print("(.env.txt 가 있어 — 메모장이 .txt 를 붙인 거야. 이름을 .env 로 바꿔.)")
        return 1
    env = read_env(ENV)
    token, source = env.get("NOTION_TOKEN", ""), env.get("NOTION_DATA_SOURCE_ID", "")
    if not token or not source:
        print(f".env 에 {'NOTION_DATA_SOURCE_ID' if token else 'NOTION_TOKEN'} 값이 비어 있어.")
        return 1
    # 한글·공백이 섞인 토큰을 그대로 보내면 파이썬 오류문에 토큰이 찍히므로 먼저 막는다
    if not token.isascii() or not token.isprintable() or " " in token:
        print("NOTION_TOKEN 에 한글이나 공백이 섞여 있어. 토큰만 다시 붙여넣어.")
        return 1

    request = urllib.request.Request(
        f"https://api.notion.com/v1/data_sources/{source}/query",
        data=json.dumps({"page_size": 100}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": VERSION,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            status, body = response.status, json.load(response)
    except urllib.error.HTTPError as e:
        print(f"상태 코드 {e.code} — {MEANING.get(e.code, '노션 쪽 오류일 수 있음. 잠시 뒤 다시 돌려.')}")
        return 1
    except urllib.error.URLError:
        print("노션에 연결 못 함 — 인터넷 연결을 확인해.")
        return 1
    more = " 이상" if body.get("has_more") else ""
    print(f"상태 코드 {status} · 행 {len(body['results'])}개{more}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
