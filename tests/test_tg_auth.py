import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from svitlo_bot.tg_auth import InitDataError, validate_init_data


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

