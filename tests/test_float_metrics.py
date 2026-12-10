import unittest
from datetime import date
from decimal import Decimal

from float_metrics import concentration, metrics, parse_date, verified_row

DAY=date(2026,12,3)
ROW={"stock":"6870","date":"2026-12-03","effective_date":"2026-11-27",
     "observed_date":"2026-12-01","issued_shares":"1000","free_float_shares":"100",
     "source_url":"https://example.com/source"}

class FreeFloat(unittest.TestCase):
    def test_split_keeps_all_ratios_and_float_cap_invariant(self):
        old=metrics("600",10,-2,100)
        new=metrics("150",40,-8,400)
        self.assertEqual(old,new)
        self.assertEqual(old,{"float_cap":Decimal(60000),"turnover_pct":10,"net_pct":-2})

    def test_basis_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError,"股數基準不同"):
            verified_row(ROW,"6870",DAY,DAY,current_issued=4000)
        self.assertEqual(verified_row(ROW,"6870",DAY,DAY,1000),(100,1000))

    def test_reject_future_observation_effective_date_and_mismatched_trade(self):
        for change in ({"observed_date":"2026-12-04"},{"effective_date":"2026-12-04"},{"date":"2026-12-02"}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                verified_row({**ROW,**change},"6870",DAY,date(2026,12,4),1000)

    def test_strict_shares_and_signed_net(self):
        for free in ("0","NaN","1010","120.5"):
            with self.subTest(free=free),self.assertRaises(ValueError):
                verified_row({**ROW,"free_float_shares":free},"6870",DAY,DAY,1000)
        self.assertIsNone(metrics("50","20","--",100)["net_pct"])

    def test_custody_uses_own_denominator_on_same_date(self):
        rows=[{"資料日期":"20261127","持股分級":i,"股數":v} for i,v in
              [(11,10),(12,15),(13,20),(14,25),(15,35),(16,-5),(17,100)]]
        self.assertEqual(concentration(rows),(date(2026,11,27),95))
        with self.assertRaises(ValueError):
            concentration(rows[:-1])
        with self.assertRaises(ValueError):
            concentration(rows + [rows[1]])
        rows[0]["資料日期"]="20261204"
        with self.assertRaises(ValueError):
            concentration(rows)

    def test_exchange_date_formats(self):
        self.assertEqual(parse_date("1151203"),DAY)
        self.assertEqual(parse_date("20261203"),DAY)

if __name__ == "__main__":
    unittest.main()
