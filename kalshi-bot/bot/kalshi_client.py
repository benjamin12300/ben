"""Minimal Kalshi Trade API v2 client (REST, `requests`).

Docs: https://docs.kalshi.com  (API v3.38 spec, checked 2026-11-27)
Endpoints used:
  public  GET  /markets                      (min_close_ts/max_close_ts/mve_filter, cursor paging)
  public  GET  /markets/{ticker}/orderbook   (orderbook_fp: yes_dollars / no_dollars = resting BIDS)
  public  GET  /markets/{ticker}
  public  GET  /series/{series_ticker}       (category, fee_type, fee_multiplier)
  public  GET  /events/{event_ticker}        (fallback to find series_ticker)
  auth    GET  /portfolio/balance            (balance, portfolio_value in cents)
  auth    GET  /portfolio/positions          (market_positions[].position_fp signed: + YES / - NO)
  auth    POST /portfolio/events/orders      (Create Order V2: side bid=buy YES, ask=sell YES == buy NO,
                                              price always quoted on the YES leg, fixed-point strings)
Auth: headers KALSHI-ACCESS-KEY / KALSHI-ACCESS-TIMESTAMP (ms) / KALSHI-ACCESS-SIGNATURE =
base64(sign(timestamp + METHOD + path_without_query)), RSA-PSS-SHA256 (salt=digest len) or Ed25519.
"""
from __future__ import annotations

import base64
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlparse

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

log = logging.getLogger("kalshi.client")

# Shared hosts (documented as "also supported"). The docs' recommended external-api.* hosts are the
# fallback: from some networks external-api.kalshi.com answers 403 ip_blocked (seen 2026-11-27).
BASE_URLS = {
    "demo": "https://demo-api.kalshi.co/trade-api/v2",
    "prod": "https://api.elections.kalshi.com/trade-api/v2",
}
ALT_BASE_URLS = {
    "demo": "https://external-api.demo.kalshi.co/trade-api/v2",
    "prod": "https://external-api.kalshi.com/trade-api/v2",
}


class KalshiError(RuntimeError):
    pass


class LiveNotAllowed(KalshiError):
    pass


class MissingCredentials(KalshiError):
    pass


def resolve_env(env: Optional[str] = None) -> str:
    env = (env or os.environ.get("KALSHI_ENV") or "demo").strip().lower()
    if env in ("live", "production"):
        env = "prod"
    if env not in BASE_URLS:
        raise KalshiError(f"KALSHI_ENV must be 'demo' or 'prod', got {env!r}")
    return env


def load_private_key(pem: bytes):
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, (rsa.RSAPrivateKey, Ed25519PrivateKey)):
        raise KalshiError("Kalshi private key must be RSA or Ed25519")
    return key


def sign_message(private_key, message: str) -> str:
    data = message.encode("utf-8")
    if isinstance(private_key, Ed25519PrivateKey):
        sig = private_key.sign(data)
    else:
        sig = private_key.sign(
            data,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
    return base64.b64encode(sig).decode("ascii")


def auth_headers(key_id: str, private_key, method: str, url_or_path: str, ts_ms: Optional[int] = None) -> dict:
    """Signed headers. Signs timestamp + METHOD + full path from root WITHOUT query string."""
    path = urlparse(url_or_path).path if "://" in url_or_path else url_or_path.split("?")[0]
    ts = str(ts_ms if ts_ms is not None else int(time.time() * 1000))
    return {
        "KALSHI-ACCESS-KEY": key_id,
        "KALSHI-ACCESS-TIMESTAMP": ts,
        "KALSHI-ACCESS-SIGNATURE": sign_message(private_key, ts + method.upper() + path),
    }


@dataclass
class Credentials:
    key_id: str
    private_key: Any = field(repr=False)

    def __repr__(self) -> str:  # never leak secrets in logs/tracebacks
        return f"Credentials(key_id=***{self.key_id[-4:]})"

    @classmethod
    def from_env(cls) -> "Credentials":
        key_id = (os.environ.get("KALSHI_API_KEY_ID") or "").strip()
        path = (os.environ.get("KALSHI_PRIVATE_KEY_PATH") or "").strip()
        inline = os.environ.get("KALSHI_PRIVATE_KEY") or ""
        if not key_id or not (path or inline.strip()):
            raise MissingCredentials(
                "Set KALSHI_API_KEY_ID and KALSHI_PRIVATE_KEY_PATH (or KALSHI_PRIVATE_KEY) in the environment/.env")
        if path:
            with open(os.path.expanduser(path), "rb") as f:
                pem = f.read()
        else:
            pem = inline.replace("\\n", "\n").encode()
        try:
            key = load_private_key(pem)
        except (ValueError, TypeError) as e:
            raise KalshiError(f"Could not parse the Kalshi private key ({type(e).__name__})") from None
        return cls(key_id=key_id, private_key=key)


def fnum(v, default: float = 0.0) -> float:
    """Parse Kalshi fixed-point strings ("0.9300", "12.00") safely."""
    if v is None or v == "":
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


class KalshiClient:
    def __init__(self, env: Optional[str] = None, creds: Optional[Credentials] = None,
                 allow_live: bool = False, base_url: Optional[str] = None, timeout: float = 15.0,
                 session: Optional[requests.Session] = None):
        self.env = resolve_env(env)
        if self.env == "prod" and not allow_live:
            raise LiveNotAllowed("KALSHI_ENV=prod (real money) requires --allow-live")
        explicit = base_url or os.environ.get("KALSHI_BASE_URL")
        self.base_url = (explicit or BASE_URLS[self.env]).rstrip("/")
        self._fallback = None if explicit else ALT_BASE_URLS[self.env]
        self.creds = creds
        self.timeout = timeout
        self.s = session or requests.Session()
        self.s.headers.update({"Accept": "application/json", "User-Agent": "kalshi-favorites-bot/1.0"})
        self._series_cache: dict[str, dict] = {}

    # ---------------- transport ----------------
    def _request(self, method: str, path: str, *, params=None, json_body=None, auth: bool = False) -> dict:
        url = self.base_url + path
        for attempt in range(4):
            headers = {}
            if auth:
                if not self.creds:
                    raise MissingCredentials("This call needs API credentials (KALSHI_API_KEY_ID / private key)")
                headers = auth_headers(self.creds.key_id, self.creds.private_key, method, url)
            if json_body is not None:
                headers["Content-Type"] = "application/json"
            try:
                r = self.s.request(method, url, params=params, json=json_body, headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                if attempt == 3:
                    raise KalshiError(f"{method} {path}: network error {type(e).__name__}") from None
                time.sleep(1.5 * (attempt + 1))
                continue
            # retry rate-limit / transient server errors; never blindly retry an order POST on 5xx
            retryable = r.status_code == 429 or (r.status_code >= 500 and method == "GET")
            if retryable and attempt < 3:
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code == 403 and "ip_blocked" in r.text and self._fallback:
                log.warning("%s is IP-blocked from here; switching to %s", self.base_url, self._fallback)
                self.base_url, self._fallback = self._fallback, None
                url = self.base_url + path
                continue
            if r.status_code >= 400:
                raise KalshiError(f"{method} {path} -> HTTP {r.status_code}: {r.text[:300]}")
            return r.json() if r.content else {}
        raise KalshiError(f"{method} {path}: retries exhausted")

    # ---------------- public market data ----------------
    def list_markets_closing(self, min_close_ts: int, max_close_ts: int, exclude_mve: bool = True,
                             page_limit: int = 1000, max_pages: int = 20) -> list[dict]:
        out, cursor = [], None
        for _ in range(max_pages):
            params = {"min_close_ts": min_close_ts, "max_close_ts": max_close_ts, "limit": page_limit}
            if exclude_mve:
                params["mve_filter"] = "exclude"
            if cursor:
                params["cursor"] = cursor
            d = self._request("GET", "/markets", params=params)
            out.extend(d.get("markets") or [])
            cursor = d.get("cursor")
            if not cursor or not d.get("markets"):
                break
        return out

    def get_market(self, ticker: str) -> dict:
        return self._request("GET", f"/markets/{ticker}").get("market", {})

    def get_orderbook(self, ticker: str) -> dict:
        return self._request("GET", f"/markets/{ticker}/orderbook").get("orderbook_fp", {})

    def get_series_for_event(self, event_ticker: str) -> dict:
        """Series info (category, fee_type, fee_multiplier), cached. Series ticker is the event prefix
        in practice; falls back to GET /events/{event} when that guess fails."""
        guess = event_ticker.split("-")[0]
        if guess in self._series_cache:
            return self._series_cache[guess]
        series: dict = {}
        try:
            series = self._request("GET", f"/series/{guess}").get("series", {})
        except KalshiError:
            try:
                ev = self._request("GET", f"/events/{event_ticker}").get("event", {})
                st = ev.get("series_ticker")
                series = self._request("GET", f"/series/{st}").get("series", {}) if st else {}
                series.setdefault("category", ev.get("category"))
            except KalshiError as e:
                log.warning("series lookup failed for %s: %s", event_ticker, e)
        self._series_cache[guess] = series
        return series

    # ---------------- authenticated ----------------
    def get_balance(self) -> dict:
        d = self._request("GET", "/portfolio/balance", auth=True)
        return {"balance": fnum(d.get("balance_dollars"), d.get("balance", 0) / 100.0),
                "portfolio_value": d.get("portfolio_value", 0) / 100.0}

    def get_positions(self) -> tuple[list[dict], set[str]]:
        """Returns (open market positions, event tickers with open exposure)."""
        mkts, events, cursor = [], set(), None
        for _ in range(20):
            params = {"limit": 1000, "count_filter": "position"}
            if cursor:
                params["cursor"] = cursor
            d = self._request("GET", "/portfolio/positions", params=params, auth=True)
            mkts.extend(d.get("market_positions") or [])
            for ep in d.get("event_positions") or []:
                if abs(fnum(ep.get("event_exposure_dollars"))) > 0 or abs(fnum(ep.get("total_cost_shares_fp"))) > 0:
                    events.add(ep.get("event_ticker"))
            cursor = d.get("cursor")
            if not cursor:
                break
        return [p for p in mkts if abs(fnum(p.get("position_fp"))) > 0], events

    def create_order(self, ticker: str, outcome: str, count: int, price: float,
                     time_in_force: str = "immediate_or_cancel", client_order_id: Optional[str] = None) -> dict:
        """Buy `count` contracts of `outcome` ('yes'|'no') with a limit at `price` = that outcome's price.
        V2 quotes everything on the YES leg: buy NO at p  ==  side=ask (sell YES) at 1-p."""
        body = build_order_body(ticker, outcome, count, price, time_in_force, client_order_id)
        return self._request("POST", "/portfolio/events/orders", json_body=body, auth=True)


def build_order_body(ticker: str, outcome: str, count: int, price: float,
                     time_in_force: str = "immediate_or_cancel", client_order_id: Optional[str] = None) -> dict:
    outcome = outcome.lower()
    if outcome not in ("yes", "no"):
        raise ValueError("outcome must be yes/no")
    if count < 1 or not (0 < price < 1):
        raise ValueError("bad count/price")
    yes_price = price if outcome == "yes" else 1.0 - price
    return {
        "ticker": ticker,
        "side": "bid" if outcome == "yes" else "ask",
        "count": str(int(count)),
        "price": f"{round(yes_price, 4):.4f}",
        "time_in_force": time_in_force,
        "self_trade_prevention_type": "taker_at_cross",
        "post_only": False,
        "reduce_only": False,
        "client_order_id": client_order_id or f"fav-{uuid.uuid4()}",
    }
