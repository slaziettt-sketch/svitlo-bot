"""Entry point.

    python -m svitlo_bot                 # Telegram bot + Mini App HTTP
    python -m svitlo_bot check [адрес]   # print the queue and schedule to the console, no token needed
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import re
from datetime import datetime, timedelta

import uvicorn

from .address import find_houses, find_streets, parse_address
from .config import Config
from .schedule import KYIV, format_day, format_now, parse_group
from .yasno import YasnoClient


def plain(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


async def check(config: Config, address: str) -> int:
    client = YasnoClient(config.region_id, config.dso_id)
    try:
        parsed = parse_address(address)
        if parsed is None:
            print(f"Не понял адрес: {address!r}")
            return 1
        streets = await find_streets(client, parsed.street, parsed.kind)
        if not streets:
            print(f"Улица «{parsed.street}» не найдена в базе YASNO")
            return 1
        street = streets[0]
        if len(streets) > 1:
            print("Найдено несколько улиц, беру первую:", ", ".join(s.name for s in streets))
        match = await find_houses(client, street.id, parsed.house)
        houses = [match.exact] if match.exact else match.candidates
        if not match.exact:
            print(f"Дома «{parsed.house}» на «{street.name}» нет в базе YASNO. Ближайшие варианты:")
        raw = await client.planned_outages()
        now = datetime.now(KYIV)
        for house in houses:
            group = await client.get_group(street.id, house.id)
            print(f"\n=== {street.name}, {house.name} → группа {group} ===")
            gs = parse_group(raw, group)
            if gs is None:
                print("Группы нет в текущем графике")
                continue
            print(plain(format_now(gs, now)))
            print()
            print(plain(format_day(gs, now.date(), now)))
            print()
            print(plain(format_day(gs, now.date() + timedelta(days=1), now)))
        return 0
    finally:
        await client.aclose()


async def run_bot_and_web(config: Config) -> None:
    from .bot import build_application
    from .webapp import create_web_app

    log = logging.getLogger("svitlo_bot")
    application = build_application(config)
    services = application.bot_data["svc"]
    web = create_web_app(services)

    host = "0.0.0.0"
    port = config.port
    # Don't install uvicorn signal handlers — they race with PTB and can stop the process early.
    uv_config = uvicorn.Config(
        web,
        host=host,
        port=port,
        log_level="info",
        access_log=False,
    )
    server = uvicorn.Server(uv_config)
    server.install_signal_handlers = False

    await application.initialize()
    await application.start()
    assert application.updater is not None

    async def poll() -> None:
        await application.updater.start_polling(
            allowed_updates=["message", "callback_query"],
            drop_pending_updates=True,
        )
        # Keep the task alive while the updater runs.
        while application.updater.running:
            await asyncio.sleep(3600)

    log.info(
        "Starting HTTP Mini App on %s:%s  webapp_url=%s",
        host,
        port,
        config.webapp_url or "(не задан — бот всё равно работает)",
    )
    poll_task = asyncio.create_task(poll(), name="telegram-polling")
    server_task = asyncio.create_task(server.serve(), name="webapp-http")
    try:
        done, pending = await asyncio.wait(
            {poll_task, server_task},
            return_when=asyncio.FIRST_EXCEPTION,
        )
        for task in done:
            exc = task.exception()
            if exc is not None:
                log.exception("Background task crashed: %s", task.get_name(), exc_info=exc)
                raise exc
    finally:
        server.should_exit = True
        if application.updater.running:
            await application.updater.stop()
        await application.stop()
        await application.shutdown()
        for task in (poll_task, server_task):
            if not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass


def main() -> None:
    parser = argparse.ArgumentParser(prog="svitlo_bot", description="Telegram-бот о графиках отключений света в Киеве")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="запустить бота + Mini App (по умолчанию)")
    p_check = sub.add_parser("check", help="показать очередь и график для адреса без Telegram")
    p_check.add_argument("address", nargs="*", help="адрес, по умолчанию DEFAULT_ADDRESS")
    args = parser.parse_args()

    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    config = Config.from_env()

    if args.command == "check":
        address = " ".join(args.address) or config.default_address
        raise SystemExit(asyncio.run(check(config, address)))

    asyncio.run(run_bot_and_web(config))


if __name__ == "__main__":
    main()
