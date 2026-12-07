# Investment Research Funnel v0.2-alpha

面向个人投资者的**研究优先级引擎**，不是交易信号、收益预测或自动交易系统。A股、港股为主，美股为辅。通过统一 CSV、数据质量过滤、多策略同行百分位评分与研究队列，发现值得进一步研究的公司。

## 快速开始（Python 3.10+，无需第三方库）
```sh
python3 -m unittest discover -s tests -p 'test_funnel.py' -v
python3 examples/generate_demo.py
python3 funnel.py --input examples/demo.csv --as-of 2026-12-06 --demo --output output
```
合成数据共 36 条，预期 36 合格、12 触发、5 入队。不代表真实公司。

## 免费数据主路径

AKShare（A股）为主，BaoStock / yfinance / SEC EDGAR 为补充，DuckDB + Parquet 本地存储，Tushare 可选。见 [免费数据接入文档](docs/free-data.md) 与 [增量更新机制](docs/incremental-update.md)。

```sh
pip install -r requirements-data.txt
python -m unittest discover -s tests -v
# 交易日北京时间16:00后，先做小样本测试
python fetch_akshare.py --limit 30 --output data/smoke.csv
# 正式运行（本地，使用 config.json 阈值）
bash scripts/scan_akshare.sh
```

## 本机收盘后扫描

在 A 股交易日北京时间 16:00 后执行 `bash scripts/scan_after_close.sh`。需要使用已安装 `requirements-data.txt` 的 Python，可通过 `SCAN_PYTHON` 指定。扫描用带时间戳的当日报价核验收盘日期，补齐历史日线和统一季度口径，结果保存到 `data/after-close/<日期>/rolling-run.json`。失败时同一天重试可复用已完成的取数阶段。非交易日只检查日历。

使用项目技能审查滚动候选并保存初审队列。GitHub 的 Tushare 工作流保留手动入口，本机承担定时扫描。

## 策略
深度价值、优质复利、净现金、冷门优质、周期反转、资产折价、特殊事件、成长拐点。各策略独立门槛、同行百分位等权评分；采用最高符合条件的分数。分数不是预期收益率。银行、证券、保险、REIT 暂需专用模型，低覆盖并不代表隐形冠军。

## 输入契约
运行 examples/generate_demo.py 获取 CSV 列模板。金额均为人民币元（跨币种需要记录原币、汇率与时点），比例为小数。ticker 含交易所，issuer_id 为跨上市地发行人稳定 ID；market CN/HK/US；status normal；governance pass/fail/unknown。quote_date 为行情日期，filing_date 是所用财务数据最晚公告日，period_end 为报告期，source 为可追溯来源。fcf_yield 为（经营现金流-资本支出）/市值；net_cash_ratio 为（可动用现金及等价物-有息债务）/市值。coverage_count 须定义一致。asset_discount 与 event_score 需要独立证据链接（special_evidence）。缺失留空，不填零。事件与资产证据仍须人工核验。

## 配置与输出
config.json 配置市值（A股10亿元、港股5亿元人民币等值、美股7亿元人民币等值）、流动性、同行样本数、最低得分65、队列15家、行业与策略限额、30天冷却。默认阈值未回测。输出 run.json（配置、输入哈希、候选与淘汰记录）、queue.csv、research_queue.md。--history 指定已完成研究的 issuer_id -> YYYY-MM-DD 映射；入队不代表研究完成。

## 深研衔接
[deep-equity-research](https://github.com/TangHuaiZhe/deep-equity-research) 负责后续单公司深度研究。核对最新版本的实际接口后再执行；量化输出是财务预筛。使用 [投资研究初筛工作流](.agents/skills/investment-research-funnel/SKILL.md)，由 Codex 等具备资料检索能力的模型核对最新财务、行业和公司证据，再用 `review_queue.py` 生成深研队列。扫描命令本身不调用模型。

`research_backlog.py` 将已通过证据审查的队列交给个股深研。重复导入同一日期的同一队列时复用已有状态。逐家按原队列顺序领取，开始前检查近期研究记录，交付后登记事实底稿和报告。

```sh
python3 research_backlog.py --db data/research-backlog.sqlite enqueue --queue reviewed_queue.json
python3 research_backlog.py --db data/research-backlog.sqlite claim
python3 research_backlog.py --db data/research-backlog.sqlite list
```

## 路线图
- v0.1：标准化筛选、可审计报告、合成测试。
- v0.2：AKShare 主路径、DuckDB/Parquet、补充数据源、覆盖率验证与真实数据联调。
- v0.3：公告证据、预期差、反证与治理审核。
- v0.4：深研自动衔接及持久化历史。
- v0.5：研究看板；v0.6：含退市、交易成本与样本外验证的历史回测。

现阶段未验证实时数据权限、未进行历史回测；研究候选不等于投资推荐。禁止将密钥、个人持仓和受限行情数据提交到公开仓库。
