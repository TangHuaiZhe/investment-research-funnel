import unittest,csv,hashlib,json,sys,subprocess,tempfile
from pathlib import Path
from datetime import date
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from funnel import run,pct,validate
ROOT=Path(__file__).resolve().parents[1]
class Tests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  subprocess.run([sys.executable,str(ROOT/'examples/generate_demo.py')],check=True)
 def setUp(self):
  self.cfg=json.loads((ROOT/'config.json').read_text());self.asof=date(2026,12,6)
  with (ROOT/'examples/demo.csv').open(encoding='utf-8') as f:self.rows=list(csv.DictReader(f))
 def test_demo(self):
  r=run(self.rows,self.cfg,self.asof);self.assertEqual(r['counts'],{'input':36,'valid':36,'signal':12,'selected':5}); self.assertTrue(all(x['research_status']=='needs_governance_verification' for x in r['selected']))
 def test_akshare_partial_snapshots_cannot_enter_formal_ranking(self):
  for source in ('AKShare/Eastmoney', 'AKShare: Eastmoney'):
   with self.subTest(source=source), tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    snapshot = root / 'sample.csv'
    snapshot.write_text(f'ticker,source\nSZ.000333,{source}\n')
    snapshot.with_suffix('.meta.json').write_text(json.dumps({
     'provider': 'akshare', 'status': 'complete', 'partial': True,
     'as_of': str(self.asof), 'input_sha256': hashlib.sha256(snapshot.read_bytes()).hexdigest(),
    }))
    output = root / 'ranking'
    result = subprocess.run([
     sys.executable, str(ROOT / 'funnel.py'), '--input', str(snapshot),
     '--config', str(ROOT / 'config.json'), '--as-of', str(self.asof), '--output', str(output),
    ], capture_output=True, text=True)
    self.assertNotEqual(result.returncode, 0)
    self.assertIn('Incomplete, partial or mismatched AKShare snapshot', result.stderr)
    self.assertFalse(output.exists())

 def test_a_share_market_cap_range(self):
  cases = [
   ('CN', '0', 'size_or_missing'),
   ('CN', '', 'missing_required'),
   ('CN', '800000000', None),
   ('CN', '19999999999', None),
   ('CN', '20000000000', 'size_or_missing'),
   ('CN', '20000000001', 'size_or_missing'),
   ('HK', '499999999', 'size_or_missing'),
   ('HK', '25000000000', None),
   ('US', '699999999', 'size_or_missing'),
   ('US', '25000000000', None),
  ]
  for market, cap, expected in cases:
   with self.subTest(market=market, cap=cap):
    row = dict(self.rows[0], market=market, market_cap_cny=cap)
    self.assertEqual(validate(row, self.cfg, self.asof)[1], expected)

 def test_future(self):
  self.rows[0]['filing_date']='2027-01-01';r=run(self.rows,self.cfg,self.asof);self.assertIn('future_or_invalid_dates',[x['reason'] for x in r['rejected']])
 def test_missing_liquidity(self):
  self.rows[0]['adv20_cny']='';self.assertEqual(run(self.rows,self.cfg,self.asof)['counts']['valid'],35)
 def test_duplicates(self):
  self.rows.append(self.rows[0].copy());self.assertEqual(run(self.rows,self.cfg,self.asof)['counts']['valid'],35)
 def test_cooldown(self):
  r=run(self.rows,self.cfg,self.asof);first=r['selected'][0];rr=run(self.rows,self.cfg,self.asof,{first['issuer_id']:'2026-12-05'});self.assertNotIn(first['issuer_id'],[x['issuer_id'] for x in rr['selected']])
 def test_peer_small(self):self.assertEqual(run(self.rows[:4],self.cfg,self.asof)['counts']['signal'],0)
 def test_percentile(self):self.assertEqual(pct([1,2,3],1,-1),100*2.5/3)
 def test_missing_metric(self):
  for x in self.rows:x['fcf_yield']=''
  self.assertEqual(run(self.rows,self.cfg,self.asof)['counts']['signal'],0)
if __name__=='__main__':unittest.main()
