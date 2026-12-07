import concurrent.futures as cf
from datetime import date
from pathlib import Path
from collections import Counter
import json, sqlite3, threading, time, sys
import pandas as pd
import requests

scratch = Path(sys.argv[2]).resolve()
root = scratch
scratch.mkdir(exist_ok=True)
day = sys.argv[1]
asof = date.fromisoformat(day)
year = asof.year - 1 if (asof.month, asof.day) >= (5, 1) else asof.year - 2
calendar = pd.read_pickle(root / "calendar-.pkl").trade_date
start = sorted(d.isoformat() for d in calendar if d <= date.fromisoformat(day))[-32]
raw = pd.read_pickle(root / "spot-tx-.pkl")
annual = pd.read_pickle(root / f"earnings-{year}.pkl").set_index("SECURITY_CODE")
annual = annual.loc[~annual.index.duplicated()]
verified = pd.read_pickle(root / "dated-quotes.pkl").reindex(raw.code)
caps = verified.cap.set_axis(raw.index)
amounts = verified.amount.set_axis(raw.index)
assert (
    len(verified[verified.status.str.startswith("verified", na=False)]) / len(raw)
    >= 0.99
)
normal = ~raw.name.str.upper().str.contains("ST|退")
config = json.loads(Path("config.json").read_text())
rows = raw[caps.ge(config["min_market_cap_cny"]["CN"]) & amounts.gt(0) & normal].copy()
sectors = rows.code.str[2:].map(annual["PUBLISHNAME"])
cohort = (
    rows[sectors.notna() & ~sectors.fillna("").str.contains("银行|证券|保险|金融|信托")]
    .code.sort_values()
    .tolist()
)
local = threading.local()
pace = threading.Lock()
next_request = 0.0


def acquire():
    global next_request
    with pace:
        target = max(time.monotonic(), next_request)
        next_request = target + 0.075
    time.sleep(max(0, target - time.monotonic()))


def retrieve(symbol):
    if not hasattr(local, "session"):
        local.session = requests.Session()
    for attempt in range(3):
        acquire()
        try:
            response = local.session.get(
                "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get",
                params={"param": f"{symbol},day,{start},{day},40,"},
                timeout=(5, 12),
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("code") != 0:
                raise RuntimeError(
                    f"data code {payload.get('code')}: {payload.get('msg')}"
                )
            block = payload["data"][symbol]
            if "day" not in block:
                return symbol, None, "no unadjusted daily bars"
            bars = [
                [r[0], float(r[2]), round(float(r[8]) * 10_000, 2)]
                for r in block["day"]
                if start <= r[0] <= day
            ]
            return symbol, bars, None
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            IndexError,
            RuntimeError,
        ) as exc:
            message = f"{type(exc).__name__}: {str(exc)[:150]}"
            if attempt < 2:
                time.sleep([1, 3][attempt])
    return symbol, None, message


db = sqlite3.connect(scratch / "daily.sqlite")
db.execute(
    "create table if not exists daily (symbol text primary key, bars text, error text)"
)
done = {
    row[0]
    for row in db.execute(
        "select symbol from daily where bars is not null or error = ?",
        ("no unadjusted daily bars",),
    )
}
targets = [s for s in cohort if s not in done]
errors = Counter()
started = time.monotonic()
print(
    "history cohort",
    len(cohort),
    "already cached",
    len(cohort) - len(targets),
    "start",
    start,
    flush=True,
)
with cf.ThreadPoolExecutor(max_workers=8) as pool:
    for i, (symbol, bars, error) in enumerate(pool.map(retrieve, targets), 1):
        db.execute(
            "insert or replace into daily values(?,?,?)",
            (symbol, json.dumps(bars) if bars is not None else None, error),
        )
        if error:
            errors[error] += 1
        if i % 100 == 0 or i == len(targets):
            db.commit()
            print(
                i,
                "/",
                len(targets),
                "elapsed",
                round(time.monotonic() - started, 1),
                "errors",
                sum(errors.values()),
                flush=True,
            )
db.commit()
print("error breakdown", errors, flush=True)
