import unittest,tempfile
from datetime import date
from pathlib import Path
import pandas as pd
from fetch_akshare import code,exchange,fcf_yield,annual_cash,history_stats,index_rows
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
    def test_store(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);s=p/'x.csv'
            s.write_text('ticker,market,quote_date,filing_date,period_end,source\nDEMO,CN,2026-01-20,2026-01-01,2025-12-31,SYNTHETIC\n')
            a=ingest(s,p/'db.duckdb',p/'parquet','2026-01-20','demo')
            b=ingest(s,p/'db.duckdb',p/'parquet','2026-01-20','demo')
            self.assertEqual(a,b);self.assertTrue(Path(a['parquet']).exists())
