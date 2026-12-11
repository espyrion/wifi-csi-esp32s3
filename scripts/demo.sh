#!/usr/bin/env bash
# Локальный запуск дашборда без плат: синтетическая запись → реплей,
# с 1D-CNN и React-сборкой, если они есть в дереве.
#
#   ./scripts/demo.sh                 # синтетика (создастся при первом запуске)
#   ./scripts/demo.sh path/to.csv 100 # своя запись и её реальная fs
#   PORT=8766 ./scripts/demo.sh       # другой порт
set -euo pipefail
cd "$(dirname "$0")/.."

PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python

CSV=${1:-}
FS=${2:-95}

if [ -z "$CSV" ]; then
  CSV=$(ls data/raw/v1/*_wave.csv 2>/dev/null | head -n 1 || true)
  if [ -z "$CSV" ]; then
    echo "== синтетическая запись =="
    "$PY" src/make_synthetic.py --out data/raw/v1 --records 1 --seconds 20 --fs 95
    CSV=$(ls data/raw/v1/*_wave.csv | head -n 1)
  fi
fi

ARGS=(--replay "$CSV" --fs "$FS" --loop --speed 1 --http-port "${PORT:-8765}")
if [ -f results/cnn_model.pt ]; then
  ARGS+=(--torch results/cnn_model.pt)
else
  echo "! results/cnn_model.pt не найден — дашборд останется в режиме сенсора"
fi
if [ -f web/dist/index.html ]; then
  ARGS+=(--web-dir web/dist)
else
  echo "! web/dist не найден — откроется встроенная страница (cd web && npm ci && npm run build)"
fi

echo "== реплей: $CSV (fs $FS) =="
exec "$PY" src/demo_web.py "${ARGS[@]}"
