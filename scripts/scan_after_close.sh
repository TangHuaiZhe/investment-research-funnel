#!/usr/bin/env bash
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
script_dir="$repo/scripts/after_close"
python="${SCAN_PYTHON:-python3}"
output_root="${SCAN_ROOT:-$repo/data/after-close}"
mkdir -p "$output_root"
output_root=$(cd "$output_root" && pwd)
asof=$(TZ=Asia/Shanghai date +%F)
day_dir="$output_root/$asof"
mkdir -p "$day_dir"

lock="$day_dir/.lock"
if ! mkdir "$lock" 2>/dev/null; then
  echo "Scan already running or stale lock: $lock" >&2
  exit 1
fi
trap 'rmdir "$lock"' EXIT
cd "$repo"
export PYTHONPATH="$PWD"
if [[ ! -f "$day_dir/rolling.complete" || ! -s "$day_dir/rolling-run.json" ]]; then
  if [[ ! -f "$day_dir/market.complete" ]]; then
    "$python" "$script_dir/inputs.py" market "$day_dir" > "$day_dir/market.log" 2>&1 || {
      status=$?
      if [[ $status == 3 ]]; then
        echo "$asof: non-trading day"
        exit 0
      fi
      tail -20 "$day_dir/market.log" >&2
      exit "$status"
    }
    touch "$day_dir/market.complete"
  fi
  if [[ ! -f "$day_dir/financial.complete" ]]; then
    "$python" "$script_dir/inputs.py" financial "$day_dir" > "$day_dir/financial.log" 2>&1
    touch "$day_dir/financial.complete"
  fi
  if [[ ! -f "$day_dir/history.complete" ]]; then
    "$python" -u "$script_dir/history.py" "$asof" "$day_dir" > "$day_dir/history.log" 2>&1
    touch "$day_dir/history.complete"
  fi
  "$python" "$script_dir/normalize.py" "$asof" "$day_dir" > "$day_dir/normalize.log" 2>&1
  "$python" funnel.py --input "$day_dir/cn-$asof.csv" --as-of "$asof" --output "$day_dir/review-input"
  "$python" "$script_dir/rolling.py" "$asof" "$day_dir" > "$day_dir/rolling.log" 2>&1
  touch "$day_dir/rolling.complete"
fi
echo "$day_dir/rolling-run.json"
