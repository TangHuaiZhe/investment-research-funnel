import tempfile,unittest
from datetime import date,timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pandas as pd
from requests.exceptions import ConnectionError
from incremental import IncrementalCache
from fetch_akshare import Provider,history_stats,annual_cash
class Fake:
    def __init__(self,sessions):
        self.sessions=sessions;self.calls=[];self.fail=False
    def call(self,names,**kw):
        self.calls.append(kw)
        if self.fail:raise RuntimeError('offline')
        if 'start_date' in kw:
            dates=[d for d in self.sessions if kw['start_date']<=d.strftime('%Y%m%d')<=kw['end_date']]
            return pd.DataFrame({'日期':dates,'收盘':[10.0]*len(dates),'成交额':[100.0]*len(dates)})
        return pd.DataFrame([dict(REPORT_DATE='2025-12-31',NOTICE_DATE='2026-04-01',NETCASH_OPERATE=100,CONSTRUCT_LONG_ASSET=10)])
class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.sessions=[date(2026,1,1)+timedelta(days=i) for i in range(60) if (date(2026,1,1)+timedelta(days=i)).weekday()<5]
        self.fake=Fake(self.sessions);self.c=IncrementalCache(self.fake,self.tmp.name)
    def test_next_day_tail_and_same_day_hit(self):
        a,b=self.sessions[-2:]
        self.c.history('000001',a,self.sessions,history_stats,10)
        self.c.history('000001',b,self.sessions,history_stats,10)
        self.assertEqual(self.fake.calls[-1]['start_date'],self.sessions[-3].strftime('%Y%m%d'))
        self.c.history('000001',b,self.sessions,history_stats,10)
        self.assertEqual(len(self.fake.calls),2)
        self.assertEqual(self.c.stats['history_cache_hit'],1)
    def test_financial_cache_and_disclosure_change(self):
        p=date(2025,12,31);a=date(2026,4,30)
        self.c.cash('SZ000001',p,a,date(2026,4,1),annual_cash)
        self.c.cash('SZ000001',p,a,date(2026,4,1),annual_cash)
        self.assertEqual(len(self.fake.calls),1)
        self.c.cash('SZ000001',p,a,date(2026,4,2),annual_cash)
        self.assertEqual(len(self.fake.calls),2)
    def test_failed_refresh_does_not_replace(self):
        a,b=self.sessions[-2:]
        self.c.history('000001',a,self.sessions,history_stats,10)
        path=Path(self.tmp.name)/'bars/000001.parquet';before=path.read_bytes()
        self.fake.fail=True
        with self.assertRaises(RuntimeError):self.c.history('000001',b,self.sessions,history_stats,10)
        self.assertEqual(before,path.read_bytes())
    def test_gap_repair(self):
        a,b=self.sessions[-2:]
        self.c.history('000001',a,self.sessions,history_stats,10)
        path=Path(self.tmp.name)/'bars/000001.parquet'
        frame=pd.read_parquet(path);frame.drop(frame.index[-8]).to_parquet(path,index=False)
        self.c.history('000001',b,self.sessions,history_stats,10)
        self.assertEqual(self.c.stats['history_repairs'],1)
    def test_history_switches_once_and_keeps_provider_caches_separate(self):
        class RateLimitError(ConnectionError):
            pass

        previous, session = self.sessions[-2:]
        self.c.history('000001', previous, self.sessions, history_stats, 10)
        original = Path(self.tmp.name) / 'bars/000001.parquet'
        original_bytes = original.read_bytes()
        primary = Mock(side_effect=RateLimitError('limited'))
        backup = Mock(return_value=pd.DataFrame({
            'date': self.sessions[-32:],
            'close': [10.0] * 32,
            'amount': [250.0] * 32,
            'volume': [500.0] * 32,
        }))
        ak = SimpleNamespace(RateLimitError=RateLimitError, stock_zh_a_hist_em=primary, stock_zh_a_hist_tx=backup)
        cache = IncrementalCache(Provider(ak, self.tmp.name, delay=0), self.tmp.name)
        for code in ('000001', '000002', '000001'):
            bars = cache.history(code, session, self.sessions, history_stats, 10, backup_symbol='sz'+code)
            self.assertEqual(history_stats(bars, session), (250.0, 10.0))
        self.assertEqual(cache.history_source, 'Tencent')
        self.assertEqual(cache.stats['history_source_switches'], 1)
        primary.assert_called_once()
        self.assertEqual(backup.call_count, 2)
        self.assertEqual(backup.call_args_list[0].kwargs, {
            'symbol': 'sz000001', 'adjust': '',
            'start_date': self.sessions[-32].strftime('%Y%m%d'),
            'end_date': session.strftime('%Y%m%d'),
        })
        self.assertEqual(original.read_bytes(), original_bytes)
        self.assertTrue((Path(self.tmp.name) / 'bars-tencent/000001.parquet').exists())
        self.assertEqual(cache.stats['history_cache_hit'], 1)

    def test_incomplete_history_does_not_trigger_source_switch(self):
        session = self.sessions[-1]
        primary = Mock(return_value=pd.DataFrame({'日期': [session], '收盘': [10], '成交额': [100]}))
        backup = Mock()
        ak = SimpleNamespace(stock_zh_a_hist_em=primary, stock_zh_a_hist_tx=backup)
        cache = IncrementalCache(Provider(ak, self.tmp.name, delay=0), self.tmp.name)
        with self.assertRaisesRegex(ValueError, 'incomplete latest 20 exchange sessions'):
            cache.history('000001', session, self.sessions, history_stats, 10, backup_symbol='sz000001')
        backup.assert_not_called()

    def test_missing_session_rejected(self):
        b=self.sessions[-1];self.fake.sessions=[d for d in self.sessions if d!=self.sessions[-5]]
        with self.assertRaises(ValueError):self.c.history('000001',b,self.sessions,history_stats,10)
    def test_force_refresh(self):
        b=self.sessions[-1];self.c.history('000001',b,self.sessions,history_stats,10)
        forced=IncrementalCache(self.fake,self.tmp.name,force=True)
        forced.history('000001',b,self.sessions,history_stats,10)
        self.assertEqual(len(self.fake.calls),2)
