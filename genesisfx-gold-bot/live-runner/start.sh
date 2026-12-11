#!/usr/bin/env bash
# Starts the Adaptive AI Gold bot on the TradeLocker DEMO account (only). Needs TL_EMAIL and TL_PASSWORD in env.
cd "$(dirname "$0")"
for a in "$@"; do case "$a" in --mode*|--config*|--i-confirm-live|live) echo "start.sh is demo-only; refusing '$a'"; exit 1;; esac; done
if [ -z "$TL_EMAIL" ]; then echo "TL_EMAIL not set"; exit 1; fi
[ -z "$TL_PASSWORD" ] && { echo "TL_PASSWORD not set"; exit 1; }
if [ -f supervisor.pid ] && kill -0 "$(cat supervisor.pid)" 2>/dev/null; then echo "already running (supervisor pid $(cat supervisor.pid))"; exit 0; fi
rm -f STOP
mkdir -p logs
nohup ./supervise.sh --mode demo --config config_demo.json "$@" >> logs/supervisor.out 2>&1 &
echo $! > supervisor.pid
echo "started demo bot, supervisor pid $(cat supervisor.pid); logs in $(pwd)/logs, status in $(pwd)/status.json"
