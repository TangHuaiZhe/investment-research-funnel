# A 股数据接入与自动化

## 本地运行（需要 Tushare token）
```sh
python3 -m venv .venv
source .venv/bin/activate
pip install tushare
# 在终端环境中安全设置 TUSHARE_TOKEN，勿提交到 Git
python fetch_tushare.py --output data/cn.csv
python funnel.py --input data/cn.csv --as-of "$(TZ=Asia/Shanghai date +%F)" --output output
```

使用 daily_basic、daily、stock_basic、fina_indicator_vip、cashflow_vip、trade_cal；批量 VIP 接口需要账户权限。参考 [Tushare 官方文档](https://tushare.pro/document/2)。适配器当前以年报现金流计算 FCF 收益率，以 TTM PE 为估值字段；不是历史时点数据集。低覆盖、重复行情或缺失 token 会报错，不生成伪造结果。净现金、覆盖数、事件及资产折价字段暂未接入。接口权限、分页及数据口径仍须真实联调。

## GitHub Actions

普通 CI 使用合成数据，无需密钥。真实扫描默认不启用。若有合法数据使用权限，在 Settings → Secrets and variables → Actions 中配置：

- Secret: TUSHARE_TOKEN
- Variable: ENABLE_CN_SCAN=true
- Variable: PUBLISH_CN_REPORT=true（可选，仅在数据许可允许公开衍生报告时开启）

工作日北京时间18:30触发，节假日可能重复扫描，GitHub 可能延迟。先通过 workflow_dispatch 手动验证。默认不上传真实候选或原始数据。公开仓库中的 CI 日志和可下载 artifact 应视为可公开内容。禁止把个人持仓或凭据放进仓库。未实现历史队列持久化、港美股适配器、自动深研或回测。
