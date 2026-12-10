from datetime import date
import unittest

from official_turnover import TPEX_DAILY, TWSE_CALENDAR, TWSE_DAILY, TWSE_DAILY_ALT, calendar, day_rows, parse_daily

DAY = date(2026, 12, 9)

def twse(rows):
    return {"date": "20261209", "stat": "OK", "tables": [{"fields": [
        "證券代號", "成交股數", "收盤價", "成交金額"], "data": rows}]}

def tpex(rows):
    return {"date": "20261209", "stat": "ok", "tables": [{"fields": [
        "代號", "成交金額(元)", "收盤"], "data": rows}]}

class OfficialTurnoverTest(unittest.TestCase):
    def test_december_ninth_rows_match_exchange_amount_not_close_times_volume(self):
        docs = {
            TWSE_DAILY: twse([["2313", "7,833,290", "214.50", "1,699,218,193"],
                              ["2345", "9,657,024", "1660", "15,625,717,615"]]),
            TPEX_DAILY: tpex([["3491", "3,415,548,200", "--"]]),
        }
        self.assertEqual(
            {x["stock"]: x["turnover_twd"] for x in day_rows(DAY, {"2313", "2345", "3491"}, lambda url, **_: docs[url])},
            {"TSE": 0, "2313": 1699218193, "2345": 15625717615, "3491": 3415548200},
        )

    def test_verified_zero_but_not_blanks(self):
        self.assertEqual(parse_daily(tpex([["3491", "0", "--"]]), DAY, "TPEx", {"3491"}), {"3491": 0})
        with self.assertRaisesRegex(ValueError, "缺漏"):
            parse_daily(tpex([["3491", "--", "--"]]), DAY, "TPEx", {"3491"})

    def test_missing_and_cross_market_duplicates_fail(self):
        def fixture(url, **_):
            if url == TWSE_DAILY:
                return twse([["2313", "9", "10", "88"]])
            return tpex([["2313", "9", "1"]])
        with self.assertRaisesRegex(ValueError, r"3491.*2313"):
            day_rows(DAY, {"3491", "2313"}, fixture)

    def test_secondary_twse_route_preserves_official_amount(self):
        def fixture(url, **_):
            if url == TWSE_DAILY:
                raise OSError("official endpoint unavailable")
            if url == TWSE_DAILY_ALT:
                return twse([["2313", "9", "10", "88"]])
            return tpex([["3491", "2", "--"]])
        rows = day_rows(DAY, {"2313", "3491"}, fixture)
        self.assertEqual([row["turnover_twd"] for row in rows], [0, 88, 2])

    def test_mismatched_date_fails(self):
        with self.assertRaisesRegex(ValueError, "日期不符"):
            parse_daily(tpex([["3491", "0", "--"]]), date(2026, 12, 10), "TPEx", {"3491"})

    def test_calendar_rejects_a_non_session_without_falling_back_to_an_old_date(self):
        def fake(url, **_):
            self.assertEqual(url, TWSE_CALENDAR)
            return {"date": "20261201", "stat": "OK", "fields": ["日期"], "data": [["115/12/08"]]}
        with self.assertRaisesRegex(ValueError, "尚無完整"):
            calendar(DAY, fake)
