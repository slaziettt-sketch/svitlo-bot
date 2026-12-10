"""Validate Telegram Mini App initData (HMAC-SHA256)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl


class InitDataError(ValueError):
    pass


@dataclass(frozen=True)
class WebAppUser:
    id: int
    first_name: str = ""
    username: str | None = None


@dataclass(frozen=True)
class InitData:
    user: WebAppUser
    auth_date: int
    raw: str


def validate_init_data(init_data: str, bot_token: str, *, max_age_sec: int = 86_400) -> InitData:
    if not init_data or not bot_token:
        raise InitDataError("нет initData")
    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received = parsed.pop("hash", None)
    if not received:
        raise InitDataError("нет hash")
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        raise InitDataError("неверная подпись")
    try:
        auth_date = int(parsed.get("auth_date", "0"))
    except ValueError as exc:
        raise InitDataError("битый auth_date") from exc
    if max_age_sec and auth_date and time.time() - auth_date > max_age_sec:
        raise InitDataError("initData устарела")
    user_raw = parsed.get("user")
    if not user_raw:
        raise InitDataError("нет user")
    try:
        user_obj = json.loads(user_raw)
        user = WebAppUser(
            id=int(user_obj["id"]),
            first_name=str(user_obj.get("first_name") or ""),
            username=user_obj.get("username"),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise InitDataError("битый user") from exc
    return InitData(user=user, auth_date=auth_date, raw=init_data)
