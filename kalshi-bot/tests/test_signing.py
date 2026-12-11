import base64

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from bot.kalshi_client import (Credentials, KalshiClient, LiveNotAllowed, MissingCredentials, auth_headers,
                               build_order_body, load_private_key, resolve_env, sign_message)


@pytest.fixture(scope="module")
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def pss_verify(key, sig_b64, msg):
    key.public_key().verify(base64.b64decode(sig_b64), msg.encode(),
                            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
                            hashes.SHA256())


def test_rsa_pss_signature_verifies(rsa_key):
    sig = sign_message(rsa_key, "1700000000000GET/trade-api/v2/portfolio/balance")
    pss_verify(rsa_key, sig, "1700000000000GET/trade-api/v2/portfolio/balance")


def test_rsa_pss_is_randomized_but_both_verify(rsa_key):
    a, b = sign_message(rsa_key, "x"), sign_message(rsa_key, "x")
    assert a != b
    pss_verify(rsa_key, a, "x"); pss_verify(rsa_key, b, "x")


def test_ed25519_signature_verifies():
    k = Ed25519PrivateKey.generate()
    sig = sign_message(k, "hello")
    k.public_key().verify(base64.b64decode(sig), b"hello")


def test_headers_sign_timestamp_method_path_without_query(rsa_key):
    url = "https://demo-api.kalshi.co/trade-api/v2/portfolio/orders?limit=5&cursor=abc"
    h = auth_headers("key-id", rsa_key, "get", url, ts_ms=1700000000123)
    assert h["KALSHI-ACCESS-KEY"] == "key-id"
    assert h["KALSHI-ACCESS-TIMESTAMP"] == "1700000000123"
    pss_verify(rsa_key, h["KALSHI-ACCESS-SIGNATURE"], "1700000000123GET/trade-api/v2/portfolio/orders")


def test_headers_with_bare_path(rsa_key):
    h = auth_headers("k", rsa_key, "POST", "/trade-api/v2/portfolio/events/orders?x=1", ts_ms=5)
    pss_verify(rsa_key, h["KALSHI-ACCESS-SIGNATURE"], "5POST/trade-api/v2/portfolio/events/orders")


def test_wrong_message_fails(rsa_key):
    sig = sign_message(rsa_key, "a")
    with pytest.raises(Exception):
        pss_verify(rsa_key, sig, "b")


def test_credentials_from_path_inline_and_repr_hides_secrets(tmp_path, monkeypatch, rsa_key):
    pem = rsa_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                serialization.NoEncryption())
    f = tmp_path / "k.pem"; f.write_bytes(pem)
    monkeypatch.setenv("KALSHI_API_KEY_ID", "abcd-1234-wxyz")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY_PATH", str(f))
    c = Credentials.from_env()
    assert "wxyz" in repr(c) and "abcd" not in repr(c) and "PRIVATE" not in repr(c)
    monkeypatch.delenv("KALSHI_PRIVATE_KEY_PATH")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY", pem.decode().replace("\n", "\\n"))
    assert Credentials.from_env().key_id == "abcd-1234-wxyz"


def test_pkcs8_ed25519_loads():
    k = Ed25519PrivateKey.generate()
    pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    assert isinstance(load_private_key(pem), Ed25519PrivateKey)


def test_missing_credentials(monkeypatch):
    for v in ("KALSHI_API_KEY_ID", "KALSHI_PRIVATE_KEY_PATH", "KALSHI_PRIVATE_KEY"):
        monkeypatch.delenv(v, raising=False)
    with pytest.raises(MissingCredentials):
        Credentials.from_env()


def test_bad_key_error_does_not_leak(monkeypatch):
    monkeypatch.setenv("KALSHI_API_KEY_ID", "id")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY", "SECRET-GARBAGE")
    monkeypatch.delenv("KALSHI_PRIVATE_KEY_PATH", raising=False)
    with pytest.raises(Exception) as e:
        Credentials.from_env()
    assert "SECRET-GARBAGE" not in str(e.value)


def test_prod_refused_without_allow_live(monkeypatch):
    monkeypatch.delenv("KALSHI_BASE_URL", raising=False)
    with pytest.raises(LiveNotAllowed):
        KalshiClient(env="prod")
    assert KalshiClient(env="prod", allow_live=True).env == "prod"
    assert "demo" in KalshiClient(env="demo").base_url


def test_default_env_is_demo(monkeypatch):
    monkeypatch.delenv("KALSHI_ENV", raising=False)
    assert resolve_env() == "demo"
    monkeypatch.setenv("KALSHI_ENV", "production")
    assert resolve_env() == "prod"


def test_order_body_yes_and_no():
    y = build_order_body("T", "yes", 10, 0.93, client_order_id="c1")
    assert (y["side"], y["price"], y["count"], y["time_in_force"]) == ("bid", "0.9300", "10", "immediate_or_cancel")
    n = build_order_body("T", "no", 10, 0.93, client_order_id="c2")
    assert (n["side"], n["price"]) == ("ask", "0.0700")   # buy NO @93c == sell YES @7c
    with pytest.raises(ValueError):
        build_order_body("T", "maybe", 1, 0.5)
    with pytest.raises(ValueError):
        build_order_body("T", "yes", 0, 0.5)
