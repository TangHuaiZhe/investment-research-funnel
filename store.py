"""Local append-only normalized snapshots; no public redistribution."""
import argparse,hashlib,json,os
from pathlib import Path
from datetime import date
import duckdb

def ingest(source,db,root,asof,provider,allow_partial=False):
    source=Path(source);root=Path(root);db=Path(db)
    date.fromisoformat(asof)
    if provider not in {'akshare','tushare','baostock','sec','yfinance','demo'}: raise ValueError('unknown provider')
    meta_path=source.with_suffix('.meta.json')
    if provider=='akshare':
        meta=json.loads(meta_path.read_text())
        if meta.get('provider')!=provider or meta.get('as_of')!=asof or meta.get('status')!='complete': raise ValueError('metadata mismatch or incomplete scan')
        if meta.get('input_sha256')!=hashlib.sha256(source.read_bytes()).hexdigest(): raise ValueError('snapshot hash mismatch')
        if meta['partial'] and not allow_partial: raise ValueError('partial snapshot prohibited')
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    folder=root/provider/asof;folder.mkdir(parents=True,exist_ok=True);db.parent.mkdir(parents=True,exist_ok=True)
    dst=folder/(digest+'.parquet')
    con=duckdb.connect(str(db))
    try:
        con.execute("CREATE TABLE IF NOT EXISTS snapshots(provider VARCHAR, as_of DATE, sha256 VARCHAR, path VARCHAR, row_count BIGINT, PRIMARY KEY(provider,as_of,sha256))")
        con.execute("CREATE TEMP TABLE incoming AS SELECT * FROM read_csv(?, all_varchar=true, header=true)",[str(source)])
        cols={r[0] for r in con.execute("DESCRIBE incoming").fetchall()}
        needed={'ticker','market','quote_date','filing_date','period_end','source'}
        if not needed<=cols: raise ValueError('missing normalized columns')
        count,unique=con.execute("SELECT count(*),count(DISTINCT ticker) FROM incoming").fetchone()
        if not count or count!=unique: raise ValueError('empty/duplicate normalized snapshot')
        if provider!='demo' and con.execute("SELECT count(*) FROM incoming WHERE source LIKE 'SYNTHETIC%'").fetchone()[0]: raise ValueError('synthetic data')
        bad=con.execute("SELECT count(*) FROM incoming WHERE try_cast(quote_date AS DATE) IS NULL OR try_cast(filing_date AS DATE) IS NULL OR try_cast(period_end AS DATE) IS NULL OR try_cast(quote_date AS DATE)>?::DATE OR try_cast(filing_date AS DATE)>?::DATE OR try_cast(period_end AS DATE)>try_cast(filing_date AS DATE)",[asof,asof]).fetchone()[0]
        if bad: raise ValueError('invalid dates')
        if not dst.exists():
            tmp=dst.with_suffix('.tmp.parquet')
            con.execute("COPY incoming TO ? (FORMAT PARQUET, COMPRESSION ZSTD)",[str(tmp)])
            tmp.replace(dst)
        con.execute("INSERT INTO snapshots VALUES (?,?::DATE,?,?,?) ON CONFLICT DO NOTHING",[provider,asof,digest,str(dst.resolve()),count])
        return {'provider':provider,'as_of':asof,'rows':count,'sha256':digest,'parquet':str(dst)}
    finally:con.close()

def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--as-of',required=True);p.add_argument('--provider',required=True);p.add_argument('--db',default='data/research.duckdb');p.add_argument('--root',default='data/parquet');p.add_argument('--allow-partial',action='store_true')
    a=p.parse_args();print(json.dumps(ingest(a.input,a.db,a.root,a.as_of,a.provider,a.allow_partial),ensure_ascii=False))
if __name__=='__main__':main()
