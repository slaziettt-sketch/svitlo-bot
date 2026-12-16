"""Validate Telegram Mini App initData and signed chat links."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode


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
    # Support "tma <payload>" Authorization scheme.
    if init_data.startswith("tma "):
        init_data = init_data[4:].strip()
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


def _link_secret(bot_token: str) -> bytes:
    return hmac.new(b"SvitloWebAppLink", bot_token.encode(), hashlib.sha256).digest()


def make_chat_link_params(chat_id: int, bot_token: str, *, ttl_sec: int = 60 * 60 * 24 * 30) -> dict[str, str]:
    """Signed query params so Mini App works even when Telegram initData is empty."""
    exp = int(time.time()) + max(3600, ttl_sec)
    payload = f"{chat_id}:{exp}"
    sig = hmac.new(_link_secret(bot_token), payload.encode(), hashlib.sha256).hexdigest()
    return {"uid": str(chat_id), "exp": str(exp), "sig": sig}


def make_chat_webapp_url(base_url: str, chat_id: int, bot_token: str) -> str:
    base = base_url.rstrip("/")
    qs = urlencode(make_chat_link_params(chat_id, bot_token))
    return f"{base}/?{qs}"


def validate_chat_link(uid: str, exp: str, sig: str, bot_token: str) -> InitData:
    if not bot_token or not uid or not exp or not sig:
        raise InitDataError("нет подписи чата")
    try:
        chat_id = int(uid)
        exp_i = int(exp)
    except ValueError as exc:
        raise InitDataError("битая подпись чата") from exc
    if exp_i < int(time.time()):
        raise InitDataError("ссылка устарела — откройте График снова из бота")
    payload = f"{chat_id}:{exp_i}"
    expected = hmac.new(_link_secret(bot_token), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise InitDataError("неверная подпись чата")
    return InitData(
        user=WebAppUser(id=chat_id),
        auth_date=int(time.time()),
        raw=f"uid={chat_id}&exp={exp_i}",
    )
