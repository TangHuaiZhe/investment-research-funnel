# 免费数据源接入 v0.2-alpha

AKShare 为主，BaoStock / yfinance / SEC EDGAR 为补充，DuckDB + Parquet 本地存储，Tushare 保留可选。当前仅 A 股 AKShare 适配器生成可进入筛选的标准化数据；补充源保存原始数据，不代表港美股已统一财务口径。

## 安装（推荐本地 Mac，Python 3.11）
```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-data.txt
python -m unittest discover -s tests -v
```

交易日北京时间16:00后，先小样本连通性验证：
```sh
python fetch_akshare.py --limit 30 --output data/smoke.csv
```
小样本不用于全市场排序。成功后全量（首次每只股票历史行情和年报现金流请求较多，可能需要分次执行；缓存复用，默认限速；见 [增量更新机制](incremental-update.md)）：
```sh
python fetch_akshare.py --output data/cn-akshare.csv
ASOF=$(TZ=Asia/Shanghai date +%F)
python store.py --provider akshare --input data/cn-akshare.csv --as-of "$ASOF"
python funnel.py --input data/cn-akshare.csv --as-of "$ASOF" --output output
```

每次仅在采集成功后运行后续命令（自动化请使用 && 或 set -e）。采集后检查同名 .meta.json 的覆盖率和失败列表。适配器拒绝非交易日、盘中运行、行情与收盘价不一致、缺少公告日期、严重覆盖不足。净现金、ROIC、分析师覆盖率、事件、隐藏资产仍留空，当前只可能激活深度价值及周期反转策略；不使用猜测填补。PE 使用年度归母净利润口径（非 TTM，仍须核对字段语义），PB 来自现时行情，最近20个交易所交易日均须有完整有效日线，停牌或缺口证券排除，数据不适用于历史回测。财务披露和治理需原始公告复核。日期与接口格式需实际联调，代码对新旧历史行情函数名提供兼容。

## 补充来源（原始数据）
```sh
python fetch_supplementary.py baostock sh.600519 --start 2025-01-01
python fetch_supplementary.py yfinance 0700.HK --start 2025-01-01
python fetch_supplementary.py yfinance AAPL --start 2025-01-01
# 设置 SEC_USER_AGENT 为应用名和联系邮箱（本地环境变量）
python fetch_supplementary.py sec 320193
```
BaoStock 日线不复权；yfinance end 为不含结束日；SEC 保存 XBRL 公司事实 JSON。港美股尚缺统一财务项目、交易所标识、币种汇率与财报可用时点校验。

## 数据库存储
data/research.duckdb 的 snapshots 表记录来源、日期、内容哈希、Parquet 路径和行数。相同内容幂等入库，按 provider/as_of 分区保留版本；Parquet 保存原始标准化 CSV 字段为字符串，分析时显式转换。后续建设类型化事实表、财务与行情增量、复权、退市历史与 PIT。data/ 已被 gitignore 忽略。不上传原始数据及受限衍生数据。

## 来源
- https://github.com/akfamily/akshare
- https://www.baostock.com/
- https://github.com/ranaroussi/yfinance
- https://www.sec.gov/search-filings/edgar-application-programming-interfaces
- https://duckdb.org/

目前未验证上游接口实际可达性，未进行真实全市场扫描；新增 CI 仅测试离线函数和存储。不要把筛选输出当投资推荐。遵循数据源许可、访问频率限制及个人使用条款。
