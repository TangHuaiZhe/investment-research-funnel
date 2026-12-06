"""Deterministic research prioritizer. Python 3.10+, standard library only."""
import argparse,csv,json,math,statistics,hashlib
from collections import Counter,defaultdict
from datetime import date
from pathlib import Path

METRICS='pe pb fcf_yield roe roic revenue_yoy profit_yoy net_cash_ratio leverage prior_profit_yoy coverage_count asset_discount event_score'.split()
REQUIRED='ticker issuer_id name market sector quote_date filing_date period_end market_cap_cny adv20_cny status governance source'.split()
RULES={
 'deep_value':({'pe':-1,'pb':-1,'fcf_yield':1,'roe':1},lambda r: positive(r,'pe') and positive(r,'fcf_yield'),'低估值是否源于永久性盈利衰退？'),
 'quality_compounder':({'roic':1,'roe':1,'revenue_yoy':1,'fcf_yield':1},lambda r: above(r,'roic',.12) and positive(r,'fcf_yield'),'高资本回报是否可持续，估值是否已透支？'),
 'net_cash':({'net_cash_ratio':1,'fcf_yield':1,'pb':-1},lambda r: above(r,'net_cash_ratio',.25) and positive(r,'fcf_yield'),'现金是否受限、存在债务遗漏或无法分配？'),
 'overlooked_quality':({'coverage_count':-1,'roic':1,'revenue_yoy':1,'fcf_yield':1},lambda r: below(r,'coverage_count',5) and positive(r,'fcf_yield'),'低覆盖是否代表真实壁垒，还是业务缺乏价值？'),
 'recovery':({'profit_yoy':1,'revenue_yoy':1,'fcf_yield':1},lambda r: below(r,'prior_profit_yoy',0) and positive(r,'profit_yoy') and positive(r,'revenue_yoy'),'改善是否来自低基数或一次性损益？'),
 'asset_discount':({'asset_discount':1,'net_cash_ratio':1,'pb':-1},lambda r: above(r,'asset_discount',.25) and bool(r.get('special_evidence')),'资产是否可变现，是否存在隐藏负债及税费？'),
 'special_event':({'event_score':1},lambda r: above(r,'event_score',0) and bool(r.get('special_evidence')),'事件是否有正式公告、失败概率及完成期限？'),
 'growth_inflection':({'revenue_yoy':1,'profit_yoy':1,'roic':1,'fcf_yield':1},lambda r: above(r,'revenue_yoy',.15) and positive(r,'profit_yoy'),'增长来自可持续订单还是补贴、并购或提前确认？')}
FINANCIAL={'bank','insurance','broker','reit','银行','保险','证券','多元金融','房地产信托','银行业','保险业','证券业','其他金融','金融','信托','unknown'}
def n(v):
 try:
  x=float(v); return x if math.isfinite(x) else None
 except (TypeError,ValueError): return None
def above(r,k,v): return r.get(k) is not None and r[k]>=v
def below(r,k,v): return r.get(k) is not None and r[k]<=v
def positive(r,k): return r.get(k) is not None and r[k]>0
def market_cap_in_range(cap, minimum, maximum=None):
 return cap is not None and cap > 0 and cap >= minimum and (maximum is None or cap < maximum)

def iso(v): return date.fromisoformat(v)
def pct(values,x,direction):
 a=[v*direction for v in values]; x*=direction
 return 100*(sum(v<x for v in a)+.5*sum(v==x for v in a))/len(a)
def validate(row,cfg,asof):
 r=dict(row)
 if any(not str(r.get(k,'')).strip() for k in REQUIRED): return r,'missing_required'
 if r['market'] not in cfg['min_market_cap_cny']: return r,'unsupported_market'
 try:
  q,f,p=map(iso,[r['quote_date'],r['filing_date'],r['period_end']])
  if not p<=f<=asof or q>asof: return r,'future_or_invalid_dates'
  if (asof-q).days>cfg['max_quote_age_days'] or (asof-p).days>cfg['max_financial_age_days']: return r,'stale_data'
 except (ValueError,TypeError): return r,'invalid_date'
 for k in METRICS+['market_cap_cny','adv20_cny']: r[k]=n(r.get(k))
 if r['status']!='normal': return r,'trading_or_listing_risk'
 if r['governance']=='fail': return r,'governance_risk'
 if r['governance'] not in {'pass','unknown'}: return r,'invalid_governance'
 market = r['market']
 max_cap = cfg.get('max_market_cap_cny', {}).get(market)
 if not market_cap_in_range(r['market_cap_cny'], cfg['min_market_cap_cny'][market], max_cap): return r,'size_or_missing'
 if not above(r,'adv20_cny',cfg['min_adv20_cny'][r['market']]): return r,'liquidity_or_missing'
 if r['sector'].lower() in FINANCIAL: return r,'sector_model_not_implemented'
 for k in ('pe','pb'):
  if not positive(r,k): r[k]=None
 return r,None

def run(rows,cfg,asof,history=None):
 history=history or {}; rejects=[]; valid=[]; counts=Counter(x.get('ticker') for x in rows)
 for row in rows:
  r,reason=validate(row,cfg,asof)
  if counts[row.get('ticker')]>1: reason='duplicate_ticker'
  if reason: rejects.append({'ticker':row.get('ticker'),'reason':reason}); continue
  valid.append(r)
 groups=defaultdict(list)
 for r in valid: groups[(r['market'],r['sector'])].append(r)
 candidates=[]
 for r in valid:
  peers=groups[(r['market'],r['sector'])]; hits=[]
  for strategy,(weights,gate,question) in RULES.items():
   if not gate(r): continue
   vals={}
   for k,d in weights.items():
    sample=[p[k] for p in peers if p.get(k) is not None]
    if r.get(k) is not None and len(sample)>=cfg['min_peer_count']: vals[k]=round(pct(sample,r[k],d),2)
   if len(vals)!=len(weights): continue
   score=round(statistics.mean(vals.values()),2)
   if score>=cfg['min_score']: hits.append({'strategy':strategy,'score':score,'factor_percentiles':vals,'first_rejection':question})
  if not hits: rejects.append({'ticker':r['ticker'],'reason':'no_qualified_signal_or_insufficient_peers'}); continue
  hits.sort(key=lambda h:(-h['score'],h['strategy']))
  candidates.append({**r,'hits':hits,'score':hits[0]['score'],'strategy':hits[0]['strategy'],'research_status':'needs_governance_verification' if r['governance']=='unknown' else 'needs_primary_evidence','first_rejection':hits[0]['first_rejection']})
 candidates.sort(key=lambda r:(-r['score'],cfg['market_priority'].index(r['market']),r['ticker']))
 selected=[]; sectors=Counter(); strategies=Counter(); issuers=set()
 for r in candidates:
  group=(r['market'],r['sector']); last=history.get(r['issuer_id']); cooldown=last and 0<=(asof-iso(last)).days<cfg['cooldown_days']
  if cooldown or r['issuer_id'] in issuers or sectors[group]>=cfg['max_per_sector_market'] or strategies[r['strategy']]>=cfg['max_per_strategy'] or len(selected)>=cfg['top_n']:
   r['queue_status']='deferred'; continue
  r['queue_status']='selected'; selected.append(r); issuers.add(r['issuer_id']); sectors[group]+=1; strategies[r['strategy']]+=1
 return {'as_of':str(asof),'counts':{'input':len(rows),'valid':len(valid),'signal':len(candidates),'selected':len(selected)},'selected':selected,'candidates':candidates,'rejected':rejects}

def main():
 p=argparse.ArgumentParser(); p.add_argument('--input',required=True); p.add_argument('--as-of',required=True); p.add_argument('--config',default='config.json'); p.add_argument('--output',default='output'); p.add_argument('--history'); p.add_argument('--demo',action='store_true'); a=p.parse_args()
 cfg=json.loads(Path(a.config).read_text()); raw=Path(a.input).read_bytes()
 with open(a.input,encoding='utf-8-sig',newline='') as f: rows=list(csv.DictReader(f))
 if not rows: raise SystemExit('Empty input: refusing to publish an empty scan')
 if any((r.get('source') or '').startswith(('AKShare/', 'AKShare:')) for r in rows):
  meta_path = Path(a.input).with_suffix('.meta.json')
  try:
   meta = json.loads(meta_path.read_text())
  except (OSError, ValueError) as exc:
   raise SystemExit('Missing or unreadable AKShare metadata') from exc
  if meta.get('provider')!='akshare' or meta.get('status')!='complete' or meta.get('partial') is not False or meta.get('as_of')!=a.as_of or meta.get('input_sha256')!=hashlib.sha256(raw).hexdigest(): raise SystemExit('Incomplete, partial or mismatched AKShare snapshot')
 if not a.demo and any(r.get('source','').startswith('SYNTHETIC') for r in rows): raise SystemExit('Synthetic data requires --demo')
 history=json.loads(Path(a.history).read_text()) if a.history and Path(a.history).exists() else {}
 result=run(rows,cfg,iso(a.as_of),history); result['demo']=a.demo; result['input_sha256']=hashlib.sha256(raw).hexdigest(); result['config']=cfg
 out=Path(a.output); out.mkdir(parents=True,exist_ok=True); (out/'run.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
 cols=['ticker','name','market','sector','strategy','score','research_status','first_rejection','source','quote_date','filing_date','period_end']
 with (out/'queue.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=cols,extrasaction='ignore'); w.writeheader(); w.writerows(result['selected'])
 lines=['# 投资研究候选队列',f'日期：{a.as_of} | '+('合成演示数据，不代表真实公司' if a.demo else '筛选信号，尚未核实原始披露，不构成买卖建议'),f"漏斗：{result['counts']}",'']
 for r in result['selected']:
  lines += [f"## {r['ticker']} {r['name']}",f"- 信号：{r['strategy']} / {r['score']}（同行百分位均值，不是预期收益率）",f"- 反证：{r['first_rejection']}",f"- 来源：{r['source']}；财报期 {r['period_end']}；公告日 {r['filing_date']}",'- 下一步：核对交易所公告、最近三年财报、现金流与股权治理；说明市场预期、估值区间及退出研究的条件。','- 对接 deep-equity-research：检查仓库最新版本后按其实际规范执行，不把筛选信号当作结论。','']
 (out/'research_queue.md').write_text('\n'.join(lines),encoding='utf-8')
 print(json.dumps(result['counts'],ensure_ascii=False))
if __name__=='__main__': main()
