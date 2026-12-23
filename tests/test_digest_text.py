import unittest

import pandas as pd

from digest_text import DISCLAIMER, ESTIMATE_CAVEAT, digest_headline_block, summary_paragraph


class DigestTextTest(unittest.TestCase):
    def test_header_and_summary_style(self):
        sector = pd.DataFrame([
            {"sector": "IC設計", "net_5d": 12.3, "momentum": 2.1},
            {"sector": "記憶體", "net_5d": 8.0, "momentum": -1.0},
            {"sector": "航運", "net_5d": 3.2, "momentum": 1.5},
            {"sector": "金融", "net_5d": -9.4, "momentum": -2.0},
            {"sector": "塑膠", "net_5d": -4.1, "momentum": 0.6},
        ])
        flips = pd.DataFrame([
            {"sector": "航運", "flip": "漲潮", "prev_net_5d": -6.5, "net_5d": 3.2, "momentum": 1.5},
        ])
        block = digest_headline_block("2026-12-22", 25, sector, flips)
        self.assertIn("資料日期 2026-12-22", block["header"])
        self.assertIn("近 25 個交易日", block["header"])
        self.assertIn(ESTIMATE_CAVEAT, block["header"])
        self.assertIn("IC設計", block["summary"])
        self.assertIn("流入加速", block["summary"])
        self.assertIn("流入放緩", block["summary"])
        self.assertIn("值得注意的翻轉是航運", block["summary"])
        self.assertIn("-6.5 億", block["summary"])
        self.assertIn("+3.2 億", block["summary"])
        self.assertIn("流出加速", block["summary"])
        self.assertTrue(block["summary"].endswith(DISCLAIMER))

    def test_empty_sector_still_has_disclaimer(self):
        text = summary_paragraph(pd.DataFrame(), pd.DataFrame())
        self.assertIn(DISCLAIMER, text)


if __name__ == "__main__":
    unittest.main()
