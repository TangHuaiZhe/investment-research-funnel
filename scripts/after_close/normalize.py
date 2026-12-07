import hashlib, json, sqlite3, sys
from collections import Counter
from datetime import date
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

import akshare as ak
import pandas as pd

from fetch_akshare import Provider, collect_snapshot, day, normalize_tencent_quotes
from incremental import IncrementalCache, atomic_json
from store import ingest

work = Path(sys.argv[2]).resolve()
root = work
cfg = json.loads(Path("config.json").read_text())
asof = date.fromisoformat(sys.argv[1])
year = asof.year - 1 if (asof.month, asof.day) >= (5, 1) else asof.year - 2
period = date(year, 12, 31)
calendar = pd.read_pickle(root / "calendar-.pkl")
sessions = sorted({d for v in calendar["trade_date"] if (d := day(v)) and d <= asof})
assert sessions[-1] == asof
start = sessions[-32]

original = pd.read_pickle(root / "spot-tx-.pkl").set_index("code", drop=False)
verification = pd.read_pickle(work / "dated-quotes.pkl")
listed = set(pd.read_pickle(root / "universe-.pkl").code)
assert set(verification.index) == set(original.index)
assert {s[2:] for s in original.index} == listed
verified = verification[verification.status.str.startswith("verified", na=False)]
assert len(verified) / len(listed) >= 0.99
quotes = normalize_tencent_quotes(original.loc[verified.index]).assign(
    总市值=verified.cap,
    成交额=verified.amount,
    最新价=verified.close,
    市净率=verified.pb,
)
assert len(quotes) == len(verified)
market_codes = {f"{s[2:]}.{s[:2].upper()}" for s in verified.index}


def eligible_financial(frame):
    frame = frame[frame.SECUCODE.isin(market_codes)].copy()
    assert not frame.SECUCODE.duplicated().any()
    notice = pd.to_datetime(frame.NOTICE_DATE, errors="coerce")
    update = pd.to_datetime(frame.UPDATE_DATE, errors="coerce")
    available = notice.where(update.isna() | (notice >= update), update)
    frame = frame.loc[notice.notna() & available.le(pd.Timestamp(asof))].copy()
    frame["AVAILABLE_DATE"] = available.loc[frame.index].dt.date
    return frame


def earnings(year):
    frame = eligible_financial(pd.read_pickle(work / f"earnings-{year}.pkl"))
    return frame.rename(
        columns={
            "SECURITY_CODE": "股票代码",
            "AVAILABLE_DATE": "最新公告日期",
            "PARENT_NETPROFIT": "净利润-净利润",
            "WEIGHTAVG_ROE": "净资产收益率",
            "YSTZ": "营业总收入-同比增长",
            "SJLTZ": "净利润-同比增长",
            "PUBLISHNAME": "所处行业",
        }
    )


earn = {f"{n}1231": earnings(n) for n in (year, year - 1)}
cash = eligible_financial(pd.read_pickle(work / f"cash-{year}.pkl"))
assert cash.REPORT_TYPE.eq("年报").all()
cash = cash.set_index("SECUCODE", drop=False)
stats = Counter()
excluded = Counter()
audited_turnover = []
daily = sqlite3.connect(work / "daily.sqlite")
fetched = {
    row[0]: row[1:] for row in daily.execute("select symbol,bars,error from daily")
}
daily.close()
sectors = original.code.str[2:].map(
    earn[period.strftime("%Y%m%d")].set_index("股票代码")["所处行业"]
)
in_scope = (
    verified.cap.ge(cfg["min_market_cap_cny"]["CN"])
    & verified.amount.gt(0)
    & ~original.name.str.upper().str.contains("ST|退")
    & sectors.notna()
    & ~sectors.fillna("").str.contains("银行|证券|保险|金融|信托")
)
assert set(fetched) == set(original.index[in_scope]), "incomplete daily history batch"

for symbol, (raw_bars, error) in fetched.items():
    bars = json.loads(raw_bars) if raw_bars else []
    if not bars:
        excluded["history_request_empty_or_failed"] += 1
        continue
    if bars[-1][0] == str(asof):
        market_quote = verified.loc[symbol]
        stats["exact_last_close"] += int(bars[-1][1] == market_quote.close)
        audited_turnover.append(abs(bars[-1][2] - market_quote.amount))


class ReplayProvider(Provider):
    def call(self, names, cache_key=None, ttl=0, **kwargs):
        name = names[0]
        stats[name] += 1
        if name == "stock_yjbb_em":
            return earn[kwargs["date"]]
        if name == "stock_cash_flow_sheet_by_report_em":
            s = kwargs["symbol"]
            key = f"{s[2:]}.{s[:2]}"
            if key not in cash.index:
                raise ValueError(
                    "no consolidated cash-flow report available by scan date"
                )
            return cash.loc[[key]]
        if name == "stock_zh_a_hist_tx":
            assert kwargs["adjust"] == ""
            data, error = fetched.get(
                kwargs["symbol"], (None, "history missing from batch")
            )
            if not data:
                raise ValueError(error)
            begin = kwargs["start_date"]
            end = kwargs["end_date"]
            sliced = [
                r for r in json.loads(data) if begin <= r[0].replace("-", "") <= end
            ]
            return pd.DataFrame(sliced, columns=["date", "close", "amount"])
        raise AssertionError(name)


class TencentReplayCache(IncrementalCache):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.history_source = "Tencent"


path = work / f"cn-{asof}.csv"
args = SimpleNamespace(
    cache=work / "replay-cache",
    output=path,
    financial_ttl_days=14,
    force_refresh=False,
    min_universe=3000,
    min_cap=cfg["min_market_cap_cny"]["CN"],
    min_adv=cfg["min_adv20_cny"]["CN"],
    limit=0,
    min_rows=1000,
    max_failure_rate=0.15,
)
meta_location = path.with_suffix(".meta.json")
begin = monotonic()
previous = json.loads(meta_location.read_text()) if meta_location.exists() else {}
if not (
    previous.get("status") == "complete"
    and previous.get("as_of") == str(asof)
    and previous.get("partial") is False
    and path.is_file()
    and previous.get("input_sha256") == hashlib.sha256(path.read_bytes()).hexdigest()
):
    atomic_json({"status": "running", "replay": False, "partial": False}, meta_location)
    with patch("fetch_akshare.IncrementalCache", TencentReplayCache):
        collect_snapshot(
            args,
            ReplayProvider(ak, args.cache, 0),
            asof,
            sessions,
            lambda: (quotes, "Tencent timestamped same-day close"),
        )
meta = json.loads(meta_location.read_text())
meta.update(
    replay=False,
    input_notes="Dated after-close quotes and daily bars; consolidated cash-flow and annual earnings constrained by latest known notice and update dates; not an archive of all historical revisions.",
    listed_universe_count=len(listed),
    timestamped_quote_count=len(verified),
    history_symbols=len(fetched),
    history_exact_close=stats["exact_last_close"],
    history_endpoint_failures=excluded["history_request_empty_or_failed"],
    turnover_audited_count=len(audited_turnover),
    turnover_max_abs_diff_cny=float(max(audited_turnover))
    if audited_turnover
    else None,
    turnover_within_yuan_50_01=sum(int(n <= 50.01) for n in audited_turnover),
    cash_batch_eligible_rows=len(cash),
    earnings_batch_eligible_rows={k: len(v) for k, v in earn.items()},
)
atomic_json(meta, meta_location)
stored = ingest(path, work / "research.duckdb", work / "parquet", str(asof), "akshare")
assert stored["rows"] == meta["normalized_rows"]
print("ingested", stored, "collector seconds", round(monotonic() - begin, 1))
print("failure breakdown", Counter(f["error"] for f in meta["failures"]))
