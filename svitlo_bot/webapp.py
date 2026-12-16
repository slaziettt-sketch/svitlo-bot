"""HTTP server for the Telegram Mini App (schedule UI + JSON API)."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .schedule import KYIV, parse_group, schedule_payload
from .tg_auth import InitDataError, validate_chat_link, validate_init_data
from .yasno import YasnoError

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "webapp_static"


def _public_origin(request: Request) -> str | None:
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    if not host or host.startswith("127.") or "localhost" in host:
        return None
    return f"https://{host}".rstrip("/")


class SameOriginWrites(BaseHTTPMiddleware):
    """Refuse cross-site state-changing requests (Sec-Fetch-Site)."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            site = request.headers.get("sec-fetch-site")
            if site is not None and site not in {"same-origin", "none"}:
                return JSONResponse({"error": "cross-site write blocked"}, status_code=403)
        return await call_next(request)


class DiscoverWebAppUrl(BaseHTTPMiddleware):
    """Learn Railway public HTTPS URL from the first real request and set menu button."""

    def __init__(self, app: Any, services: Any) -> None:
        super().__init__(app)
        self.services = services

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        origin = _public_origin(request)
        if origin:
            from .bot import remember_webapp_url

            try:
                await remember_webapp_url(self.services, origin)
            except Exception:
                log.exception("Failed to remember webapp url %s", origin)
        return await call_next(request)


def _auth_from_request(request: Request, token: str):
    """Accept Telegram initData OR signed uid/exp/sig link (works when initData is empty)."""
    auth = request.headers.get("authorization") or ""
    init = (
        request.headers.get("x-telegram-init-data")
        or (auth[4:].strip() if auth.lower().startswith("tma ") else "")
        or request.query_params.get("initData")
        or ""
    )
    if init:
        return validate_init_data(init, token)

    uid = request.query_params.get("uid") or request.headers.get("x-svitlo-uid") or ""
    exp = request.query_params.get("exp") or request.headers.get("x-svitlo-exp") or ""
    sig = request.query_params.get("sig") or request.headers.get("x-svitlo-sig") or ""
    if uid and exp and sig:
        return validate_chat_link(uid, exp, sig, token)

    raise InitDataError("нет initData")


def create_web_app(services: Any) -> Starlette:
    config = services.config

    def _auth(request: Request):
        token = config.token or ""
        try:
            return _auth_from_request(request, token)
        except InitDataError as exc:
            if config.webapp_dev:
                from .tg_auth import InitData, WebAppUser

                return InitData(user=WebAppUser(id=0, first_name="Dev"), auth_date=0, raw="")
            raise exc

    def _allowed(user_id: int) -> bool:
        allowed = config.allowed_user_ids
        return not allowed or user_id in allowed or (config.webapp_dev and user_id == 0)

    async def health(_: Request) -> JSONResponse:
        return JSONResponse(
            {
                "ok": True,
                "service": "svitlo-bot",
                "webapp_url": services.runtime_webapp_url or config.webapp_url,
            }
        )

    async def api_schedule(request: Request) -> JSONResponse:
        try:
            init = _auth(request)
        except InitDataError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        if not _allowed(init.user.id):
            return JSONResponse({"error": "нет доступа"}, status_code=403)

        chat_id = init.user.id
        s = services.storage.get(chat_id)
        group = request.query_params.get("group") or s.grp
        if not group:
            return JSONResponse(
                {
                    "needs_address": True,
                    "address": s.address,
                    "group": None,
                    "default_address": config.default_address,
                    "hint": "Старосільська 1",
                }
            )

        raw = services.raw
        if raw is None:
            try:
                services.raw = await services.yasno.planned_outages()
                services.fetched_at = datetime.now(KYIV)
                raw = services.raw
            except YasnoError:
                return JSONResponse({"error": "YASNO недоступен"}, status_code=502)

        gs = parse_group(raw, group)
        if gs is None:
            return JSONResponse({"error": f"нет группы {group}"}, status_code=404)

        now = datetime.now(KYIV)
        payload = schedule_payload(gs, now, address=s.address if group == s.grp else None)
        if group != s.grp:
            payload["address"] = None
            payload["preview_group"] = group
        return JSONResponse(payload)

    async def api_streets(request: Request) -> JSONResponse:
        try:
            init = _auth(request)
        except InitDataError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        if not _allowed(init.user.id):
            return JSONResponse({"error": "нет доступа"}, status_code=403)
        q = (request.query_params.get("q") or "").strip()
        if len(q) < 2:
            return JSONResponse({"streets": []})
        try:
            streets = await services.yasno.search_streets(q)
        except YasnoError:
            return JSONResponse({"error": "YASNO недоступен"}, status_code=502)
        return JSONResponse({"streets": [{"id": s.id, "name": s.name} for s in streets[:15]]})

    async def api_houses(request: Request) -> JSONResponse:
        try:
            init = _auth(request)
        except InitDataError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        if not _allowed(init.user.id):
            return JSONResponse({"error": "нет доступа"}, status_code=403)
        try:
            street_id = int(request.query_params.get("street_id", "0"))
        except ValueError:
            return JSONResponse({"error": "street_id"}, status_code=400)
        q = (request.query_params.get("q") or "").strip() or "1"
        try:
            houses = await services.yasno.search_houses(street_id, q)
        except YasnoError:
            return JSONResponse({"error": "YASNO недоступен"}, status_code=502)
        return JSONResponse({"houses": [{"id": h.id, "name": h.name} for h in houses[:20]]})

    async def api_save_address(request: Request) -> JSONResponse:
        try:
            init = _auth(request)
        except InitDataError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        if not _allowed(init.user.id):
            return JSONResponse({"error": "нет доступа"}, status_code=403)
        try:
            body = await request.json()
            street_id = int(body["street_id"])
            street_name = str(body["street_name"])
            house_id = int(body["house_id"])
            house_name = str(body["house_name"])
        except (KeyError, TypeError, ValueError):
            return JSONResponse({"error": "нужны street_id, street_name, house_id, house_name"}, status_code=400)

        try:
            group = await services.yasno.get_group(street_id, house_id)
            if services.raw is None:
                services.raw = await services.yasno.planned_outages()
                services.fetched_at = datetime.now(KYIV)
        except YasnoError:
            return JSONResponse({"error": "YASNO недоступен"}, status_code=502)

        chat_id = init.user.id
        s = services.storage.get(chat_id)
        s.street_id, s.street_name = street_id, street_name
        s.house_id, s.house_name = house_id, house_name
        s.grp = group
        gs = parse_group(services.raw, group) if services.raw else None
        s.day_sigs = gs.signatures() if gs else {}
        services.storage.save(s)

        now = datetime.now(KYIV)
        if gs is None:
            return JSONResponse({"ok": True, "group": group, "address": s.address, "needs_schedule": True})
        return JSONResponse(schedule_payload(gs, now, address=s.address))

    routes = [
        Route("/api/health", health),
        Route("/api/schedule", api_schedule),
        Route("/api/streets", api_streets),
        Route("/api/houses", api_houses),
        Route("/api/address", api_save_address, methods=["POST"]),
    ]
    if STATIC_DIR.is_dir():
        routes.append(Mount("/", app=StaticFiles(directory=str(STATIC_DIR), html=True), name="static"))

    app = Starlette(routes=routes)
    app.add_middleware(SameOriginWrites)
    app.add_middleware(DiscoverWebAppUrl, services=services)
    app.state.services = services
    return app
