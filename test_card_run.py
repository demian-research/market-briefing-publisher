"""가짜 노션으로 돌리는 시험 (인터넷 안 씀). 실행: python -m unittest test_card_run"""
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

import card
import card_event
import card_run
import card_us
import card_weekly
import post

NOW = datetime(2026, 12, 28, 15, 50, tzinfo=post.KST)


def row(**v):
    v = {"published_at": "2026-12-28T15:40:00+09:00", "card_bullets": "표지 | 가 | 나", "card_images": "", "card_status": "", "type": "kr_close", **v}
    text = lambda s: {"type": "rich_text", "rich_text": [{"plain_text": s}] if s else []}
    return {"id": "row-000001", "properties": {
        "title": {"type": "title", "title": [{"plain_text": "한은 운영방향 (12/27)"}]},
        "type": {"type": "select", "select": {"name": v["type"]}}, "published_at": {"type": "date", "date": {"start": v["published_at"]}}, "card_bullets": text(v["card_bullets"]),
        "card_images": text(v["card_images"]), "card_status": {"type": "select", "select": {"name": v["card_status"]} if v["card_status"] else None}}}


def look(now=NOW, body=("<b>지수</b>", "코스피 1"), **v):
    with mock.patch.object(post, "notion_list", return_value=[row(**v)]), mock.patch.object(post, "read_body", return_value=list(body)), \
            mock.patch.dict(post.cfg, NOTION_DATA_SOURCE_ID="x"):
        return card_run.check(now)


class Test(unittest.TestCase):
    def test_new_row_is_drawn_once(self):
        work = look()
        self.assertEqual((work["day"], work["body"]), ("2026-12-28", "지수\n코스피 1"))
        self.assertIsNone(look(card_images=f"https://x/20261228-{work['key']}/1.jpg", card_status="review"))
        self.assertIsNone(look(card_images=f"https://x/20261228-{work['key']}/1.jpg", card_status="approved"))

    def test_each_type_has_its_own_cards(self):
        self.assertEqual(look()["type"], "kr_close")
        self.assertEqual(look(type="weekly")["type"], "weekly")
        self.assertIs(card_run.KINDS["weekly"], card_weekly)
        self.assertIs(card_run.KINDS[look(type="event_alert")["type"]], card_event)
        self.assertIs(card_run.KINDS[look(type="us_close")["type"]], card_us)
        self.assertEqual(set(card.COVERS), set(card_run.KINDS))

    def test_only_event_gets_its_title_for_the_cover(self):
        self.assertEqual(look(type="event_alert")["body"].splitlines()[0], "한은 운영방향 (12/27)")
        self.assertEqual(look(type="us_close")["body"], "지수\n코스피 1")

    def test_us_text_and_numbers(self):
        text = ("표지 | 가 | 나\n업종 | 가 | 나\n지표 | 유가 2.00% 상승 | 5%대 유지\n영향 | 가 | 나\n관전 포인트 | 다\n일정 | 25일 (금) | 휴장\n"
                + "한국영향 | 반도체 | 부담 | -4.57% | 부담\n" * 3)
        body = "다우　100.00　🔴 -1.00%\nS&P 500　100.00　🔴 -1.00%\n나스닥　100.00　🔴 -1.00%\n필라델피아 반도체　100.00　🔴 -4.57%"
        numbers = card_us.read_numbers(body)
        data = {s: [100, 102] for s in (*card_us.SECTORS, *card_us.MACRO.values())} | {"^TNX": [5.0, 5.01]}
        data |= {s: [100 / (1 + float(numbers[n][1][:-1]) / 100), 100] for n, s in card_us.INDEX.items()}
        parsed = card_us.read_card_text(text)
        card_us.check(parsed, text, body, numbers, data)
        with self.assertRaisesRegex(card.Stop, "본문과 다름.*2.50%"):
            card_us.check(parsed, text.replace("2.00%", "2.50%"), body, numbers, data)
        with self.assertRaisesRegex(card.Stop, "숫자 확인.*나스닥"):
            card_us.check(parsed, text, body, numbers, data | {"^IXIC": [100, 101]})
        for old, new in (("업종 | 가 | 나\n", ""), ("표지 | 가", "표지 | " + "가" * 17), ("| 부담\n", "| 나쁨\n"), ("지표 |", "강약 | 가 | 나\n지표 |")):
            with self.assertRaisesRegex(card.Stop, "카드 문구"):
                card_us.read_card_text(text.replace(old, new))
        with self.assertRaisesRegex(card.Stop, "본문.*나스닥"):
            card_us.read_numbers(body.replace("나스닥", "나스"))

    def test_us_day_is_the_session_before_the_korean_date(self):
        days = [date(2026, 12, d) for d in (22, 23, 24)]
        fake = lambda symbol, *step: [(d, 1.0) for d in days for _ in range(40 if step else 1)]
        with mock.patch.object(card_us, "closes", fake):
            for written, day in ((date(2026, 12, 23), days[0]), (date(2026, 12, 24), days[1]), (date(2026, 12, 25), days[2]), (date(2026, 12, 27), days[2])):
                self.assertEqual(card_us.market(written, ["^GSPC", "XLK"])[0], day)
            with self.assertRaisesRegex(card.Stop, "시세"):
                card_us.market(date(2026, 12, 28), ["^GSPC", "XLK"])

    def test_event_numbers_must_be_in_the_body(self):
        text = ("표지 | 가 | 나\n장 | 전망 | 중앙값 3.50% | 나\n점 | 3.25% | 6 | 현재\n점 | 3.50% | 8\n일정 | 31일 (목) | 08:00 물가\n관전 포인트 | 다")
        day = date(2026, 12, 27)
        self.assertEqual(len(card_event.build("3.25% 6개·3.50% 8개", text, day)), 3)  # 그래프가 없으면 새 표지가 첫 장을 대신한다
        for body in ("3.25% 6개·3.50% 7개", "3.25% 6개·3.75% 8개", "3.25% 6개·13.50% 8개"):
            with self.assertRaisesRegex(card.Stop, "본문과 다름"):
                card_event.build(body, text, day)
        for old, new in (("점 | 3.25% | 6 | 현재\n", ""), ("| 8", "| 여덟"), ("표지 | 가", "표지 | " + "가" * 17), ("장 |", "모름 |")):
            with self.assertRaisesRegex(card.Stop, "카드 문구"):
                card_event.build("3.25% 6개·3.50% 8개", text.replace(old, new), day)

    def test_week_of(self):
        days = [date(2026, 12, d) for d in (17, 18, 21, 22, 23, 24)]
        for written in (date(2026, 12, 24), date(2026, 12, 26), date(2026, 12, 27), date(2026, 12, 28), date(2026, 12, 29)):
            self.assertEqual(card_weekly.week_of(written, [*days, date(2026, 12, 28)]), (days[2:], days[1]))

    def test_changed_text_or_body_is_drawn_again(self):
        old = f"https://x/20261228-{look()['key']}/1.jpg"
        self.assertTrue(look(card_images=old, card_status="approved", card_bullets="표지 | 다 | 라"))
        self.assertTrue(look(card_images=old, card_status="review", body=["코스피 2"]))
        self.assertIsNone(look(card_images=old, card_status="posted", card_bullets="표지 | 다 | 라"))

    def test_retry_only_when_waiting_can_help(self):
        key = look()["key"]
        self.assertTrue(look(card_images=f"실패 {key} [시세] 늦음", card_status="failed"))
        self.assertTrue(look(card_images=f"실패 {key} [숫자 확인] 다름", card_status="failed"))
        self.assertIsNone(look(card_images=f"실패 {key} [카드 문구] 틀림", card_status="failed"))
        self.assertIsNone(look(NOW + timedelta(hours=3), card_images=f"실패 {key} [시세] 늦음", card_status="failed"))

    def test_report(self):
        work = {**look(), "images": ""}
        for result, start, state in (({"ok": True, "files": ["1.jpg", "2.jpg"]}, f"B/20261228-{work['key']}/1.jpg\nB/", "review"),
                                     (card_run.attempt(work, mock.Mock(side_effect=card.Stop("[시세] 없음"))), f"실패 {work['key']} [시세]", "failed"),
                                     (card_run.attempt(work, mock.Mock(side_effect=KeyError("비밀"))), f"실패 {work['key']} [그리기] KeyError", "failed")):
            with mock.patch.object(post, "notion") as notion:
                card_run.report(work, result, "B")
            sent = notion.call_args[0][2]["properties"]
            self.assertTrue(sent["card_images"]["rich_text"][0]["text"]["content"].startswith(start))
            self.assertEqual(sent["card_status"]["select"]["name"], state)
            self.assertEqual(set(sent), {"card_images", "card_status"})  # 텔레그램 칸은 안 건드린다

    def test_same_failure_is_not_written_twice(self):
        work = look()
        work["images"] = f"실패 {work['key']} [시세] 없음"
        with mock.patch.object(post, "notion") as notion:
            card_run.report(work, {"ok": False, "why": "[시세] 없음"}, "B")
        notion.assert_not_called()


if __name__ == "__main__":
    unittest.main()
