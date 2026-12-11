"""Thin client for the TradeLocker public REST API.

Docs: https://public-api.tradelocker.com/  (OpenAPI "Trading API" v2.11.0)
Base URLs: https://demo.tradelocker.com/backend-api  |  https://live.tradelocker.com/backend-api

Endpoints used (all verified against the docs above):
  POST /auth/jwt/token                                   {email,password,server} -> accessToken/refreshToken
  GET  /auth/jwt/all-accounts                            -> accounts[{id,accNum,currency,...}]
  GET  /trade/config                                     -> column layouts (accountDetailsConfig, positionsConfig)
  GET  /trade/accounts/{accountId}/instruments           -> instruments[{tradableInstrumentId,name,routes[{id,type}]}]
  GET  /trade/instruments/{tradableInstrumentId}?routeId -> lotSize, lotStep, minLot, maxLot, tickSize, quotingCurrency
  GET  /trade/accounts/{accountId}/state                 -> accountDetailsData[] (columns from config)
  GET  /trade/accounts/{accountId}/positions             -> positions[][] (columns from config)
  GET  /trade/quotes?routeId=INFO&tradableInstrumentId   -> {ap,bp,...}
  GET  /trade/history                                    -> d.barDetails[{t,o,h,l,c,v}]  (max 20,000 bars/request)
  POST /trade/accounts/{accountId}/orders                -> d.orderId   (market order with absolute SL/TP)
Every /trade/* call carries headers `Authorization: Bearer <accessToken>` and `accNum`.

Credentials come ONLY from environment variables and are never logged.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Optional

import pandas as pd
import requests

from .sizing import InstrumentSpec

log = logging.getLogger("tlbot.client")

BASE_URLS = {
    "demo": "https://demo.tradelocker.com/backend-api",
    "live": "https://live.tradelocker.com/backend-api",
}


class TradeLockerError(RuntimeError):
    pass


class LiveNotAllowed(TradeLockerError):
    pass


@dataclass(frozen=True)
class Credentials:
    email: str
    password: str = ""
    server: str = ""
    env: str = "demo"
    account_id: Optional[str] = None
    acc_num: Optional[str] = None
    developer_api_key: Optional[str] = None

    def __repr__(self) -> str:  # never leak secrets via repr/log
        return f"Credentials(email=<redacted>, server={self.server!r}, env={self.env!r})"

    @classmethod
    def from_env(cls) -> "Credentials":
        missing = [k for k in ("TL_EMAIL", "TL_PASSWORD", "TL_SERVER") if not os.environ.get(k)]
        if missing:
            raise TradeLockerError(
                f"Missing environment variable(s): {', '.join(missing)}. Copy .env.example to .env and fill it in.")
        env = os.environ.get("TL_ENV", "demo").strip().lower()
        if env not in BASE_URLS:
            raise TradeLockerError("TL_ENV must be 'demo' or 'live'")
        return cls(
            email=os.environ["TL_EMAIL"], password=os.environ["TL_PASSWORD"], server=os.environ["TL_SERVER"],
            env=env, account_id=os.environ.get("TL_ACCOUNT_ID") or None,
            acc_num=os.environ.get("TL_ACC_NUM") or None,
            developer_api_key=os.environ.get("TL_DEVELOPER_API_KEY") or None,
        )


def _table(columns: list[dict], rows: list[list]) -> list[dict]:
    names = [c["id"] for c in columns]
    return [dict(zip(names, r)) for r in rows]


class TradeLockerClient:
    def __init__(self, creds: Credentials, allow_live: bool = False, timeout: float = 20.0,
                 session: Optional[requests.Session] = None):
        if creds.env == "live" and not allow_live:
            raise LiveNotAllowed("TL_ENV=live refused: pass --allow-live to explicitly enable live trading.")
        self._c = creds
        self.base = BASE_URLS[creds.env]
        self.env = creds.env
        self.timeout = timeout
        self.http = session or requests.Session()
        self._access: Optional[str] = None
        self.account_id: Optional[str] = None
        self.acc_num: Optional[str] = None
        self.account_currency: Optional[str] = None
        self._config: Optional[dict] = None
        self._instruments: Optional[list[dict]] = None

    # ------------------------------------------------------------------ http
    def _headers(self, auth: bool = True, acc: bool = True) -> dict[str, str]:
        h = {"accept": "application/json"}
        if auth and self._access:
            h["Authorization"] = f"Bearer {self._access}"
        if acc and self.acc_num is not None:
            h["accNum"] = str(self.acc_num)
        if self._c.developer_api_key:
            h["developer-api-key"] = self._c.developer_api_key
        return h

    def _request(self, method: str, path: str, *, params: Optional[dict] = None, json: Any = None,
                 auth: bool = True, acc: bool = True, _retry: bool = True) -> dict:
        url = self.base + path
        for attempt in range(4):
            try:
                r = self.http.request(method, url, params=params, json=json,
                                      headers=self._headers(auth, acc), timeout=self.timeout)
            except requests.RequestException as e:
                if attempt == 3:
                    raise TradeLockerError(f"{method} {path} network error: {type(e).__name__}") from None
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code == 429 and attempt < 3:
                wait = float(r.headers.get("Retry-After", 2 * (attempt + 1)))
                log.warning("rate limited on %s; sleeping %.1fs", path, wait)
                time.sleep(wait)
                continue
            if r.status_code == 401 and auth and _retry:
                log.info("access token rejected; logging in again")
                self.login()
                return self._request(method, path, params=params, json=json, auth=auth, acc=acc, _retry=False)
            if r.status_code >= 400:
                raise TradeLockerError(f"{method} {path} -> HTTP {r.status_code}: {r.text[:300]}")
            try:
                data = r.json()
            except ValueError:
                raise TradeLockerError(f"{method} {path} returned non-JSON") from None
            if isinstance(data, dict) and data.get("s") == "error":
                raise TradeLockerError(f"{method} {path} API error: {str(data)[:300]}")
            return data
        raise TradeLockerError(f"{method} {path} failed")  # pragma: no cover

    # ------------------------------------------------------------------ auth / account
    def login(self) -> None:
        data = self._request(
            "POST", "/auth/jwt/token", auth=False, acc=False,
            json={"email": self._c.email, "password": self._c.password, "server": self._c.server})
        self._access = data.get("accessToken")
        if not self._access:
            raise TradeLockerError("Login response had no accessToken")
        log.info("Logged in to TradeLocker (%s)", self.env)

    def list_accounts(self) -> list[dict]:
        if not self._access:
            self.login()
        return self._request("GET", "/auth/jwt/all-accounts", acc=False).get("accounts", [])

    def select_account(self) -> None:
        accounts = self.list_accounts()
        if not accounts:
            raise TradeLockerError("No accounts on this login")
        pick = None
        for a in accounts:
            if (self._c.account_id and str(a.get("id")) == self._c.account_id) or \
               (self._c.acc_num and str(a.get("accNum")) == self._c.acc_num):
                pick = a
        if pick is None:
            if self._c.account_id or self._c.acc_num:
                raise TradeLockerError("TL_ACCOUNT_ID/TL_ACC_NUM did not match any account")
            pick = accounts[0]
        self.account_id, self.acc_num = str(pick["id"]), str(pick["accNum"])
        self.account_currency = pick.get("currency")
        log.info("Using account id=%s accNum=%s currency=%s", self.account_id, self.acc_num, self.account_currency)

    def connect(self) -> None:
        self.login()
        self.select_account()

    # ------------------------------------------------------------------ config / instruments
    def config(self) -> dict:
        if self._config is None:
            self._config = self._request("GET", "/trade/config")["d"]
        return self._config

    def instruments(self) -> list[dict]:
        if self._instruments is None:
            self._instruments = self._request(
                "GET", f"/trade/accounts/{self.account_id}/instruments")["d"]["instruments"]
        return self._instruments

    def find_instrument(self, symbol: str) -> dict:
        want = symbol.strip().lower()
        for ins in self.instruments():
            if str(ins.get("name", "")).lower() == want:
                return ins
        near = sorted({i["name"] for i in self.instruments() if "xau" in i["name"].lower() or "gold" in i["name"].lower()})
        raise TradeLockerError(f"Instrument '{symbol}' not found. Gold-like names at this broker: {near or 'none'}")

    @staticmethod
    def route_id(instrument: dict, kind: str) -> int:
        for r in instrument.get("routes", []):
            if r.get("type") == kind:
                return int(r["id"])
        raise TradeLockerError(f"No {kind} route for instrument {instrument.get('name')}")

    def instrument_details(self, instrument: dict) -> dict:
        iid = instrument["tradableInstrumentId"]
        return self._request("GET", f"/trade/instruments/{iid}",
                             params={"routeId": self.route_id(instrument, "TRADE")})["d"]

    @staticmethod
    def spec_from_details(d: dict) -> InstrumentSpec:
        """Map /trade/instruments fields to a sizing spec.

        The API documents lotSize/lotStep/minLot/maxLot as numbers, but this broker
        returns maxLot=null. Treat a missing max as uncapped (the bot still applies
        risk.max_lots). Refuse to trade if lotSize or lotStep is missing or invalid.
        """
        lot_size, lot_step, min_lot, max_lot = d.get("lotSize"), d.get("lotStep"), d.get("minLot"), d.get("maxLot")
        if lot_size is None or lot_step is None or float(lot_size) <= 0 or float(lot_step) <= 0:
            raise TradeLockerError(
                f"Incomplete contract details: lotSize={lot_size} lotStep={lot_step} (cannot size a trade)")
        return InstrumentSpec(
            contract_size=float(lot_size),
            lot_step=float(lot_step),
            min_lot=float(min_lot) if min_lot is not None else float(lot_step),
            max_lot=float(max_lot) if max_lot is not None else 1e9,
        )

    # ------------------------------------------------------------------ account state
    def account_state(self) -> dict:
        d = self._request("GET", f"/trade/accounts/{self.account_id}/state")["d"]["accountDetailsData"]
        cols = self.config()["accountDetailsConfig"]["columns"]
        return {c["id"]: v for c, v in zip(cols, d)}

    def positions(self, instrument_id: Optional[int] = None) -> list[dict]:
        rows = self._request("GET", f"/trade/accounts/{self.account_id}/positions")["d"]["positions"]
        out = _table(self.config()["positionsConfig"]["columns"], rows)
        if instrument_id is not None:
            out = [p for p in out if str(p.get("tradableInstrumentId")) == str(instrument_id)]
        return out

    # ------------------------------------------------------------------ market data
    def quote(self, instrument: dict) -> dict:
        d = self._request("GET", "/trade/quotes", params={
            "routeId": self.route_id(instrument, "INFO"),
            "tradableInstrumentId": instrument["tradableInstrumentId"]})["d"]
        return {"ask": float(d["ap"]), "bid": float(d["bp"])}

    def history(self, instrument: dict, resolution: str, start_ms: int, end_ms: int) -> pd.DataFrame:
        """Bars with a UTC DatetimeIndex (bar open time) and open/high/low/close/volume columns."""
        data = self._request("GET", "/trade/history", params={
            "routeId": self.route_id(instrument, "INFO"),
            "tradableInstrumentId": instrument["tradableInstrumentId"],
            "resolution": resolution, "from": int(start_ms), "to": int(end_ms)})
        bars = (data.get("d") or {}).get("barDetails") or []
        if not bars:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"],
                                index=pd.DatetimeIndex([], tz="UTC"))
        df = pd.DataFrame(bars).rename(columns={"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"})
        df.index = pd.to_datetime(df["t"], unit="ms", utc=True)
        return df[["open", "high", "low", "close", "volume"]].astype(float).sort_index()

    # ------------------------------------------------------------------ trading
    def place_market_order(self, instrument: dict, side: str, lots: float, stop_loss: float,
                           take_profit: float, strategy_id: str) -> str:
        body = {
            "qty": lots, "side": side, "type": "market", "validity": "IOC",
            "routeId": self.route_id(instrument, "TRADE"),
            "tradableInstrumentId": instrument["tradableInstrumentId"],
            "stopLoss": round(stop_loss, 5), "stopLossType": "absolute",
            "takeProfit": round(take_profit, 5), "takeProfitType": "absolute",
            "strategyId": strategy_id,
        }
        data = self._request("POST", f"/trade/accounts/{self.account_id}/orders", json=body)
        return str((data.get("d") or {}).get("orderId"))
