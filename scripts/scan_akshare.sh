#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data
LOCK=data/.akshare-scan.lock
if ! mkdir "$LOCK" 2>/dev/null; then echo "Another scan is running, or stale lock exists: $LOCK" >&2; exit 1; fi
trap 'rmdir "$LOCK"' EXIT
ASOF=$(TZ=Asia/Shanghai date +%F)
python fetch_akshare.py --output data/cn-akshare.csv
python store.py --provider akshare --input data/cn-akshare.csv --as-of "$ASOF"
python funnel.py --input data/cn-akshare.csv --as-of "$ASOF" --output "output/$ASOF" "$@"
