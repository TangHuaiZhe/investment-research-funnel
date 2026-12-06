import csv
from pathlib import Path
fields='ticker issuer_id name market sector quote_date filing_date period_end market_cap_cny adv20_cny status governance source pe pb fcf_yield roe roic revenue_yoy profit_yoy net_cash_ratio leverage prior_profit_yoy coverage_count asset_discount event_score special_evidence'.split()
path=Path(__file__).with_name('demo.csv')
with path.open('w',newline='',encoding='utf-8') as f:
 w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
 for market in ['CN','HK','US']:
  for i in range(12):
   w.writerow(dict(ticker=f'{market}-DEMO-{i:02}',issuer_id=f'{market}-{i}',name=f'虚构企业 {market}-{i}',market=market,sector='industrial',quote_date='2026-12-04',filing_date='2026-04-30',period_end='2025-12-31',market_cap_cny=2e9,adv20_cny=1e7,status='normal',governance='unknown',source='SYNTHETIC demo',pe=6+i*2,pb=.6+i*.2,fcf_yield=.15-i*.01,roe=.22-i*.01,roic=.20-i*.01,revenue_yoy=.22-i*.02,profit_yoy=.30-i*.025,net_cash_ratio=.65-i*.05,leverage=.3,prior_profit_yoy=-.1,coverage_count=i))
