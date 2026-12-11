#!/usr/bin/env bash
# LIVE account (YOUR_LIVE_ACCOUNT_ID), WATCH-ONLY: always --dry-run, never sends orders. Separate logs (logs_live/), STOP_LIVE kill switch.
cd "$(dirname "$0")"
[ -z "$TL_PASSWORD" ] && { echo "TL_PASSWORD not set"; exit 1; }
if [ -f supervisor_live.pid ] && kill -0 "$(cat supervisor_live.pid)" 2>/dev/null; then echo "already running"; exit 0; fi
rm -f STOP_LIVE; mkdir -p logs_live
export LIVE_ENABLED=1 TL_LOG_SUBDIR=logs_live TL_STOP_NAME=STOP_LIVE
nohup ./supervise_live.sh --mode live --config config_live.json --i-confirm-live --dry-run >> logs_live/supervisor.out 2>&1 &
echo $! > supervisor_live.pid
echo "started live WATCH-ONLY, supervisor pid $(cat supervisor_live.pid)"
