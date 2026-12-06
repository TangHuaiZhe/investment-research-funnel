#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data
LOCK=data/.akshare-scan.lock
if ! mkdir "$LOCK" 2>/dev/null; then echo "Another scan is running, or stale lock exists: $LOCK" >&2; exit 1; fi
trap 'rmdir "$LOCK"' EXIT
ASOF=$(TZ=Asia/Shanghai date +%F)
read -r CAP ADV < <(python -c 'import json; c=json.load(open("config.json")); print(c["min_market_cap_cny"]["CN"],c["min_adv20_cny"]["CN"])')
python fetch_akshare.py --min-cap "$CAP" --min-adv "$ADV" --output data/cn-akshare.csv
python store.py --provider akshare --input data/cn-akshare.csv --as-of "$ASOF"
python funnel.py --input data/cn-akshare.csv --as-of "$ASOF" --output "output/$ASOF" "$@"
