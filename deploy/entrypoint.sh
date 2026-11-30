#!/bin/sh
set -e

cd /app
mkdir -p data logs logs/debug data/backtest_reports

case "$1" in
  monitor)
    shift
    # MONITOR_ARGS 来自 .env，例如 --aggressive
    # shellcheck disable=SC2086
    exec python monitor.py ${MONITOR_ARGS} "$@"
    ;;
  api)
    shift
    exec python -m api "$@"
    ;;
  test-telegram)
    exec python -m notifier test
    ;;
  backtest)
    shift
    exec python -m backtest "$@"
    ;;
  analysis)
    shift
    exec python -m analysis "$@"
    ;;
  wipe-trading)
    shift
    exec python scripts/wipe_trading_data.py --yes "$@"
    ;;
  *)
    exec "$@"
    ;;
esac
