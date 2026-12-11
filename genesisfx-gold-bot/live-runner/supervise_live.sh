#!/usr/bin/env bash
# Keeps runner.py alive with backoff. Stops for good on exit 0 (clean/STOP) or 3 (fatal/safety).
cd "$(dirname "$0")"
backoff=15
while true; do
  [ -f STOP_LIVE ] && { echo "$(date -Is) STOP present, supervisor exiting"; exit 0; }
  started=$(date +%s)
  ./venv/bin/python runner.py "$@"
  rc=$?
  echo "$(date -Is) runner exited rc=$rc"
  [ $rc -eq 0 ] && exit 0
  [ $rc -eq 3 ] && { echo "fatal/safety exit, not restarting"; exit 3; }
  [ $(( $(date +%s) - started )) -gt 600 ] && backoff=15
  echo "$(date -Is) restarting in ${backoff}s"
  for _ in $(seq "$backoff"); do [ -f STOP_LIVE ] && exit 0; sleep 1; done
  backoff=$(( backoff * 2 )); [ $backoff -gt 600 ] && backoff=600
done
