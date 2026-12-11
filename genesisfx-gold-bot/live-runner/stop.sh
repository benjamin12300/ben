#!/usr/bin/env bash
# Kill switch: stop opening trades and exit cleanly. Open positions are NOT closed (they keep their server-side SL/TP).
cd "$(dirname "$0")"
touch STOP
echo "STOP file created; waiting for runner to exit..."
for _ in $(seq 30); do
  if [ -f supervisor.pid ] && kill -0 "$(cat supervisor.pid)" 2>/dev/null; then sleep 1; else echo "stopped."; rm -f supervisor.pid; exit 0; fi
done
echo "still running after 30s; check logs/runner.log"
