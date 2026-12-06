"""AKShare CN provider. Current snapshots only, not point-in-time backtests."""
import argparse,csv,json,math,re,time,os,hashlib
from datetime import date,datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd
from requests.exceptions import ConnectionError, Timeout
from funnel import market_cap_in_range
from incremental import IncrementalCache, atomic_json

def number(x):
    try:
        v=float(x)
        return v if math.isfinite(v) else None
    except (ValueError,TypeError): return None

def ratio(x):
    v=number(x)
    return v/100 if v is not None else None

def day(x):
    if x is None or pd.isna(x): return None
    try: return pd.Timestamp(str(x)).date()
    except (ValueError,TypeError): return None

def code(x):
    s=str(x).strip()
    if not re.fullmatch(r'\d{1,6}',s): raise ValueError(f'Invalid CN code {s!r}')
    return s.zfill(6)

def exchange(c):
    if c.startswith('6'): return 'SH'
    if c.startswith(('0','3')): return 'SZ'
    if c.startswith(('4','8','92')): return 'BJ'
    raise ValueError(f'Unknown CN exchange {c}')

def required(frame,fields):
    missing=set(fields)-set(frame.columns)
    if missing: raise RuntimeError(f'Upstream schema changed: missing {sorted(missing)}')
    if frame.empty: raise RuntimeError('Upstream returned no rows')
    return frame

def index_rows(frame,key):
    out={}
    for r in frame.to_dict('records'):
        k=code(r[key])
        if k in out: raise RuntimeError(f'Duplicate security {k}')
        out[k]=r
    return out

def fcf_yield(ocf,capex,cap):
    a,b,c=map(number,(ocf,capex,cap))
    return (a-b)/c if a is not None and b is not None and b>=0 and c is not None and c>0 else None

def disclosed_earnings(earnings, period, asof):
    return {
        ticker: row
        for ticker, row in earnings.items()
        if (announcement := day(row['最新公告日期'])) and period <= announcement <= asof
    }

def annual_cash(frame,period,asof):
    required(frame,['REPORT_DATE','NOTICE_DATE','NETCASH_OPERATE','CONSTRUCT_LONG_ASSET'])
    found=[]
    for r in frame.to_dict('records'):
        report,notice=day(r['REPORT_DATE']),day(r['NOTICE_DATE'])
        update=day(r.get('UPDATE_DATE'))
        available=max(notice,update) if notice and update else notice
        if report==period and available and report<=available<=asof: found.append((available,r))
    if not found: return None
    found.sort(key=lambda x:x[0],reverse=True)
    return found[0]

def history_stats(frame,session):
    required(frame,['日期','收盘','成交额'])
    entries={}
    for r in frame.to_dict('records'):
        d=day(r['日期'])
        if not d or d>session: continue
        if d in entries: raise RuntimeError('Duplicate history date')
        entries[d]=r
    dates=sorted(entries)[-20:]
    if len(dates)!=20 or dates[-1]!=session: return None
    amounts=[number(entries[d]['成交额']) for d in dates]
    if any(a is None or a<0 for a in amounts): return None
    # These are 20 observed trading bars, not necessarily 20 market sessions.
    if (dates[-1]-dates[0]).days>40: return None
    return sum(amounts)/20,number(entries[session]['收盘'])

class Provider:
    def __init__(self,ak,cache,delay=.4):
        self.ak=ak;self.cache=Path(cache);self.cache.mkdir(parents=True,exist_ok=True);self.delay=delay
    def is_rate_limited(self, error):
        return isinstance(error, getattr(self.ak, 'RateLimitError', ()))

    def call(self,names,cache_key=None,ttl=0,**kwargs):
        path=self.cache/(cache_key+'.parquet') if cache_key else None
        if path and path.exists() and time.time()-path.stat().st_mtime<ttl:
            return pd.read_parquet(path)
        fn=next((getattr(self.ak,n,None) for n in names if callable(getattr(self.ak,n,None))),None)
        if not fn: raise RuntimeError(f'No supported AKShare API: {names}')
        for attempt in range(3):
            time.sleep(self.delay+attempt)
            try:
                frame=fn(**kwargs)
                if frame.empty: raise RuntimeError('Empty response')
                if path:
                    tmp=path.with_suffix('.tmp.parquet');frame.to_parquet(tmp,index=False);tmp.replace(path)
                return frame
            except Exception as error:
                if attempt==2 or self.is_rate_limited(error): raise
                time.sleep(5 * (attempt+1))

def market_quotes(provider):
    try:
        quotes = provider.call(['stock_zh_a_spot_em'])
    except (ConnectionError, Timeout):
        if not callable(getattr(provider.ak, 'stock_zh_a_spot_tx', None)):
            raise
        return normalize_tencent_quotes(provider.call(['stock_zh_a_spot_tx'])), 'Tencent'
    return quotes, 'Eastmoney'


def normalize_tencent_quotes(frame):
    required(frame, ['code', 'name', 'zxj', 'zsz', 'turnover', 'pn'])
    quotes = frame[['code', 'name', 'zxj', 'zsz', 'turnover', 'pn']].rename(columns={
        'code': '代码', 'name': '名称', 'zxj': '最新价',
        'zsz': '总市值', 'turnover': '成交额', 'pn': '市净率',
    })
    symbols = quotes['代码'].str.extract(r'^(sh|sz|bj)([0-9]{6})$')
    if symbols.isna().any().any() or any(
        prefix.upper() != exchange(ticker) for prefix, ticker in symbols.itertuples(index=False, name=None)
    ):
        raise RuntimeError('Invalid Tencent A-share symbols')
    quotes['代码'] = symbols[1]
    # Tencent rounds market cap to 0.01 hundred million yuan and turnover to 10,000 yuan.
    quotes['总市值'] = pd.to_numeric(quotes['总市值'], errors='coerce') * 100_000_000
    quotes['成交额'] = pd.to_numeric(quotes['成交额'], errors='coerce') * 10_000
    return quotes


def run(args,ak):
    today=datetime.now(ZoneInfo('Asia/Shanghai'))
    asof=today.date()
    if today.hour<16: raise RuntimeError('Run after 16:00 China time; intraday quotes are not supported')
    p=Provider(ak,args.cache,args.delay)
    cal=p.call(['calendar_trade_date_hist_sina','tool_trade_date_hist_sina'],cache_key='calendar',ttl=86400)
    required(cal,['trade_date'])
    sessions=sorted({day(d) for d in cal['trade_date'] if day(d) and day(d)<=asof})
    if not sessions or sessions[-1]!=asof: raise RuntimeError('Not a current CN trading day; refusing to stamp stale spot data')
    collect_snapshot(args, p, asof, sessions, lambda: market_quotes(p))


def collect_snapshot(args, p, asof, sessions, get_quotes, *, history_source="Eastmoney"):
    """Collect from an explicit quote snapshot after the caller establishes its session."""
    session = sessions[-1]
    inc=IncrementalCache(p,Path(args.cache)/'incremental',args.financial_ttl_days,args.force_refresh)
    year=asof.year-1 if (asof.month,asof.day)>=(5,1) else asof.year-2
    period=date(year,12,31); prior=date(year-1,12,31)
    cols=['股票代码','所处行业','最新公告日期','净资产收益率','营业总收入-同比增长','净利润-同比增长']
    def earnings(per):
        df=p.call(['stock_yjbb_em','stock_zh_a_yjbb_em'],cache_key=f'earnings-{per}',ttl=86400 if per==period else 86400*14,date=per.strftime('%Y%m%d'))
        return index_rows(required(df,cols),'股票代码')
    annual=earnings(period); previous=earnings(prior)
    quotes, quote_source = get_quotes()
    quotes=index_rows(required(quotes,['代码','名称','总市值','市净率','最新价','成交额']),'代码')
    if len(quotes)<args.min_universe: raise RuntimeError('Quote coverage below threshold')
    annual = disclosed_earnings(annual, period, asof)
    covered_quotes = quotes.keys() & annual.keys()
    if len(covered_quotes) < args.min_universe:
        raise RuntimeError(
            f'Annual report coverage below threshold: {len(covered_quotes)}/{len(quotes)} quoted securities'
        )
    rows=[];failures=[];eligible=0
    fields='ticker issuer_id name market sector quote_date filing_date period_end market_cap_cny adv20_cny status governance source pe pb fcf_yield roe roic revenue_yoy profit_yoy net_cash_ratio leverage prior_profit_yoy coverage_count asset_discount event_score special_evidence'.split()
    for c,q in sorted(quotes.items()):
        cap=number(q['总市值']);amount=number(q['成交额']);name=str(q['名称'])
        if not market_cap_in_range(cap, args.min_cap, args.max_cap):
            continue
        if amount is None or amount<=0 or 'ST' in name.upper() or '退' in name: continue
        eligible+=1
        if args.limit and eligible>args.limit: break
        f=annual.get(c)
        try:
            ex=exchange(c)
            if not f: raise ValueError('missing annual earnings available by scan date')
            ann=day(f['最新公告日期'])
            sector=f['所处行业']
            if pd.isna(sector) or not str(sector).strip(): raise ValueError('missing sector')
            if any(k in str(sector) for k in ('银行','证券','保险','金融','信托')): continue
            h=inc.history(c,session,sessions,history_stats,number(q['最新价']))
            hist=history_stats(h,session)
            if not hist: raise ValueError('insufficient current daily history')
            adv,close=hist; spot=number(q['最新价'])
            if close is None or spot is None or abs(close-spot)>.011: raise ValueError('spot/date mismatch')
            if adv<args.min_adv: continue
            cf=inc.cash(ex+c,period,asof,ann,annual_cash)
            if not cf: raise ValueError('missing dated annual cash flow')
            cfdate,cfrow=cf; fcf=fcf_yield(cfrow['NETCASH_OPERATE'],cfrow['CONSTRUCT_LONG_ASSET'],cap)
            if fcf is None: raise ValueError('unusable cash flow')
            prior_f=previous.get(c,{})
            prev_ann=day(prior_f.get('最新公告日期'))
            prior_growth=ratio(prior_f.get('净利润-同比增长')) if prev_ann and prior<=prev_ann<=asof else None
            # Eastmoney dynamic PE is not TTM. Derive annual PE from disclosed annual net profit only if explicit field exists.
            profit=number(f.get('净利润-净利润'))
            pe=cap/profit if profit is not None and profit>0 else None
            rows.append(dict(ticker=ex+'.'+c,issuer_id=ex+'.'+c,name=name,market='CN',sector=str(sector),quote_date=str(session),filing_date=str(max(ann,cfdate,prev_ann if prior_growth is not None else ann)),period_end=str(period),market_cap_cny=cap,adv20_cny=adv,status='normal',governance='unknown',source=f'AKShare/Eastmoney earnings and cash flow; {history_source} unadjusted bars; {quote_source} closing spot; PE=annual not TTM',pe=pe,pb=number(q['市净率']),fcf_yield=fcf,roe=ratio(f['净资产收益率']),revenue_yoy=ratio(f['营业总收入-同比增长']),profit_yoy=ratio(f['净利润-同比增长']),prior_profit_yoy=prior_growth))
        except Exception as e:
            if p.is_rate_limited(e):
                raise
            failures.append({'code':c,'error':type(e).__name__+': '+str(e)[:180]})
            if len(failures)>=20 and not rows: raise RuntimeError('Repeated provider/schema failures; aborting')
    attempted=min(eligible,args.limit) if args.limit else eligible
    meta={'provider':'akshare','version':getattr(p.ak,'__version__','unknown'),'as_of':str(asof),'annual_period':str(period),'quote_count':len(quotes),'quote_source':quote_source,'history_source':history_source,'earnings_count':len(covered_quotes),'eligible_attempted':attempted,'normalized_rows':len(rows),'failures':failures,'partial':bool(args.limit),'note':'Current snapshot, 20 complete exchange sessions required; governance unknown; missing factors remain null'}
    path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True)
    meta_path=path.with_suffix('.meta.json');meta['incremental_stats']=dict(inc.stats);meta['status']='failed';atomic_json(meta,meta_path)
    if not rows or (not args.limit and (len(failures)/max(attempted,1)>args.max_failure_rate or len(rows)<args.min_rows)):
        raise RuntimeError('Coverage gate failed; inspect metadata; no new CSV produced')
    tmp=path.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    tmp.replace(path)
    meta['status']='complete';meta['input_sha256']=hashlib.sha256(path.read_bytes()).hexdigest();atomic_json(meta,meta_path)
    print(json.dumps({k:v for k,v in meta.items() if k!='failures'},ensure_ascii=False))

def main():
    import akshare as ak
    p=argparse.ArgumentParser()
    p.add_argument('--output',default='data/cn-akshare.csv');p.add_argument('--cache',default='data/akshare-cache')
    config = json.loads(Path(__file__).with_name('config.json').read_text())
    p.add_argument('--delay', type=float, default=1.0)
    p.add_argument('--min-cap', type=float, default=config['min_market_cap_cny']['CN'])
    p.add_argument('--max-cap', type=float, default=config.get('max_market_cap_cny', {}).get('CN'),
                   help='Exclusive A-share market cap ceiling in CNY')
    p.add_argument('--min-adv', type=float, default=config['min_adv20_cny']['CN'])
    p.add_argument('--min-universe',type=int,default=3000);p.add_argument('--min-rows',type=int,default=1000);p.add_argument('--max-failure-rate',type=float,default=.15)
    p.add_argument('--financial-ttl-days',type=int,default=14)
    p.add_argument('--force-refresh',action='store_true')
    p.add_argument('--limit',type=int,default=0,help='Explicit partial smoke test; never use for full-market rankings')
    a=p.parse_args()
    if a.min_cap < 0 or not math.isfinite(a.min_cap) or (
        a.max_cap is not None and (not math.isfinite(a.max_cap) or a.max_cap <= a.min_cap)
    ):
        p.error('invalid market cap range')
    if a.financial_ttl_days<1 or a.limit<0 or a.delay<0 or not 0<=a.max_failure_rate<1: p.error('invalid limits')
    atomic_json({'provider':'akshare','status':'running','partial':bool(a.limit)},Path(a.output).with_suffix('.meta.json'))
    run(a,ak)
if __name__=='__main__':main()
