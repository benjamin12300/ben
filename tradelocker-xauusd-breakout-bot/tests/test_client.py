import pytest

from bot.tl_client import (BASE_URLS, Credentials, LiveNotAllowed, TradeLockerClient, TradeLockerError)


class Resp:
    def __init__(self, status=200, data=None):
        self.status_code, self._d, self.text, self.headers = status, data, str(data), {}

    def json(self):
        return self._d


class FakeSession:
    """Records requests and replays canned responses by (method, path-suffix)."""
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        path = url.split("/backend-api")[1]
        self.calls.append((method, path, params, json, dict(headers or {})))
        r = self.routes[(method, path)]
        return r.pop(0) if isinstance(r, list) else r


CREDS = Credentials(email="a@b.c", password="SECRET-PW", server="SRV", env="demo")
ROUTES = {
    ("POST", "/auth/jwt/token"): Resp(200, {"accessToken": "TOK", "refreshToken": "R", "expireDate": "x"}),
    ("GET", "/auth/jwt/all-accounts"): Resp(200, {"accounts": [{"id": "123", "accNum": "1", "currency": "USD"}]}),
    ("GET", "/trade/config"): Resp(200, {"s": "ok", "d": {
        "accountDetailsConfig": {"columns": [{"id": "balance"}, {"id": "openNetPnL"}]},
        "positionsConfig": {"columns": [{"id": "id"}, {"id": "tradableInstrumentId"}, {"id": "side"}, {"id": "qty"}]}}}),
    ("GET", "/trade/accounts/123/state"): Resp(200, {"s": "ok", "d": {"accountDetailsData": [10000.5, -25.0]}}),
    ("GET", "/trade/accounts/123/positions"): Resp(200, {"s": "ok", "d": {"positions": [["9", "206", "buy", "0.1"], ["10", "999", "sell", "1"]]}}),
    ("GET", "/trade/accounts/123/instruments"): Resp(200, {"s": "ok", "d": {"instruments": [
        {"tradableInstrumentId": 206, "name": "XAUUSD", "routes": [{"id": 852, "type": "TRADE"}, {"id": 853, "type": "INFO"}]}]}}),
    ("GET", "/trade/history"): Resp(200, {"s": "ok", "d": {"barDetails": [
        {"t": 1700003600000, "o": 2, "h": 3, "l": 1, "c": 2.5, "v": 5}, {"t": 1700000000000, "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 4}]}}),
    ("POST", "/trade/accounts/123/orders"): Resp(200, {"s": "ok", "d": {"orderId": "777"}}),
}


def client(routes=None):
    s = FakeSession(dict(routes or ROUTES))
    c = TradeLockerClient(CREDS, session=s)
    c.connect()
    return c, s


def test_live_refused_without_flag():
    live = Credentials(email="a", password="b", server="c", env="live")
    with pytest.raises(LiveNotAllowed):
        TradeLockerClient(live)
    TradeLockerClient(live, allow_live=True)  # explicit flag -> allowed
    assert BASE_URLS["live"].startswith("https://live.tradelocker.com")


def test_env_validation(monkeypatch):
    for k in ("TL_EMAIL", "TL_PASSWORD", "TL_SERVER", "TL_ENV"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(TradeLockerError, match="TL_EMAIL"):
        Credentials.from_env()
    monkeypatch.setenv("TL_EMAIL", "e"); monkeypatch.setenv("TL_PASSWORD", "p"); monkeypatch.setenv("TL_SERVER", "s")
    assert Credentials.from_env().env == "demo"          # default is demo
    monkeypatch.setenv("TL_ENV", "prod")
    with pytest.raises(TradeLockerError):
        Credentials.from_env()


def test_secrets_not_in_repr():
    assert "SECRET-PW" not in repr(CREDS) and "a@b.c" not in repr(CREDS)


def test_login_headers_and_account_state():
    c, s = client()
    assert c.account_id == "123" and c.acc_num == "1"
    assert s.calls[0][1] == "/auth/jwt/token" and "Authorization" not in s.calls[0][4]
    st = c.account_state()
    assert st == {"balance": 10000.5, "openNetPnL": -25.0}
    hdr = s.calls[-1][4]
    assert hdr["Authorization"] == "Bearer TOK" and hdr["accNum"] == "1"


def test_positions_filtered_by_instrument():
    c, _ = client()
    pos = c.positions(206)
    assert len(pos) == 1 and pos[0]["side"] == "buy"


def test_history_frame_sorted_utc():
    c, _ = client()
    ins = c.find_instrument("xauusd")
    df = c.history(ins, "1H", 0, 1)
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.is_monotonic_increasing and str(df.index.tz) == "UTC"


def test_market_order_body_matches_docs():
    c, s = client()
    ins = c.find_instrument("XAUUSD")
    oid = c.place_market_order(ins, "buy", 0.05, 2990.123456, 3030.5, "dc-breakout")
    assert oid == "777"
    m, path, _, body, _ = s.calls[-1]
    assert (m, path) == ("POST", "/trade/accounts/123/orders")
    assert body["type"] == "market" and body["validity"] == "IOC"
    assert body["routeId"] == 852 and body["tradableInstrumentId"] == 206 and body["qty"] == 0.05
    assert body["stopLossType"] == "absolute" and body["takeProfitType"] == "absolute"


def test_relogin_on_401():
    routes = dict(ROUTES)
    routes[("GET", "/trade/accounts/123/state")] = [Resp(401, {}), Resp(200, {"s": "ok", "d": {"accountDetailsData": [1, 2]}})]
    routes[("POST", "/auth/jwt/token")] = [Resp(200, {"accessToken": "T1"}), Resp(200, {"accessToken": "T2"})]
    c, s = client(routes)
    assert c.account_state()["balance"] == 1
    assert c._access == "T2"


def test_unknown_instrument_message():
    c, _ = client()
    with pytest.raises(TradeLockerError, match="not found"):
        c.find_instrument("BTCUSD")


def test_spec_from_details_null_maxlot():
    from bot.tl_client import TradeLockerClient, TradeLockerError
    spec = TradeLockerClient.spec_from_details(
        {"lotSize": 100, "lotStep": 0.01, "minLot": 0.01, "maxLot": None})
    assert spec.contract_size == 100 and spec.lot_step == 0.01 and spec.min_lot == 0.01
    assert spec.max_lot >= 1e9
    try:
        TradeLockerClient.spec_from_details({"lotSize": None, "lotStep": 0.01, "minLot": 0.01, "maxLot": 10})
        raise AssertionError("should have refused")
    except TradeLockerError:
        pass
