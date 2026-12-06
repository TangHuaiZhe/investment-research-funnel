import unittest,tempfile
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo
from pathlib import Path
import pandas as pd
from fetch_akshare import code,exchange,fcf_yield,annual_cash,history_stats,index_rows
from requests.exceptions import ConnectionError
from fetch_akshare import Provider, disclosed_earnings, market_quotes, run
from store import ingest
class ProviderTests(unittest.TestCase):
    def test_code(self):
        self.assertEqual(code('1'),'000001');self.assertEqual(exchange('920001'),'BJ')
    def test_fcf(self):
        self.assertAlmostEqual(fcf_yield(100,20,1000),.08);self.assertIsNone(fcf_yield(100,None,1000))
    def test_future_disclosure(self):
        p=date(2025,12,31);a=date(2026,4,30)
        df=pd.DataFrame([dict(REPORT_DATE='2025-12-31',NOTICE_DATE='2026-05-01',NETCASH_OPERATE=100,CONSTRUCT_LONG_ASSET=10)])
        self.assertIsNone(annual_cash(df,p,a))
    def test_duplicate(self):
        with self.assertRaises(RuntimeError):index_rows(pd.DataFrame({'代码':['1','000001']}),'代码')
    def test_stale_history(self):
        df=pd.DataFrame({'日期':pd.date_range('2026-01-01',periods=20),'收盘':[10]*20,'成交额':[100]*20})
        self.assertIsNone(history_stats(df,date(2026,1,21)))
        self.assertEqual(history_stats(df,date(2026,1,20)),(100,10))
    def test_disclosed_earnings_excludes_unknown_and_future_dates(self):
        rows = {
            '600519': {'最新公告日期': '2026-04-17'},
            '000333': {'最新公告日期': '2026-12-07'},
            '920002': {'最新公告日期': None},
        }
        self.assertEqual(set(disclosed_earnings(rows, date(2025, 12, 31), date(2026, 12, 4))), {'600519'})

    def test_tencent_spot_fallback_preserves_units_and_codes(self):
        provider = Mock()
        provider.call.side_effect = [
            ConnectionError('spot connection closed'),
            pd.DataFrame({
                'code': ['sz000333', 'bj920002'], 'name': ['美的集团', '万达轴承'],
                'zxj': ['93.56', '44.11'], 'zsz': ['7138.98', '28.10'],
                'turnover': ['401920', '6083'], 'pn': ['3.26', '3.63'],
            }),
        ]
        quotes, source = market_quotes(provider)
        self.assertEqual(source, 'Tencent')
        self.assertEqual(quotes['代码'].tolist(), ['000333', '920002'])
        self.assertAlmostEqual(quotes.loc[0, '总市值'], 713_898_000_000, places=2)
        self.assertEqual(quotes.loc[0, '成交额'], 4_019_200_000)
        self.assertEqual(quotes.loc[1, '市净率'], '3.63')

    def test_spot_rate_limit_is_not_retried(self):
        class RateLimitError(ConnectionError):
            pass

        spot = Mock(side_effect=RateLimitError('limited'))
        with tempfile.TemporaryDirectory() as directory, patch('fetch_akshare.time.sleep'):
            provider = Provider(SimpleNamespace(RateLimitError=RateLimitError, stock_zh_a_spot_em=spot), directory)
            with self.assertRaises(RateLimitError):
                provider.call(['stock_zh_a_spot_em'])
        spot.assert_called_once()

    def test_sunday_stops_before_any_spot_call(self):
        calendar = Mock(return_value=pd.DataFrame({'trade_date': [date(2026, 12, 4), date(2026, 12, 7)]}))
        spot = Mock()
        ak = SimpleNamespace(calendar_trade_date_hist_sina=calendar, stock_zh_a_spot_em=spot)
        sunday = datetime(2026, 12, 6, 18, tzinfo=ZoneInfo('Asia/Shanghai'))
        with tempfile.TemporaryDirectory() as directory, patch('fetch_akshare.datetime') as clock:
            clock.now.return_value = sunday
            with self.assertRaisesRegex(RuntimeError, 'Not a current CN trading day'):
                run(SimpleNamespace(cache=directory, delay=0), ak)
        calendar.assert_called_once()
        spot.assert_not_called()

    def test_store(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);s=p/'x.csv'
            s.write_text('ticker,market,quote_date,filing_date,period_end,source\nDEMO,CN,2026-01-20,2026-01-01,2025-12-31,SYNTHETIC\n')
            a=ingest(s,p/'db.duckdb',p/'parquet','2026-01-20','demo')
            b=ingest(s,p/'db.duckdb',p/'parquet','2026-01-20','demo')
            self.assertEqual(a,b);self.assertTrue(Path(a['parquet']).exists())
