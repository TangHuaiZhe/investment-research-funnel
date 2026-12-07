import csv, hashlib, json, sys
from datetime import date
from pathlib import Path
from collections import Counter
from unittest.mock import patch
import pandas as pd
import funnel
from periods import comparable_period, prior_period, quarter_start_cumulative

asof = date.fromisoformat(sys.argv[1])
root = Path(sys.argv[2]).resolve()
source = root / f"cn-{asof}.csv"
base_period = comparable_period(asof)
past_period = prior_period(base_period)
base_fy = past_period.year
old = json.loads((root / "review-input" / "run.json").read_text())
cfg = old["config"]
meta = json.loads(source.with_suffix(".meta.json").read_text())
assert (
    meta["status"] == "complete"
    and not meta["partial"]
    and meta["input_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
)
with source.open() as f:
    base = list(csv.DictReader(f))
symbols = {f"{r['ticker'][3:]}.{r['ticker'][:2]}" for r in base}


def dataset(name):
    frame = pd.read_pickle(root / f"{name}.pkl")
    frame = frame[frame.SECUCODE.isin(symbols)].copy()
    notice = pd.to_datetime(frame.NOTICE_DATE, errors="coerce")
    update = pd.to_datetime(frame.UPDATE_DATE, errors="coerce")
    known = pd.concat([notice, update], axis=1).max(axis=1)
    frame["known"] = known.dt.date
    frame = frame.loc[notice.notna() & known.le(pd.Timestamp(asof))]
    assert not frame.SECUCODE.duplicated().any()
    return frame.set_index("SECUCODE")


names = (
    f"earnings-{base_fy}",
    f"earnings-{past_period}",
    f"earnings-{base_period}",
    f"cash-{base_fy}",
    f"cash-{past_period}",
    f"cash-{base_period}",
)
frames = {name: dataset(name) for name in names}
annual, prior_earnings, latest_earnings, annual_cash, prior_cash, latest_cash = (
    frames.values()
)
prior_quarter_base = quarter_start_cumulative(past_period)
latest_quarter_base = quarter_start_cumulative(base_period)
prior_base_earnings = (
    dataset(f"earnings-{prior_quarter_base}") if prior_quarter_base else None
)
latest_base_earnings = (
    dataset(f"earnings-{latest_quarter_base}") if latest_quarter_base else None
)
for f in (annual_cash, prior_cash, latest_cash):
    assert f.REPORT_TYPE.nunique() == 1, f.REPORT_TYPE.value_counts()


def growth(current, prior):
    return (current - prior) / abs(prior) if prior else None


def value(row, col):
    return funnel.n(row[col])


def rolling(frames, sec, col):
    if not all(sec in f.index for f in frames):
        return None
    annual, previous, current = (value(f.loc[sec], col) for f in frames)
    if None in (annual, previous, current):
        return None
    return annual - previous + current


def trend(sec, col):
    parts = (prior_base_earnings, prior_earnings, latest_base_earnings, latest_earnings)
    if not all(f is None or sec in f.index for f in parts):
        return None, None, None
    a, b, c, d = (value(f.loc[sec], col) if f is not None else 0 for f in parts)
    if None in (a, b, c, d):
        return None, None, None
    return growth(d, b), growth(d - c, b - a), d - c


rows = []
coverage = Counter()
for r in base:
    sec = f"{r['ticker'][3:]}.{r['ticker'][:2]}"
    cap = float(r["market_cap_cny"])
    ttm_net = rolling(
        (annual, prior_earnings, latest_earnings), sec, "PARENT_NETPROFIT"
    )
    ocf = rolling((annual_cash, prior_cash, latest_cash), sec, "NETCASH_OPERATE")
    capex = rolling((annual_cash, prior_cash, latest_cash), sec, "CONSTRUCT_LONG_ASSET")
    p_ytd, p_single, p_single_net = trend(sec, "PARENT_NETPROFIT")
    r_ytd, r_single, _ = trend(sec, "TOTAL_OPERATE_INCOME")
    coverage["ttm_net"] += ttm_net is not None
    coverage["ttm_fcf"] += ocf is not None and capex is not None and capex >= 0
    coverage["quarter_and_ytd"] += None not in (p_ytd, p_single, r_ytd, r_single)
    if sec not in latest_earnings.index:
        continue
    source_rows = [
        f.loc[sec]
        for f in (
            annual,
            prior_base_earnings,
            prior_earnings,
            latest_base_earnings,
            latest_earnings,
            annual_cash,
            prior_cash,
            latest_cash,
        )
        if f is not None and sec in f.index
    ]
    refs = [f["known"] for f in source_rows]
    prior = (
        value(prior_earnings.loc[sec], "SJLTZ") if sec in prior_earnings.index else None
    )
    roe = value(latest_earnings.loc[sec], "WEIGHTAVG_ROE")
    rows.append(
        {
            **r,
            "pe": cap / ttm_net if ttm_net and ttm_net > 0 else None,
            "fcf_yield": (ocf - capex) / cap
            if ocf is not None and capex is not None and capex >= 0
            else None,
            "roe": roe / 100 if roe is not None else None,
            "profit_yoy": p_ytd,
            "revenue_yoy": r_ytd,
            "prior_profit_yoy": prior / 100 if prior is not None else None,
            "quarter_profit_yoy": p_single,
            "quarter_revenue_yoy": r_single,
            "quarter_profit": p_single_net,
            "ttm_net": ttm_net,
            "period_end": str(base_period),
            "filing_date": str(max(refs)),
            "source": "Tencent date-verified close; Eastmoney dated interim and annual consolidated financials; rolling research replay",
        }
    )

assert all(v / len(base) >= 0.95 for v in coverage.values()), coverage


def recovery(r):
    return funnel.below(r, "prior_profit_yoy", 0) and all(
        funnel.positive(r, key)
        for key in (
            "profit_yoy",
            "revenue_yoy",
            "quarter_profit_yoy",
            "quarter_revenue_yoy",
            "quarter_profit",
        )
    )


weights, _, question = funnel.RULES["recovery"]
rules = {
    "deep_value": funnel.RULES["deep_value"],
    "recovery": (weights, recovery, question),
}
with patch.object(funnel, "RULES", rules):
    result = funnel.run(rows, cfg, asof)
digest = hashlib.sha256(
    json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()
).hexdigest()
result.update(
    demo=False,
    input_sha256=digest,
    parent_snapshot_sha256=meta["input_sha256"],
    config=cfg,
)
result["coverage"] = {
    **coverage,
    "original_valid": len(base),
    "quarter_report": len(rows),
}
result["dataset_counts"] = {name: len(frame) for name, frame in frames.items()}
result["report_period"] = str(base_period)
result["sample_by_strategy"] = {}
for strategy in rules:
    ranked = sorted(
        (
            (hit["score"], r)
            for r in result["candidates"]
            for hit in r["hits"]
            if hit["strategy"] == strategy
        ),
        key=lambda x: (-x[0], x[1]["ticker"]),
    )[:10]
    result["sample_by_strategy"][strategy] = [
        {
            "ticker": r["ticker"],
            "name": r["name"],
            "sector": r["sector"],
            "score": score,
        }
        for score, r in ranked
    ]
(root / "rolling-run.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
print("coverage", result["coverage"])
print(
    "counts",
    result["counts"],
    "strategies",
    Counter(r["strategy"] for r in result["candidates"]),
)
for strategy, ranked in result["sample_by_strategy"].items():
    print(strategy, ranked)
