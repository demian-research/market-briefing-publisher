"""가짜 노션·텔레그램으로 돌리는 시험 (인터넷 안 씀). 실행: python -m unittest test_post"""
import contextlib
import io
import re
import unittest
import urllib.error
from datetime import datetime, timedelta
from unittest import mock

import post

NOW = datetime(2026, 12, 23, 16, 0, tzinfo=post.KST)
GOOD = dict(
    title="12월 23일 국장 마감", type="kr_close", market="KR", published_at="2026-12-23T15:40:00.000+09:00",
    card_headline="", card_bullets="", source_links="https://www.example.com/1?a=1&b=2\nhttps://news.kr/2", status="approved", telegram_message_id="",
    content_hash="", error_log="")


def block(kind, text, children=None):
    """text 의 **글** 은 노션의 굵은 글씨로 바꾼다."""
    parts = [{"plain_text": p, "annotations": {"bold": i % 2 == 1}} for i, p in enumerate(text.split("**")) if p]
    return {"id": f"b{id(text)}", "type": kind, kind: {"rich_text": parts},
            "has_children": bool(children), "kids": children or []}


class Fake:
    """call() 자리에 끼우는 가짜 서버. breaks = {몇 번째 전송: 낼 오류}, no_save = 번호 저장 실패."""

    def __init__(self, *rows, body=None):
        self.rows = {f"row{i}": {**GOOD, **r} for i, r in enumerate(rows)}
        self.body = body or [block("heading_2", "요약"), block("bulleted_list_item", "하나"), block("bulleted_list_item", "둘")]
        self.sent, self.tries, self.breaks, self.no_save = [], 0, {}, False
        self.edited = NOW

    def page(self, rid):
        def wrap(k, v):
            if k == "title":
                return {"type": "title", "title": [{"plain_text": v}]}
            if k in ("type", "market", "status"):
                return {"type": "select", "select": {"name": v} if v else None}
            if k == "published_at":
                return {"type": "date", "date": {"start": v} if v else None}
            return {"type": "rich_text", "rich_text": [{"plain_text": v}] if v else []}
        return {"id": rid, "last_edited_time": self.edited.isoformat(),
                "properties": {k: wrap(k, v) for k, v in self.rows[rid].items()}}

    def __call__(self, method, url, body=None, headers=None, repeatable=True):
        if "api.telegram.org" in url:
            assert not repeatable
            self.tries += 1
            if self.tries in self.breaks:
                raise self.breaks[self.tries]
            self.sent.append(body["text"])
            return {"result": {"message_id": 100 + len(self.sent)}}
        if method == "PATCH":
            row = self.rows[url.rsplit("/", 1)[1]]
            for k, v in body["properties"].items():
                if self.no_save and k == "telegram_message_id":
                    raise post.NoAnswer("timeout")
                row[k] = v["select"]["name"] if "select" in v else v["rich_text"][0]["text"]["content"]
            return {}
        if "/children" in url:
            bid = re.search(r"/blocks/(.+)/children", url)[1]
            kids = self.body if bid.startswith("row") else next(b["kids"] for b in self.body if b["id"] == bid)
            return {"results": kids, "has_more": False}
        f = body["filter"]
        if f["property"] == "status":
            hit = [r for r, v in self.rows.items() if v["status"] in f["select"]["equals"]]
        else:
            hit = [r for r, v in self.rows.items() if v["content_hash"] == f["rich_text"]["equals"]]
        return {"results": [self.page(r) for r in hit], "has_more": False}


REAL_CALL = post.call


class PostTest(unittest.TestCase):
    def setUp(self):
        post.cfg.update(dict.fromkeys(post.KEYS, "FAKE"))

    def go(self, fake, now=NOW):
        post.call = fake
        with contextlib.redirect_stdout(io.StringIO()):
            return post.run(now)

    def test_게시하고_다시_돌려도_한_번만(self):
        f = Fake({})
        self.go(f), self.go(f)
        self.assertEqual(len(f.sent), 1)
        self.assertEqual((f.rows["row0"]["status"], f.rows["row0"]["telegram_message_id"]), ("done", "101/1"))
        self.assertEqual(f.sent[0], "<b>12월 23일 국장 마감</b>\n\n<b>요약</b>\n· 하나\n· 둘")

    def test_draft_는_안_나감(self):
        f = Fake({"status": "draft"}, {"status": "failed"})
        self.go(f)
        self.assertEqual(f.sent, [])

    def test_검증_실패는_그_행만_멈춤(self):
        bad = [{"type": "lecture_note"}, {"source_links": ""}, {"source_links": '["https://a.com"]'},
               {"published_at": ""}, {"published_at": "2026-12-23"}, {"published_at": "2026-12-23T15:40:00.000Z"},
               {"published_at": "2026-12-23T03:00:00.000+09:00"},
               {"card_headline": "가" * 21}, {"type": "event_alert"}, {"market": ""}]
        f = Fake(*bad, {})
        self.assertEqual(self.go(f), len(bad))
        self.assertEqual(len(f.sent), 1)
        for i, b in enumerate(bad):
            row = f.rows[f"row{i}"]
            self.assertEqual(row["status"], "failed", b)
            self.assertIn("[validate]", row["error_log"], b)

    def test_지금_노션_샘플처럼_깨진_본문은_막음(self):
        f = Fake({}, body=[block("paragraph", "$## 핵심 요약\\n본문\\n")])
        self.go(f)
        self.assertEqual((f.sent, f.rows["row0"]["status"]), ([], "failed"))

    def test_별표가_글자로_남은_본문은_막음(self):
        raw = block("paragraph", "x")
        raw["paragraph"]["rich_text"] = [{"plain_text": "**지수**"}]
        f = Fake({}, body=[raw])
        self.go(f)
        self.assertEqual((f.sent, f.rows["row0"]["status"]), ([], "failed"))

    def test_양식대로_줄은_붙고_소제목_앞만_띄움(self):
        want = ("<b>주도 섹터</b>\n<b>자동차·로봇</b>\n현대차 +5.06% &lt;S&amp;P&gt;\n<b>반도체</b>\n삼성전자 +1.60%\n\n"
                "<b>환율</b>\n원·달러　1,335.4원　🔵 -3.5원")
        one_by_one = [block("heading_2", "주도 섹터"), block("paragraph", "**자동차·로봇**"), block("paragraph", "현대차 +5.06% <S&P>"),
                      block("paragraph", "**반도체**"), block("paragraph", "삼성전자 +1.60%"), block("paragraph", ""),
                      block("heading_2", "환율"), block("paragraph", "원·달러　1,335.4원　🔵 -3.5원")]
        in_one = [block("heading_2", "주도 섹터"),
                  block("paragraph", "**자동차·로봇**\n현대차 +5.06% <S&P>\n**반도체**\n삼성전자 +1.60%"),
                  block("heading_2", "환율"), block("paragraph", "원·달러　1,335.4원　🔵 -3.5원")]
        for body in (one_by_one, in_one):
            f = Fake({}, body=body)
            self.go(f)
            self.assertTrue(f.sent[0].endswith("\n\n" + want))

    def test_인용은_상자_하나로(self):
        f = Fake({}, body=[block("heading_2", "지수"), block("paragraph", "코스피 | 1"), block("quote", "시가 <1>\n고점"),
                           block("quote", "상승 2개"), block("heading_2", "환율"), block("paragraph", "원·달러")])
        self.go(f)
        self.assertIn("<b>지수</b>\n코스피 | 1\n<blockquote>시가 &lt;1&gt;\n고점\n상승 2개</blockquote>\n\n<b>환율</b>\n원·달러", f.sent[0])

    def test_코드_블록은_고정폭_상자_하나로(self):
        f = Fake({}, body=[block("heading_2", "종목"), block("code", "+2.34%  애플\n-6.19%  **A<D**"), block("paragraph", "설명")])
        self.go(f)
        self.assertTrue(f.sent[0].endswith("<b>종목</b>\n<pre>+2.34%  애플\n-6.19%  A&lt;D</pre>\n설명"), f.sent[0])

    def test_주간은_3일까지(self):
        f = Fake({"type": "weekly", "published_at": "2026-12-21T09:00:00+09:00"})
        self.go(f)
        self.assertEqual(len(f.sent), 1)

    def test_중복_해시(self):
        f = Fake({}, {})
        self.go(f)
        self.assertEqual(len(f.sent), 1)
        self.assertIn("중복", f.rows["row1"]["error_log"])

    def test_답을_못_받으면_다시_안_보냄(self):
        f = Fake({})
        f.breaks = {1: post.NoAnswer("timeout")}
        self.go(f), self.go(f)
        self.assertEqual((f.tries, f.rows["row0"]["status"]), (1, "failed"))
        self.assertIn("채널부터 확인", f.rows["row0"]["error_log"])

    def test_번호_저장_실패면_다시_안_보냄(self):
        f = Fake({})
        f.no_save = True
        self.go(f), self.go(f)
        self.assertEqual((len(f.sent), f.rows["row0"]["status"]), (1, "failed"))
        self.assertIn("101", f.rows["row0"]["error_log"])

    def test_나눠_보내다_끊기면_이어서(self):
        f = Fake({}, body=[block("paragraph", f"{i}" + "가" * 3000) for i in range(3)])
        f.breaks = {2: post.ApiError("400")}
        self.go(f)
        self.assertEqual((f.rows["row0"]["status"], f.rows["row0"]["telegram_message_id"]), ("failed", "101/3"))
        f.rows["row0"]["status"] = "approved"
        self.go(f)
        self.assertEqual((f.rows["row0"]["status"], f.rows["row0"]["telegram_message_id"]), ("done", "101,102,103/3"))
        self.assertEqual([s[-5:] for s in f.sent], ["(1/3)", "(2/3)", "(3/3)"])

    def test_이미_올라간_행을_다시_승인하면_안_보냄(self):
        f = Fake({"telegram_message_id": "55/1"})
        self.go(f)
        self.assertEqual((f.sent, f.rows["row0"]["status"]), ([], "done"))

    def test_posting_에_멈춘_행(self):
        f = Fake({"status": "posting"})
        self.go(f, NOW + timedelta(minutes=10))
        self.assertEqual(f.rows["row0"]["status"], "posting")
        self.go(f, NOW + timedelta(minutes=31))
        self.assertEqual((f.sent, f.rows["row0"]["status"]), ([], "failed"))

    def test_posted_telegram_에_멈춘_행(self):
        f = Fake({"status": "posted_telegram"}, {"status": "posted_telegram", "type": "event_alert"})
        self.go(f)
        self.assertEqual([r["status"] for r in f.rows.values()], ["done", "posted_telegram"])
        self.assertEqual(f.sent, [])

    def test_긴_글은_한도_안에서_글자_안_잃음(self):
        text = "".join(chr(0xAC00 + i % 5000) for i in range(9000)) + "😀" * 3000
        parts = post.split("<b>제목</b>\n\n" + text)
        self.assertTrue(all(post.size(p) <= 4096 for p in parts))
        joined = "".join(re.sub(r"\n\(\d/\d\)$", "", p) for p in parts)
        self.assertEqual(joined.replace("<b>제목</b>", "").replace("\n", ""), text)

    def test_통신_재시도_규칙(self):
        def http(code):
            return urllib.error.HTTPError("u", code, "m", {"Retry-After": "1"}, io.BytesIO(b"{}"))
        cases = [  # (오류, 반복해도 되나, 최종 오류, 시도 횟수)
            (http(400), True, post.ApiError, 1), (http(429), False, post.ApiError, 4),
            (http(502), False, post.NoAnswer, 1), (http(502), True, post.NoAnswer, 4),
            (TimeoutError(), False, post.NoAnswer, 1), (urllib.error.URLError("x"), True, post.NoAnswer, 4)]
        for error, repeatable, expected, tries in cases:
            with mock.patch("urllib.request.urlopen", side_effect=error) as opened, mock.patch("time.sleep"):
                with self.assertRaises(expected):
                    REAL_CALL("POST", "https://x.test/", {}, repeatable=repeatable)
                self.assertEqual(opened.call_count, tries, (error, repeatable))


if __name__ == "__main__":
    unittest.main()
