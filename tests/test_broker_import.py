import io
import unittest
import zipfile
from pathlib import Path

from broker_import import (
    BrokerImportError,
    analyze,
    parse_report_bytes,
    parse_uploads,
    ranking,
)
from engine import branch

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures'


def _tpex_utf8():
    text = (
        '資料日期,2026-12-29\n'
        '證券代號,證券商代號,證券商名稱,成交價格,買進股數,賣出股數\n'
        '6488,1020,測試合庫,50.5,3000,0\n'
        '6488,1020,測試合庫,51.0,1000,2000\n'
        '6488,9202,測試凱基,50.0,0,2500\n'
    )
    return text.encode('utf-8')


def _schema_csv():
    text = (
        'date,stock,broker,buy_qty,sell_qty,buy_price,sell_price\n'
        '2026-12-28,2330,1020 測試合庫,1000,0,99.5,0\n'
        '2026-12-29,2330,1020 測試合庫,0,800,0,101.2\n'
    )
    return text.encode('utf-8-sig')


class BrokerImportTest(unittest.TestCase):
    def test_twse_dual_column_cp950_aggregates(self):
        raw = (FIXTURES / 'broker_twse_dual_sample.csv').read_text(encoding='utf-8').encode('cp950')
        result = parse_report_bytes(raw, '2330.csv', fallback_date='2026-12-29')
        frame = result['rows']
        self.assertEqual(result['stock'], '2330')
        self.assertEqual(result['date'], '2026-12-29')
        self.assertEqual(list(frame.columns), ['date', 'stock', 'broker', 'buy_qty', 'sell_qty', 'buy_price', 'sell_price', 'available_date'])
        kgi = frame[frame.broker.str.contains('測試凱基')].iloc[0]
        self.assertEqual(kgi.buy_qty, 3000)
        self.assertEqual(kgi.sell_qty, 500)
        self.assertAlmostEqual(kgi.buy_price, (100 * 2000 + 101 * 1000) / 3000)
        self.assertEqual(kgi.sell_price, 101)
        self.assertEqual(kgi.available_date, '2026-12-29')

    def test_filename_and_roc_date(self):
        raw = (FIXTURES / 'broker_twse_dual_sample.csv').read_text(encoding='utf-8').encode('cp950')
        result = parse_report_bytes(raw, '2330_1151229.csv')
        self.assertEqual(result['date'], '2026-12-29')
        self.assertEqual(result['stock'], '2330')

    def test_tpex_utf8_with_header_date(self):
        result = parse_report_bytes(_tpex_utf8(), '6488.csv')
        frame = result['rows']
        self.assertEqual(result['stock'], '6488')
        self.assertEqual(result['date'], '2026-12-29')
        broker = frame[frame.broker.str.contains('測試合庫')].iloc[0]
        self.assertEqual(broker.buy_qty, 4000)
        self.assertEqual(broker.sell_qty, 2000)
        self.assertAlmostEqual(broker.buy_price, (50.5 * 3000 + 51.0 * 1000) / 4000)

    def test_schema_csv_roundtrip_and_merge(self):
        first = parse_uploads([('day1.csv', _schema_csv())])
        second = parse_report_bytes(_tpex_utf8(), '6488.csv')
        merged = parse_uploads([
            ('converted.csv', first['frame'].to_csv(index=False).encode('utf-8-sig')),
            ('6488.csv', _tpex_utf8()),
        ])
        self.assertEqual(merged['inventory']['stock_count'], 2)
        self.assertEqual(merged['inventory']['date_count'], 2)
        self.assertGreaterEqual(merged['inventory']['branch_count'], 2)
        self.assertEqual(len(second['rows']), 2)

    def test_zip_of_official_files(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('2330.csv', (FIXTURES / 'broker_twse_dual_sample.csv').read_text(encoding='utf-8').encode('cp950'))
            archive.writestr('6488.csv', _tpex_utf8())
        result = parse_uploads([('reports.zip', buffer.getvalue())], fallback_date='2026-12-29')
        self.assertEqual(result['inventory']['stocks'], ['2330', '6488'])

    def test_missing_date_asks_for_official_session_date(self):
        raw = (FIXTURES / 'broker_twse_dual_sample.csv').read_text(encoding='utf-8').encode('cp950')
        with self.assertRaises(BrokerImportError) as caught:
            parse_report_bytes(raw, '2330.csv')
        self.assertIn('交易日', str(caught.exception))

    def test_html_captcha_page_rejected(self):
        html = '<html><body>請輸入圖形驗證碼</body></html>'.encode('utf-8')
        with self.assertRaises(BrokerImportError) as caught:
            parse_report_bytes(html, '2330.csv', fallback_date='2026-12-29')
        self.assertIn('網頁', str(caught.exception))

    def test_ranking_and_existing_branch_math(self):
        raw = (FIXTURES / 'broker_twse_dual_sample.csv').read_text(encoding='utf-8').encode('cp950')
        frame = parse_report_bytes(raw, '2330.csv', fallback_date='2026-12-29')['rows']
        ranks = ranking(frame, '2330', '2026-12-29')
        self.assertTrue(ranks['buy'])
        self.assertGreater(ranks['buy'][0]['net_qty'], 0)
        broker = ranks['buy'][0]['broker']
        estimated = branch(frame, broker, 0.001425, 0.003)
        self.assertFalse(estimated.empty)
        payload = analyze(frame, stock='2330', date='2026-12-29', broker=broker)
        self.assertEqual(payload['inventory']['stock_count'], 1)
        self.assertTrue(payload['estimate'])
        self.assertIn('IndexedDB', payload['storage_note'])


if __name__ == '__main__':
    unittest.main()
