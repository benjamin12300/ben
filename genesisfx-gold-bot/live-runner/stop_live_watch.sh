#!/usr/bin/env bash
cd "$(dirname "$0")"; touch STOP_LIVE; echo "STOP_LIVE created"
for _ in $(seq 30); do kill -0 "$(cat supervisor_live.pid 2>/dev/null)" 2>/dev/null && sleep 1 || { rm -f supervisor_live.pid; echo stopped; exit 0; }; done
