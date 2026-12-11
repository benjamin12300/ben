"""Minimal TradeLocker REST client (raw requests, no secrets ever logged).
Docs: https://public-api.tradelocker.com"""
import base64, json, logging, time
import requests

log = logging.getLogger("tl")

DEMO_BASE = "https://demo.tradelocker.com"
LIVE_BASE = "https://live.tradelocker.com"


class TLFatal(Exception):
    """Do not retry (bad credentials, safety violation)."""


class TLError(Exception):
    pass


def jwt_exp(token):
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except Exception:
        return time.time() + 600


def jwt_claims_safe(token):
    """Non-secret claims for diagnostics (no token text)."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        d = json.loads(base64.urlsafe_b64decode(payload))
        return {k: d[k] for k in d if k in ("brandId", "env", "environment", "exp", "iat", "userId", "aud", "iss")}
    except Exception:
        return {}


class TLClient:
    TIMEOUT = (10, 30)

    def __init__(self, base_url, email, password, server, allowed_base):
        if base_url.rstrip("/") != allowed_base:
            raise TLFatal("base URL %r is not the allowed %r" % (base_url, allowed_base))
        self.base = base_url.rstrip("/") + "/backend-api"
        self._email = email
        self._password = password
        self._server = server
        self.access = None
        self.refresh = None
        self.acc_num = None
        self.account_id = None
        self.s = requests.Session()

    # ---------- auth ----------
    def login(self):
        r = self.s.post(self.base + "/auth/jwt/token",
                        json={"email": self._email, "password": self._password, "server": self._server},
                        timeout=self.TIMEOUT)
        if r.status_code in (400, 401, 403):
            raise TLFatal("login rejected (HTTP %d) - check email/password/server" % r.status_code)
        if r.status_code == 429 or r.status_code >= 500:
            raise TLError("login HTTP %d" % r.status_code)
        r.raise_for_status()
        j = r.json()
        self.access, self.refresh = j["accessToken"], j["refreshToken"]
        log.info("authenticated; token expires in %.0f min", (jwt_exp(self.access) - time.time()) / 60)

    def _refresh(self):
        try:
            r = self.s.post(self.base + "/auth/jwt/refresh", json={"refreshToken": self.refresh}, timeout=self.TIMEOUT)
            if r.ok:
                j = r.json()
                self.access, self.refresh = j["accessToken"], j["refreshToken"]
                log.info("token refreshed")
                return
            log.warning("refresh failed HTTP %d, logging in again", r.status_code)
        except requests.RequestException as e:
            log.warning("refresh error %s, logging in again", type(e).__name__)
        self.login()

    def ensure_token(self):
        if not self.access:
            self.login()
        elif jwt_exp(self.access) - time.time() < 600:
            if self.refresh and jwt_exp(self.refresh) - time.time() > 60:
                self._refresh()
            else:
                self.login()

    # ---------- generic request ----------
    def req(self, method, path, params=None, body=None, acc=True, retries=4, idempotent=True):
        """idempotent=False (placing orders) => never auto-retried after the request was sent."""
        delay = 2.0
        last = None
        for attempt in range(retries + 1):
            self.ensure_token()
            h = {"Authorization": "Bearer " + self.access}
            if acc:
                h["accNum"] = str(self.acc_num)
            try:
                r = self.s.request(method, self.base + path, headers=h, params=params, json=body, timeout=self.TIMEOUT)
            except requests.RequestException as e:
                last = "%s %s" % (type(e).__name__, str(e)[:200])
                if not idempotent:
                    raise TLError("network error on non-retryable %s %s: %s" % (method, path, last))
                log.warning("%s %s network error (%s); retry in %.0fs", method, path, last, delay)
                time.sleep(delay); delay = min(delay * 2, 60)
                continue
            if r.status_code == 401:
                log.warning("401 on %s %s; re-authenticating", method, path)
                self.access = None
                if attempt < retries:
                    continue
            if r.status_code == 429:
                wait = float(r.headers.get("Retry-After") or delay)
                log.warning("rate limited on %s %s; waiting %.0fs", method, path, wait)
                time.sleep(min(max(wait, 1.0), 120)); delay = min(delay * 2, 60)
                continue  # 429 means the request was not processed, safe even for orders
            if r.status_code >= 500:
                last = "HTTP %d %s" % (r.status_code, r.text[:200])
                if not idempotent:
                    raise TLError("server error on non-retryable %s %s: %s" % (method, path, last))
                log.warning("%s %s %s; retry in %.0fs", method, path, last, delay)
                time.sleep(delay); delay = min(delay * 2, 60)
                continue
            if not r.ok:
                raise TLError("%s %s -> HTTP %d %s" % (method, path, r.status_code, r.text[:300]))
            try:
                j = r.json()
            except ValueError:
                raise TLError("%s %s -> non-JSON response" % (method, path))
            if isinstance(j, dict) and j.get("s") == "error":
                raise TLError("%s %s -> error: %s" % (method, path, str(j.get("errmsg", j))[:300]))
            return j
        raise TLError("%s %s failed after retries: %s" % (method, path, last))

    # ---------- endpoints ----------
    def all_accounts(self):
        return self.req("GET", "/auth/jwt/all-accounts", acc=False)["accounts"]

    def config(self):
        return self.req("GET", "/trade/config")["d"]

    def instruments(self):
        return self.req("GET", "/trade/accounts/%s/instruments" % self.account_id)["d"]["instruments"]

    def instrument_details(self, inst_id, info_route):
        return self.req("GET", "/trade/instruments/%s" % inst_id, params={"routeId": info_route, "locale": "en"})["d"]

    def history(self, inst_id, info_route, resolution, frm_ms, to_ms):
        j = self.req("GET", "/trade/history", params={"tradableInstrumentId": inst_id, "routeId": info_route,
                                                     "resolution": resolution, "from": frm_ms, "to": to_ms})
        if j.get("s") == "no_data":
            return []
        return j["d"]["barDetails"]

    def quotes(self, inst_id, info_route):
        return self.req("GET", "/trade/quotes", params={"tradableInstrumentId": inst_id, "routeId": info_route})["d"]

    def positions_raw(self):
        return self.req("GET", "/trade/accounts/%s/positions" % self.account_id)["d"]["positions"]

    def state_raw(self):
        return self.req("GET", "/trade/accounts/%s/state" % self.account_id)["d"]["accountDetailsData"]

    def orders_history_raw(self):
        return self.req("GET", "/trade/accounts/%s/ordersHistory" % self.account_id)["d"]["ordersHistory"]

    def place_market(self, inst_id, trade_route, side, qty, sl, tp, strategy_id):
        body = {"price": 0, "qty": str(qty), "routeId": int(trade_route), "side": side, "validity": "IOC",
                "type": "market", "tradableInstrumentId": int(inst_id),
                "stopLoss": sl, "stopLossType": "absolute", "takeProfit": tp, "takeProfitType": "absolute",
                "strategyId": strategy_id}
        j = self.req("POST", "/trade/accounts/%s/orders" % self.account_id, body=body, idempotent=False, retries=2)
        return j["d"]["orderId"]

    def modify_position(self, pos_id, sl=None, tp=None):
        body = {}
        if sl is not None:
            body["stopLoss"] = sl
        if tp is not None:
            body["takeProfit"] = tp
        return self.req("PATCH", "/trade/positions/%s" % pos_id, body=body)

    def close_position(self, pos_id):
        return self.req("DELETE", "/trade/positions/%s" % pos_id, body={"qty": "0"}, idempotent=False, retries=2)
