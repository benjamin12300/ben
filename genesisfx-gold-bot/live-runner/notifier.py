#!/usr/bin/env python3
"""Trade alert notifier: tails logs/decisions.jsonl and POSTs trade events to the
Grok Bot routine webhook. Read-only with respect to trading. Needs env ALERT_WEBHOOK_SECRET."""
import json, os, time, urllib.request, logging

HERE = os.path.dirname(os.path.abspath(__file__))
LOGDIR = os.path.join(HERE, os.environ.get("NOTIFIER_LOG_SUBDIR", "logs"))
LOG = os.path.join(LOGDIR, "decisions.jsonl")
LABEL = json.loads(os.environ.get("NOTIFIER_LABEL", '{"source": "gold-bot-demo", "account": "YOUR_DEMO_ACCOUNT_ID", "mode": "demo"}'))
URL = os.environ.get("ALERT_WEBHOOK_URL", "")  # your alert webhook URL; keep it private
SECRET = os.environ.get("ALERT_WEBHOOK_SECRET", "")
ALERT_KINDS = {"FILLED", "TRADE_CLOSED", "ORDER_ERROR", "CLOSE_ERROR", "SL_MOVE_ERROR",
               "SLTP_ADJUST_FAILED", "ORDER_NO_POSITION", "STOP_FILE", "DRY_RUN_WOULD_ENTER"}
logging.basicConfig(filename=os.path.join(LOGDIR, "notifier.log"), level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("notifier")
be_alerted = set()

def want(ev):
    k = ev.get("kind")
    if k in ALERT_KINDS:
        return True
    if k == "SL_MOVED" and ev.get("be_done") and ev.get("position_id") not in be_alerted:
        be_alerted.add(ev.get("position_id"))  # alert only the first (breakeven) move per trade
        return True
    return False

def post(ev):
    body = json.dumps({**LABEL, **ev}).encode()
    for attempt in range(5):
        try:
            req = urllib.request.Request(URL, data=body, method="POST", headers={
                "Content-Type": "application/json", "Authorization": "Bearer " + SECRET})
            with urllib.request.urlopen(req, timeout=20) as r:
                log.info("sent %s -> %s", ev.get("kind"), r.status)
                return
        except Exception as e:
            log.warning("post failed (%s), attempt %d", e, attempt + 1)
            time.sleep(5 * (attempt + 1))
    log.error("gave up sending %s", ev.get("kind"))

def main():
    if not SECRET or not URL:
        log.error("ALERT_WEBHOOK_SECRET and ALERT_WEBHOOK_URL must be set"); return 2
    if os.environ.get("NOTIFIER_TEST"):
        post({"kind": "TEST", "note": os.environ["NOTIFIER_TEST"]}); return 0
    # seed breakeven state from history so old moves don't re-alert
    pos = os.path.getsize(LOG) if os.path.exists(LOG) else 0
    if pos:
        with open(LOG) as f:
            for line in f:
                try:
                    ev = json.loads(line)
                    if ev.get("kind") == "SL_MOVED" and ev.get("be_done"):
                        be_alerted.add(ev.get("position_id"))
                except Exception:
                    pass
    log.info("notifier started at offset %d", pos)
    buf = ""
    while not os.path.exists(os.path.join(LOGDIR, "STOP_ALERTS")):
        try:
            size = os.path.getsize(LOG) if os.path.exists(LOG) else 0
            if size < pos:
                pos = 0
            if size > pos:
                with open(LOG) as f:
                    f.seek(pos); buf += f.read(); pos = f.tell()
                *lines, buf = buf.split("\n")
                for line in lines:
                    if not line.strip():
                        continue
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    if want(ev):
                        post(ev)
        except Exception as e:
            log.warning("loop error %s", e)
        time.sleep(3)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
