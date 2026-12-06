"""Current CN snapshot adapter. Requires TUSHARE_TOKEN and API permissions.
No historical PIT or backtesting support."""
import argparse,csv,os,time,math
from collections import defaultdict
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

def main():
 import tushare as ts
 p=argparse.ArgumentParser();p.add_argument('--output',default='data/cn.csv');a=p.parse_args()
 token=os.environ.get('TUSHARE_TOKEN')
 if not token: raise SystemExit('TUSHARE_TOKEN required')
 pro=ts.pro_api(token); today=datetime.now(ZoneInfo('Asia/Shanghai')).date(); end=today.strftime('%Y%m%d')
 def call(name,**kw):
  for attempt in range(3):
   try:
    d=getattr(pro,name)(**kw);return d.to_dict('records')
   except Exception:
    if attempt==2:raise
    time.sleep(2**attempt)
 def num(x):
  try:
   x=float(x);return x if math.isfinite(x) else None
  except (ValueError,TypeError):return None
 def scaled(x,scale):
  x=num(x);return x*scale if x is not None else None
 def iso(x): return datetime.strptime(str(x),'%Y%m%d').date().isoformat()
 cal=call('trade_cal',exchange='SSE',start_date=(today-timedelta(days=65)).strftime('%Y%m%d'),end_date=end,is_open='1',fields='cal_date,is_open')
 sessions=sorted({r['cal_date'] for r in cal if str(r['cal_date'])<=end},reverse=True)
 if len(sessions)<20:raise RuntimeError('insufficient trading sessions')
 quote=[]
 for s in sessions[:3]:
  quote=call('daily_basic',trade_date=s,fields='ts_code,trade_date,pe_ttm,pb,total_mv')
  if len(quote)>=3000:break
 else:raise RuntimeError('daily_basic coverage insufficient')
 if len({r['ts_code'] for r in quote})!=len(quote):raise RuntimeError('duplicate quote keys')
 dates=sessions[sessions.index(s):sessions.index(s)+20]
 if len(dates)!=20:raise RuntimeError('insufficient history')
 turnover=defaultdict(float);obs=defaultdict(int)
 for d in dates:
  day=call('daily',trade_date=d,fields='ts_code,amount')
  if len(day)<3000 or len({r['ts_code'] for r in day})!=len(day):raise RuntimeError(f'daily coverage/duplicate failure {d}')
  for x in day:
   v=num(x['amount'])
   if v is not None: turnover[x['ts_code']]+=v*1000;obs[x['ts_code']]+=1
 universe=call('stock_basic',exchange='',list_status='L',fields='ts_code,name,industry,list_date')
 if len(universe)<3000:raise RuntimeError('stock_basic coverage insufficient')
 basic={x['ts_code']:x for x in universe}
 def annual(name,fields,statements=False):
  out={}
  for y in (today.year-2,today.year-1):
   period=f'{y}1231'; rr=call(name,period=period,fields=fields)
   if len(rr)<3000:raise RuntimeError(f'{name} coverage insufficient for {period}')
   for x in rr:
    if statements and str(x.get('report_type'))!='1':continue
    ann=str(x.get('ann_date')); actual=str(x.get('f_ann_date') or '')
    if len(ann)!=8 or not ann.isdigit():continue
    if len(actual)==8 and actual.isdigit():ann=max(ann,actual)
    if ann>end:continue
    key=(x['ts_code'],str(x['end_date'])); x['_ann']=ann
    if key not in out or ann>out[key]['_ann']:out[key]=x
  return out
 fin=annual('fina_indicator_vip','ts_code,ann_date,end_date,roe,roic,or_yoy,netprofit_yoy,debt_to_assets')
 cf=annual('cashflow_vip','ts_code,ann_date,f_ann_date,end_date,report_type,n_cashflow_act,c_pay_acq_const_fiolta',True)
 periods_by_ticker=defaultdict(list)
 for t,period in fin: periods_by_ticker[t].append(period)
 rows=[]
 for q in quote:
  t=q['ts_code']; b=basic.get(t)
  if not b:continue
  periods=sorted(periods_by_ticker[t],reverse=True)
  common=[period for period in periods if (t,period) in cf]
  if not common:continue
  period=common[0]; f=fin[t,period];c=cf[t,period]; cap=scaled(q['total_mv'],10000)
  ocf=num(c['n_cashflow_act']); capex=num(c['c_pay_acq_const_fiolta']); fcf=(ocf-capex)/cap if cap and ocf is not None and capex is not None and capex>=0 else None
  prior=fin.get((t,f'{int(period[:4])-1}1231'),{})
  rows.append(dict(ticker=t,issuer_id=t,name=b['name'],market='CN',sector=b.get('industry') or 'unknown',quote_date=iso(q['trade_date']),filing_date=iso(max(f['_ann'],c['_ann'],prior.get('_ann','00000000'))),period_end=iso(period),market_cap_cny=cap,adv20_cny=turnover[t]/20 if obs[t]>=15 else None,status='risk' if 'ST' in b['name'].upper() or '退' in b['name'] else 'normal',governance='unknown',source='Tushare: daily_basic/daily/stock_basic/fina_indicator_vip/cashflow_vip; annual FCF',pe=q['pe_ttm'],pb=q['pb'],fcf_yield=fcf,roe=scaled(f['roe'],.01),roic=scaled(f['roic'],.01),revenue_yoy=scaled(f['or_yoy'],.01),profit_yoy=scaled(f['netprofit_yoy'],.01),leverage=scaled(f['debt_to_assets'],.01),prior_profit_yoy=scaled(prior.get('netprofit_yoy'),.01)))
 if len(rows)<3000:raise RuntimeError('joined financial snapshot insufficient')
 path=Path(a.output);path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp')
 with tmp.open('w',encoding='utf-8',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
 tmp.replace(path); print(f'{len(rows)} rows, quote date {s}, as of {today}')
if __name__=='__main__':main()
