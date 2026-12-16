import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from svitlo_bot.tg_auth import (
    InitDataError,
    make_chat_link_params,
    make_chat_webapp_url,
    validate_chat_link,
    validate_init_data,
)


def make_init_data(token: str, user: dict, auth_date: int | None = None) -> str:
    auth_date = auth_date if auth_date is not None else int(time.time())
    fields = {
        "auth_date": str(auth_date),
        "user": json.dumps(user, separators=(",", ":")),
    }
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def test_validate_init_data_ok():
    token = "123456:ABC"
    raw = make_init_data(token, {"id": 42, "first_name": "Ada"})
    data = validate_init_data(raw, token)
    assert data.user.id == 42
    assert data.user.first_name == "Ada"


def test_validate_init_data_bad_hash():
    token = "123456:ABC"
    raw = make_init_data(token, {"id": 1, "first_name": "X"}) + "dead"
    with pytest.raises(InitDataError):
        validate_init_data(raw, token)


def test_signed_chat_link_roundtrip():
    token = "123456:ABC"
    params = make_chat_link_params(99, token)
    data = validate_chat_link(params["uid"], params["exp"], params["sig"], token)
    assert data.user.id == 99
    url = make_chat_webapp_url("https://demo.up.railway.app", 99, token)
    assert url.startswith("https://demo.up.railway.app/?")
    assert "uid=99" in url


def test_signed_chat_link_rejects_tamper():
    token = "123456:ABC"
    params = make_chat_link_params(99, token)
    with pytest.raises(InitDataError):
        validate_chat_link("100", params["exp"], params["sig"], token)

