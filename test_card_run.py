"""가짜 노션으로 돌리는 시험 (인터넷 안 씀). 실행: python -m unittest test_card_run"""
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

import card
import card_event
import card_run
import card_weekly
import post

NOW = datetime(2026, 12, 28, 15, 50, tzinfo=post.KST)


def row(**v):
    v = {"published_at": "2026-12-28T15:40:00+09:00", "card_bullets": "표지 | 가 | 나", "card_images": "", "card_status": "", "type": "kr_close", **v}
    text = lambda s: {"type": "rich_text", "rich_text": [{"plain_text": s}] if s else []}
    return {"id": "row-000001", "properties": {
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

    def test_event_numbers_must_be_in_the_body(self):
        text = ("표지 | 가 | 나\n장 | 전망 | 중앙값 3.50% | 나\n점 | 3.25% | 6 | 현재\n점 | 3.50% | 8\n일정 | 31일 (목) | 08:00 물가\n관전 포인트 | 다")
        day = date(2026, 12, 27)
        self.assertEqual(len(card_event.build("3.25% 6개·3.50% 8개", text, day)), 3)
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
