from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo
import akshare as ak
from periods import comparable_period, prior_period, quarter_start_cumulative
from pathlib import Path
import re, sys, time
import pandas as pd
import requests

now = datetime.now(ZoneInfo("Asia/Shanghai"))
if now.hour < 16:
    raise SystemExit("Run after the close, at or after 16:00 Asia/Shanghai")
asof = now.date().isoformat()
scratch = Path(sys.argv[2]).resolve()
scratch.mkdir(parents=True, exist_ok=True)
url = "https://datacenter-web.eastmoney.com/api/data/v1/get"
earnings_columns = "SECUCODE,SECURITY_CODE,NOTICE_DATE,UPDATE_DATE,REPORTDATE,PARENT_NETPROFIT,WEIGHTAVG_ROE,YSTZ,SJLTZ,PUBLISHNAME"
cash_columns = "SECUCODE,SECURITY_CODE,NOTICE_DATE,UPDATE_DATE,REPORT_DATE,REPORT_TYPE,NETCASH_OPERATE,CONSTRUCT_LONG_ASSET"


def financial(label, report, date_col, period, columns):
    results = []
    with requests.Session() as client:
        params = dict(
            reportName=report,
            columns=columns,
            pageSize=500,
            pageNumber=1,
            filter=f"({date_col}='{period}')",
            sortColumns="SECUCODE",
            sortTypes="1",
        )

        def page(i):
            for attempt in range(3):
                try:
                    result = client.get(
                        url, params={**params, "pageNumber": i}, timeout=15
                    )
                    result.raise_for_status()
                    payload = result.json()
                    if payload.get("success") is not True or not payload.get("result"):
                        raise ValueError(str(payload.get("message")))
                    return payload["result"]
                except (requests.RequestException, ValueError):
                    if attempt == 2:
                        raise
                    time.sleep(1 + attempt)

        first = page(1)
        results.extend(first["data"])
        for i in range(2, first["pages"] + 1):
            part = page(i)
            if part["count"] != first["count"]:
                raise RuntimeError("count changed during pagination")
            results.extend(part["data"])
    if len(results) != first["count"]:
        raise RuntimeError("incomplete financial result")
    frame = pd.DataFrame(results)
    if not pd.to_datetime(frame[date_col]).dt.strftime("%Y-%m-%d").eq(period).all():
        raise RuntimeError("wrong fiscal period")
    frame.to_pickle(scratch / f"{label}.pkl")
    print(
        label,
        frame.shape,
        "duplicates",
        int(frame.SECUCODE.duplicated().sum()),
        flush=True,
    )


def dated_quotes():
    def chunk(symbols):
        for attempt in range(3):
            try:
                response = requests.get(
                    "https://qt.gtimg.cn/q=" + ",".join(symbols), timeout=12
                )
                response.raise_for_status()
                return {
                    key: value.split("~")
                    for key, value in re.findall(
                        r'v_([a-z0-9]+)="([^"]*)"', response.content.decode("gb18030")
                    )
                }
            except (requests.RequestException, ValueError):
                if attempt == 2:
                    raise
                time.sleep(1 + attempt)

    quotes = pd.read_pickle(scratch / "spot-tx-.pkl").set_index("code", drop=False)
    symbols = list(quotes.index)
    batches = [symbols[i : i + 50] for i in range(0, len(symbols), 50)]
    raw = {}
    with ThreadPoolExecutor(4) as pool:
        for out in pool.map(chunk, batches):
            raw.update(out)
    rows = []
    for symbol, row in quotes.iterrows():
        fields = raw.get(symbol, [])
        result = dict(
            symbol=symbol, status="missing or malformed ticker quote", timestamp=None
        )
        try:
            ticker = fields[2]
            stamp = fields[30]
            result["timestamp"] = stamp
            datetime.strptime(stamp, "%Y%m%d%H%M%S")
            if ticker != symbol[2:]:
                raise ValueError("ticker mismatch")
            if stamp[:8] != asof.replace("-", "") or stamp[8:] < "150000":
                result["status"] = "missing dated close"
            else:
                revised = (
                    float(fields[3]) != float(row.zxj)
                    or float(fields[45]) != float(row.zsz)
                    or float(fields[46]) != float(row.pn)
                )
                result.update(
                    status="verified with revisions" if revised else "verified",
                    close=float(fields[3]),
                    cap=float(fields[45]) * 100_000_000,
                    pb=float(fields[46]),
                    amount=float(fields[35].split("/")[-1]),
                )
        except (IndexError, ValueError, TypeError):
            pass
        rows.append(result)
    frame = pd.DataFrame(rows).set_index("symbol")
    frame.to_pickle(scratch / "dated-quotes.pkl")
    print("dated quotes", len(raw), frame.status.value_counts().to_dict(), flush=True)


if sys.argv[1] == "market":
    calendar = ak.calendar_trade_date_hist_sina()
    if now.date() not in set(calendar.trade_date):
        raise SystemExit(3)
    calendar.to_pickle(scratch / "calendar-.pkl")
    with ThreadPoolExecutor(2) as pool:
        listed = pool.submit(ak.stock_info_a_code_name)
        market = pool.submit(ak.stock_zh_a_spot_tx)
        listed.result().to_pickle(scratch / "universe-.pkl")
        market.result().to_pickle(scratch / "spot-tx-.pkl")
    dated_quotes()
else:
    year = now.year - 1 if (now.month, now.day) >= (5, 1) else now.year - 2
    earnings_columns += ",TOTAL_OPERATE_INCOME"
    with ThreadPoolExecutor(4) as pool:
        jobs = [
            pool.submit(
                financial,
                f"cash-{year}",
                "RPT_F10_FINANCE_GCASHFLOW",
                "REPORT_DATE",
                f"{year}-12-31",
                cash_columns,
            ),
            pool.submit(
                financial,
                f"earnings-{year}",
                "RPT_LICO_FN_CPD",
                "REPORTDATE",
                f"{year}-12-31",
                earnings_columns,
            ),
            pool.submit(
                financial,
                f"earnings-{year - 1}",
                "RPT_LICO_FN_CPD",
                "REPORTDATE",
                f"{year - 1}-12-31",
                earnings_columns,
            ),
        ]
        base = comparable_period(now.date())
        previous = prior_period(base)
        for period in [base, previous]:
            jobs.append(
                pool.submit(
                    financial,
                    f"earnings-{period}",
                    "RPT_LICO_FN_CPD",
                    "REPORTDATE",
                    str(period),
                    earnings_columns,
                )
            )
            jobs.append(
                pool.submit(
                    financial,
                    f"cash-{period}",
                    "RPT_F10_FINANCE_GCASHFLOW",
                    "REPORT_DATE",
                    str(period),
                    cash_columns,
                )
            )
            earlier = quarter_start_cumulative(period)
            if earlier:
                jobs.append(
                    pool.submit(
                        financial,
                        f"earnings-{earlier}",
                        "RPT_LICO_FN_CPD",
                        "REPORTDATE",
                        str(earlier),
                        earnings_columns,
                    )
                )
        for job in jobs:
            job.result()
