"""Supplementary source landing zone; NOT a normalized funnel feed."""
import argparse,os,json,time,re
from pathlib import Path
from datetime import date
import urllib.request
import pandas as pd

def save(df,path):
    if df.empty: raise RuntimeError('empty provider response')
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp.parquet');df.to_parquet(temp,index=False);temp.replace(path)
    print(path,len(df))

def baostock(args,path):
    import baostock as bs
    if not re.fullmatch(r'(sh|sz)\.\d{6}',args.symbol): raise ValueError('BaoStock requires sh.600519 format')
    login=bs.login()
    if login.error_code!='0': raise RuntimeError(login.error_msg)
    try:
        q=bs.query_history_k_data_plus(args.symbol,'date,code,open,high,low,close,volume,amount,tradestatus',start_date=args.start,end_date=args.end,frequency='d',adjustflag='3')
        if q.error_code!='0': raise RuntimeError(q.error_msg)
        rows=[]
        while q.next(): rows.append(q.get_row_data())
        if q.error_code!='0': raise RuntimeError(q.error_msg)
        save(pd.DataFrame(rows,columns=q.fields),path)
    finally:bs.logout()

def yahoo(args,path):
    import yfinance as yf
    df=yf.Ticker(args.symbol).history(start=args.start,end=args.end,auto_adjust=False)
    save(df.reset_index(),path)

def sec(args,path):
    agent=os.environ.get('SEC_USER_AGENT','')
    if '@' not in agent: raise RuntimeError('Set SEC_USER_AGENT to your app name and contact email')
    if not args.symbol.isdigit() or len(args.symbol)>10: raise ValueError('SEC symbol must be numeric CIK')
    cik=args.symbol.zfill(10)
    url=f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json'
    request=urllib.request.Request(url,headers={'User-Agent':agent,'Accept':'application/json'})
    with urllib.request.urlopen(request,timeout=30) as response: data=json.load(response)
    path=path.with_suffix('.json');path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');tmp.replace(path);print(path)

def main():
    p=argparse.ArgumentParser();p.add_argument('provider',choices=['baostock','yfinance','sec']);p.add_argument('symbol');p.add_argument('--start',default='2020-01-01');p.add_argument('--end',default=str(date.today()));p.add_argument('--root',default='data/raw')
    a=p.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9.^=_-]+',a.symbol) or '..' in a.symbol or a.symbol=='.':p.error('invalid symbol')
    if date.fromisoformat(a.start)>=date.fromisoformat(a.end):p.error('start must precede end')
    path=Path(a.root)/a.provider/date.today().isoformat()/(a.symbol+'.parquet')
    {'baostock':baostock,'yfinance':yahoo,'sec':sec}[a.provider](a,path)
if __name__=='__main__':main()
