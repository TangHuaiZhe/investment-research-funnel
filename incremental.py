"""Persistent local incremental cache for unadjusted daily bars and annual cash flow."""
from datetime import timedelta
from pathlib import Path
import json,os,tempfile,time
from collections import Counter
import pandas as pd
from requests.exceptions import ConnectionError, Timeout

def atomic_frame(frame,path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(suffix='.parquet',dir=path.parent);os.close(fd)
    try:
        frame.to_parquet(tmp,index=False);os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def atomic_json(data,path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(suffix='.json',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def clean_bars(frame,start,end):
    required={'日期','收盘','成交额'}
    if not required<=set(frame.columns) or frame.empty:raise ValueError('missing history schema or rows')
    f=frame.copy()
    f['日期']=pd.to_datetime(f['日期'],errors='coerce').dt.date
    if f['日期'].isna().any() or f['日期'].duplicated().any():raise ValueError('invalid/duplicate history date')
    if any(d>end or d<start for d in f['日期']):raise ValueError('history response outside requested range')
    for col in ['收盘','成交额']:
        f[col]=pd.to_numeric(f[col],errors='coerce')
        if f[col].isna().any() or (~f[col].map(lambda x: __import__('math').isfinite(x))).any():raise ValueError('invalid history values')
    if (f['收盘']<=0).any() or (f['成交额']<0).any():raise ValueError('invalid close/turnover')
    return f.sort_values('日期').reset_index(drop=True)

class IncrementalCache:
    def __init__(self,provider,root,financial_ttl_days=14,force=False):
        self.provider=provider;self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.ttl=financial_ttl_days*86400;self.force=force;self.stats=Counter()
        self.history_source = 'Eastmoney'

    def history(self, code, session, sessions, stats, spot, *, backup_symbol=None):
        if self.history_source == 'Eastmoney':
            try:
                return self._history(code, session, sessions, stats, spot)
            except Exception as error:
                if not backup_symbol or not callable(getattr(self.provider.ak, 'stock_zh_a_hist_tx', None)):
                    raise
                if not (isinstance(error, (ConnectionError, Timeout)) or self.provider.is_rate_limited(error)):
                    raise
                self.history_source = 'Tencent'
                self.stats['history_source_switches'] += 1
        if not backup_symbol:
            raise ValueError('Tencent history requires an exchange-prefixed symbol')
        return self._history(code, session, sessions, stats, spot, backup_symbol=backup_symbol)

    def _history(self, code, session, sessions, stats, spot, *, backup_symbol=None):
        """Extend one provider's cache with a two-session overlap or repair its full window."""
        folder = 'bars-tencent' if backup_symbol else 'bars'
        path=self.root/folder/f'{code}.parquet'
        expected=[d for d in sessions if d<=session][-32:]
        if len(expected)<20 or expected[-1]!=session:raise ValueError('insufficient trading calendar')
        start=expected[0]
        cached=None
        if path.exists() and not self.force:
            try:
                raw=pd.read_parquet(path)
                raw['日期']=pd.to_datetime(raw['日期'],errors='coerce').dt.date
                if raw['日期'].isna().any():raise ValueError('invalid cached dates')
                raw=raw.loc[(raw['日期']>=start)&(raw['日期']<=session)]
                if not raw.empty:cached=clean_bars(raw,start,session)
            except Exception:
                self.stats['history_cache_invalid']+=1
        def valid(frame):
            if frame is None:return False
            result=stats(frame,session)
            # A full calendar window prevents hidden internal gaps from passing ADV20.
            return result is not None and set(expected[-20:])<=set(frame['日期']) and result[1] is not None and spot is not None and abs(result[1]-spot)<=.011
        if valid(cached):
            self.stats['history_cache_hit']+=1;return cached
        fetch_start=start
        if cached is not None:
            last=max(cached['日期'])
            previous=[d for d in expected if d<=last]
            if previous:fetch_start=previous[max(0,len(previous)-2)]
        def fetch(begin):
            self.stats['history_requests']+=1
            dates = {'start_date': begin.strftime('%Y%m%d'), 'end_date': session.strftime('%Y%m%d')}
            if backup_symbol:
                frame = self.provider.call(['stock_zh_a_hist_tx'], symbol=backup_symbol, adjust='', **dates)
                # AKShare returns unadjusted closes and turnover amount in yuan.
                frame = frame.rename(columns={'date': '日期', 'close': '收盘', 'amount': '成交额'})
            else:
                frame = self.provider.call(['stock_zh_a_hist_em', 'stock_zh_a_hist'],
                                           symbol=code, period='daily', adjust='', **dates)
            return clean_bars(frame,begin,session)
        fresh=fetch(fetch_start)
        merged=fresh if cached is None else pd.concat([cached,fresh],ignore_index=True).drop_duplicates('日期',keep='last').sort_values('日期')
        if not valid(merged) and fetch_start>start:
            self.stats['history_repairs']+=1
            merged=fetch(start)
        # Preserve valid dated observations even if suspended or incomplete.
        atomic_frame(merged,path)
        if not valid(merged):raise ValueError('incomplete latest 20 exchange sessions or spot mismatch')
        self.stats['history_incremental' if fetch_start>start else 'history_bootstrap']+=1
        return merged
    def cash(self,symbol,period,asof,announcement,select):
        """Refresh on report-period rollover, changed disclosure date or periodic revision check."""
        path=self.root/'financial'/f'{symbol}-{period}.parquet'
        marker=path.with_suffix('.json')
        if path.exists() and marker.exists() and not self.force:
            try:
                m=json.loads(marker.read_text())
                age=time.time()-float(m['fetched_at'])
                if 0<=age<self.ttl and m['announcement']==str(announcement):
                    frame=pd.read_parquet(path)
                    chosen=select(frame,period,asof)
                    if chosen is not None:
                        self.stats['financial_cache_hit']+=1;return chosen
            except Exception:self.stats['financial_cache_invalid']+=1
        self.stats['financial_requests']+=1
        frame=self.provider.call(['stock_cash_flow_sheet_by_report_em'],symbol=symbol)
        chosen=select(frame,period,asof)
        if chosen is None:raise ValueError('missing dated annual cash flow; not using stale cache')
        atomic_frame(frame,path)
        atomic_json({'announcement':str(announcement),'fetched_at':time.time(),'period':str(period)},marker)
        return chosen
