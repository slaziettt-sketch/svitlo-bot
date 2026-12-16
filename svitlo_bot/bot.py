"""Telegram bot: commands, address setup and background jobs."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from typing import Any

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonCommands,
    MenuButtonWebApp,
    Message,
    ReplyKeyboardMarkup,
    Update,
    WebAppInfo,
)
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from .address import find_houses, find_streets, parse_address
from .config import Config
from .emoji import e, eid, fallback
from .tg_auth import make_chat_webapp_url
from .schedule import (
    KYIV,
    GroupSchedule,
    available_groups,
    due_notices,
    format_day,
    format_digest,
    format_group_change,
    format_notice,
    format_now,
    format_schedule_update,
    format_status_card,
    outages,
    parse_group,
)
from .storage import ChatSettings, Storage
from .yasno import Street, YasnoClient, YasnoError

log = logging.getLogger(__name__)

DESIGN_VERSION = "v9-menu+webapp"

BTN_NOW = "Сейчас"
BTN_TODAY = "Сегодня"
BTN_TOMORROW = "Завтра"
BTN_SETTINGS = "Настройки"
BTN_APP = "График"


def webapp_info(
    source: Services | Config | str | None,
    *,
    chat_id: int | None = None,
) -> WebAppInfo | None:
    if isinstance(source, str):
        url = source
        token = None
    elif source is None:
        url, token = None, None
    elif isinstance(source, Config):
        url, token = source.webapp_url, source.token
    else:
        url, token = effective_webapp_url(source), source.config.token
    if not url:
        return None
    if chat_id is not None and token:
        url = make_chat_webapp_url(url, chat_id, token)
    return WebAppInfo(url=url)


def _menu_button(label: str, icon: str, *, web_app: WebAppInfo | None = None) -> KeyboardButton:
    # Telegram: web_app and icon_custom_emoji_id cannot be combined on one button.
    if web_app is not None:
        return KeyboardButton(label, web_app=web_app)
    custom = eid(icon)
    if custom:
        return KeyboardButton(label, icon_custom_emoji_id=custom)
    return KeyboardButton(f"{fallback(icon)} {label}")


def menu_keyboard(
    source: Services | Config | None = None,
    *,
    chat_id: int | None = None,
) -> ReplyKeyboardMarkup:
    """Bottom reply keyboard + Mini App button when webapp URL is known."""
    info = webapp_info(source, chat_id=chat_id) if source else None
    rows: list[list[KeyboardButton]] = [
        [_menu_button(BTN_NOW, "bolt"), _menu_button(BTN_TODAY, "calendar")],
        [_menu_button(BTN_TOMORROW, "calendar2"), _menu_button(BTN_SETTINGS, "gear")],
    ]
    if info is not None:
        rows.append([_menu_button(BTN_APP, "sparkles", web_app=info)])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def open_app_keyboard(
    source: Services | Config,
    *,
    chat_id: int | None = None,
) -> InlineKeyboardMarkup | None:
    info = webapp_info(source, chat_id=chat_id)
    if not info:
        return None
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(text="Открыть график", web_app=info)]]
    )


def reply_menu(update: Update, source: Services | Config) -> ReplyKeyboardMarkup:
    chat = update.effective_chat
    return menu_keyboard(source, chat_id=chat.id if chat else None)


# Copyable example — long-press in Telegram copies the address.
ADDRESS_PROMPT = (
    "Напишите адрес: улица и номер дома\n\n"
    "<code>Старосільська 1</code>"
)
ADDRESS_PROMPT_AGAIN = (
    "Не понял адрес 🤔 Напишите улицу и дом\n\n"
    "<code>Старосільська 1</code>"
)


async def ensure_webapp_menu_button(
    bot: Any,
    source: Services | Config,
    chat_id: int | None = None,
    *,
    force: bool = False,
) -> bool:
    """Replace the left «Меню» with Mini App button «График»."""
    base = effective_webapp_url(source)
    # Per-chat signed URL so Mini App auth works without Telegram initData.
    info = webapp_info(source, chat_id=chat_id)
    services = source if isinstance(source, Services) else None
    applied_key = f"{base}:{chat_id}" if chat_id is not None else base
    try:
        if info is not None and base:
            if (
                services is not None
                and not force
                and services._menu_url_applied == applied_key
            ):
                return True
            await bot.set_chat_menu_button(
                chat_id=chat_id,
                menu_button=MenuButtonWebApp(text="График", web_app=info),
            )
            if services is not None:
                services._menu_url_applied = applied_key
            log.info("Mini App menu button set chat_id=%s url=%s", chat_id, info.url)
            return True
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=MenuButtonCommands())
        log.warning(
            "WEBAPP_URL ещё не известен — слева «Меню». "
            "Откройте публичный домен сервиса или задайте WEBAPP_URL=https://…"
        )
        return False
    except TelegramError:
        log.exception("set_chat_menu_button failed chat_id=%s", chat_id)
        return False


async def remember_webapp_url(services: Services, url: str) -> None:
    """Learn public HTTPS URL (Railway domain) and flip «Меню» → «График»."""
    url = url.strip().rstrip("/")
    if not url.startswith("https://") or len(url) <= len("https://"):
        return
    if services.runtime_webapp_url == url and services._menu_url_applied == url:
        return
    services.runtime_webapp_url = url
    log.info("Discovered Mini App URL: %s", url)
    if services.bot is not None:
        await ensure_webapp_menu_button(services.bot, services, None, force=True)


HELP = (
    f"{e('bolt')}  <b>Светлобот</b>  {e('star')}\n"
    f"<i>график отключений · Киев</i>\n\n"
    f"{e('sparkles')} <b>График</b> — слева от поля ввода или кнопка внизу\n"
    f"{e('live')} /now   {e('calendar')} /today   {e('calendar2')} /tomorrow\n"
    f"{e('home')} /address   {e('swap')} /group   {e('bell')} /remind\n"
    f"{e('gear')} /settings   {e('sunrise')} /digest   /pause"
)

COMMANDS = [
    BotCommand("app", "Открыть график (Mini App)"),
    BotCommand("now", "Есть ли свет сейчас и когда отключат"),
    BotCommand("today", "График на сегодня"),
    BotCommand("tomorrow", "График на завтра"),
    BotCommand("address", "Сменить адрес"),
    BotCommand("group", "Задать очередь вручную"),
    BotCommand("remind", "За сколько минут предупреждать"),
    BotCommand("settings", "Настройки"),
    BotCommand("help", "Помощь"),
]

GROUP_RECHECK = timedelta(hours=6)


@dataclass
class Services:
    config: Config
    storage: Storage
    yasno: YasnoClient
    raw: dict[str, Any] | None = None
    fetched_at: datetime | None = None
    bot: Any | None = None
    runtime_webapp_url: str | None = None
    _menu_url_applied: str | None = None


def svc(context: ContextTypes.DEFAULT_TYPE) -> Services:
    return context.application.bot_data["svc"]


def effective_webapp_url(services: Services | Config) -> str | None:
    if isinstance(services, Config):
        return services.webapp_url
    return services.runtime_webapp_url or services.config.webapp_url


async def refresh(services: Services, force: bool = False) -> dict[str, Any] | None:
    max_age = timedelta(seconds=services.config.poll_interval)
    fresh = services.fetched_at and datetime.now(KYIV) - services.fetched_at < max_age
    if services.raw is not None and fresh and not force:
        return services.raw
    try:
        services.raw = await services.yasno.planned_outages()
        services.fetched_at = datetime.now(KYIV)
    except YasnoError:
        log.exception("Could not refresh the schedule")
    return services.raw


def stale_note(services: Services) -> str:
    if services.fetched_at is None:
        return ""
    age = datetime.now(KYIV) - services.fetched_at
    if age < timedelta(minutes=30):
        return ""
    return f"\n<i>{e('warn')} кэш {services.fetched_at:%H:%M}</i>"


async def reply(message: Message, text: str, **kwargs: Any) -> Message:
    kwargs.setdefault("parse_mode", ParseMode.HTML)
    kwargs.setdefault("disable_web_page_preview", True)
    return await message.reply_text(text, **kwargs)


# --- access control ------------------------------------------------------------------------


async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    allowed = svc(context).config.allowed_user_ids
    user = update.effective_user
    if allowed and (user is None or user.id not in allowed):
        raise ApplicationHandlerStop


# --- schedule views ------------------------------------------------------------------------


async def load_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> GroupSchedule | None:
    services = svc(context)
    s = services.storage.get(update.effective_chat.id)
    if not s.grp:
        await reply(
            update.effective_message,
            "Сначала укажите адрес: /address <i>улица дом</i> — или откройте график и выберите дом там.",
            reply_markup=reply_menu(update, services),
        )
        return None
    raw = await refresh(services)
    if raw is None:
        await reply(update.effective_message, "😕 Не удалось получить график от YASNO. Попробуйте чуть позже.")
        return None
    gs = parse_group(raw, s.grp)
    if gs is None:
        await reply(
            update.effective_message,
            f"В текущем графике нет группы {escape(s.grp)}. Проверьте адрес (/address) или очередь (/group).",
        )
    return gs


async def cmd_now(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    gs = await load_group(update, context)
    if gs is None:
        return
    now = datetime.now(KYIV)
    text = format_status_card(gs, now) + stale_note(svc(context))
    await reply(update.effective_message, text, reply_markup=reply_menu(update, svc(context)))


async def cmd_today(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    gs = await load_group(update, context)
    if gs is not None:
        now = datetime.now(KYIV)
        await reply(
            update.effective_message,
            format_day(gs, now.date(), now) + stale_note(svc(context)),
            reply_markup=reply_menu(update, svc(context)),
        )


async def cmd_tomorrow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    gs = await load_group(update, context)
    if gs is not None:
        now = datetime.now(KYIV)
        text = format_day(gs, now.date() + timedelta(days=1), now)
        await reply(
            update.effective_message,
            text + stale_note(svc(context)),
            reply_markup=reply_menu(update, svc(context)),
        )


async def cmd_app(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = svc(context)
    await ensure_webapp_menu_button(context.bot, services, update.effective_chat.id, force=True)
    if webapp_info(services) is None:
        await reply(
            update.effective_message,
            "Mini App ещё поднимается: откройте публичный домен сервиса один раз "
            "или задайте <code>WEBAPP_URL=https://….up.railway.app</code>, затем /start.",
            reply_markup=reply_menu(update, services),
        )
        return
    await reply(
        update.effective_message,
        f"{e('sparkles')}  Откройте <b>График</b> — кнопка слева от поля ввода.",
        reply_markup=reply_menu(update, services),
    )


# --- settings ------------------------------------------------------------------------------


def fmt_leads(leads: list[int]) -> str:
    if not leads:
        return "не напоминать"
    parts = [str(x) for x in sorted(leads, reverse=True)]
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " и " + parts[-1]
    return f"за {joined} мин до отключения"


def settings_text(s: ChatSettings) -> str:
    if s.house_id is None and s.grp:
        address = "очередь задана вручную"
    else:
        address = escape(s.address or "не указан")
    on = "вкл"
    off = "выкл"
    return (
        f"{e('gear')} <b>Настройки</b>\n"
        f"{e('home')}  {address}\n"
        f"{e('bolt')} очередь <code>{escape(s.grp or '—')}</code>\n"
        f"{e('clock')} {fmt_leads(s.leads)}\n"
        f"{e('sparkles')} включение · <b>{on if s.notify_restore else off}</b>\n"
        f"{e('sunrise')} сводка · <b>{s.digest_time or off}</b>\n"
        f"{e('bell')} уведомления · <b>{'вкл' if s.enabled else 'пауза'}</b>"
    )


def settings_keyboard(
    s: ChatSettings,
    source: Services | Config | None = None,
    *,
    chat_id: int | None = None,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    info = webapp_info(source, chat_id=chat_id) if source else None
    if info is not None:
        rows.append([InlineKeyboardButton("Открыть график", web_app=info)])
    rows.append([InlineKeyboardButton("Сменить адрес", callback_data="addr")])
    rows.append(
        [
            InlineKeyboardButton("Пауза" if s.enabled else "Включить", callback_data="t:enabled"),
            InlineKeyboardButton(
                "Без уведомл. о свете" if s.notify_restore else "Уведомлять о свете",
                callback_data="t:restore",
            ),
        ]
    )
    return InlineKeyboardMarkup(rows)


async def cmd_settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = svc(context)
    s = services.storage.get(update.effective_chat.id)
    await reply(
        update.effective_message,
        settings_text(s),
        reply_markup=settings_keyboard(s, services, chat_id=update.effective_chat.id),
    )


async def cmd_remind(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    storage = svc(context).storage
    s = storage.get(update.effective_chat.id)
    args = context.args or []
    if args and args[0].lower() in {"off", "нет", "выкл"}:
        s.leads = []
    else:
        try:
            leads = sorted({int(a) for a in re.findall(r"\d+", " ".join(args))}, reverse=True)
        except ValueError:
            leads = []
        if not leads or any(x < 1 or x > 24 * 60 for x in leads):
            await reply(
                update.effective_message,
                f"Сейчас: {fmt_leads(s.leads)}.\n"
                "Пример: /remind 30 25 20 15 10 5 (минуты, от 1 до 1440) или /remind off",
            )
            return
        s.leads = leads[:12]
    storage.save(s)
    await reply(update.effective_message, f"{e('check')}  Напоминания: {fmt_leads(s.leads)}.")


async def cmd_restore(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    storage = svc(context).storage
    s = storage.get(update.effective_chat.id)
    arg = (context.args or [""])[0].lower()
    if arg in {"on", "да", "вкл"}:
        s.notify_restore = True
    elif arg in {"off", "нет", "выкл"}:
        s.notify_restore = False
    else:
        s.notify_restore = not s.notify_restore
    storage.save(s)
    state = "буду" if s.notify_restore else "не буду"
    await reply(update.effective_message, f"{e('check')}  {state.capitalize()} сообщать, когда по графику должен вернуться свет.")


async def cmd_digest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    storage = svc(context).storage
    s = storage.get(update.effective_chat.id)
    arg = (context.args or [""])[0].lower()
    if arg in {"off", "нет", "выкл"}:
        s.digest_time = None
    else:
        m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", arg)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            await reply(update.effective_message, "Пример: /digest 08:00 или /digest off")
            return
        s.digest_time = f"{int(m.group(1)):02d}:{m.group(2)}"
    storage.save(s)
    text = (
        f"{e('check')}  Утренняя сводка в {s.digest_time}."
        if s.digest_time
        else f"{e('check')}  Утренняя сводка выключена."
    )
    await reply(update.effective_message, text)


async def set_enabled(update: Update, context: ContextTypes.DEFAULT_TYPE, enabled: bool) -> None:
    storage = svc(context).storage
    s = storage.get(update.effective_chat.id)
    s.enabled = enabled
    storage.save(s)
    text = "🔔 Уведомления включены." if enabled else "🔕 Уведомления на паузе. /resume — включить снова."
    await reply(update.effective_message, text)


async def cmd_pause(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await set_enabled(update, context, False)


async def cmd_resume(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await set_enabled(update, context, True)


async def cmd_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = svc(context)
    s = services.storage.get(update.effective_chat.id)
    raw = await refresh(services)
    groups = available_groups(raw) if raw else []
    arg = (context.args or [""])[0].replace(",", ".").strip()
    if arg and "." not in arg:
        arg = f"{arg}.1"
    if not arg or (groups and arg not in groups):
        listed = ", ".join(groups) if groups else "нет данных"
        await reply(
            update.effective_message,
            f"Текущая очередь: <b>{escape(s.grp or 'не задана')}</b>.\n"
            f"Пример: /group 3.1\nДоступные группы: {listed}",
        )
        return
    gs = parse_group(raw, arg) if raw else None
    s.grp = arg
    s.house_id = None
    s.day_sigs = gs.signatures() if gs else {}
    services.storage.save(s)
    await reply(
        update.effective_message,
        f"{e('check')}  Очередь: <b>{escape(arg)}</b>",
        reply_markup=reply_menu(update, svc(context)),
    )
    await cmd_now(update, context)


# --- address setup -------------------------------------------------------------------------


async def cmd_address(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args or [])
    if text:
        await setup_address(update.effective_message, context, text)
        return
    context.user_data["awaiting_address"] = True
    await reply(update.effective_message, ADDRESS_PROMPT)


async def setup_address(message: Message, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    context.user_data.pop("awaiting_address", None)
    parsed = parse_address(text)
    if parsed is None:
        await reply(message, ADDRESS_PROMPT_AGAIN)
        return
    yasno = svc(context).yasno
    try:
        streets = await find_streets(yasno, parsed.street, parsed.kind)
    except YasnoError:
        await reply(message, "😕 YASNO сейчас не отвечает. Попробуйте ещё раз через пару минут.")
        return
    if not streets:
        await reply(
            message,
            f"Не нашёл улицу «{escape(parsed.street)}» в Киеве. Попробуйте написать по-украински, "
            "как в YASNO, например <i>Старосільська</i>.",
        )
        return
    if len(streets) > 1:
        context.user_data["pending_house"] = parsed.house
        context.user_data["streets"] = {s.id: s.name for s in streets}
        buttons = [[InlineKeyboardButton(s.name, callback_data=f"st:{s.id}")] for s in streets[:10]]
        await reply(message, "Нашёл несколько улиц, выберите вашу:", reply_markup=InlineKeyboardMarkup(buttons))
        return
    await choose_house(message, context, streets[0], parsed.house)


async def choose_house(message: Message, context: ContextTypes.DEFAULT_TYPE, street: Street, house: str) -> None:
    yasno = svc(context).yasno
    try:
        match = await find_houses(yasno, street.id, house)
        if match.exact:
            group = await yasno.get_group(street.id, match.exact.id)
            await save_address(message, context, street, match.exact.id, match.exact.name, group)
            return
        options = [(h, await yasno.get_group(street.id, h.id)) for h in match.candidates]
    except YasnoError:
        await reply(message, "😕 YASNO сейчас не отвечает. Попробуйте ещё раз через пару минут.")
        return

    context.user_data["street_names"] = {street.id: street.name}
    context.user_data["houses"] = {h.id: h.name for h, _ in options}
    buttons = [
        [InlineKeyboardButton(f"дом {h.name} → группа {g}", callback_data=f"hs:{street.id}:{h.id}")]
        for h, g in options
    ]
    buttons.append([InlineKeyboardButton("Указать очередь вручную", callback_data="manual")])
    text = (
        f"{e('warn')} Дома <b>{escape(house)}</b> на «{escape(street.name)}» нет в базе YASNO.\n"
        if options
        else f"{e('cross')} На «{escape(street.name)}» не нашёл дом <b>{escape(house)}</b>.\n"
    )
    if options:
        text += (
            "Выберите ближайший дом — у соседних корпусов очередь часто совпадает, но не всегда. "
            "Точную очередь можно проверить в приложении YASNO или на сайте ДТЭК КЭМ "
            "(dtek-kem.com.ua/ua/shutdowns), а затем задать её командой /group."
        )
    await reply(message, text, reply_markup=InlineKeyboardMarkup(buttons))


async def save_address(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    street: Street,
    house_id: int,
    house_name: str,
    group: str,
) -> None:
    services = svc(context)
    s = services.storage.get(message.chat_id)
    s.street_id, s.street_name = street.id, street.name
    s.house_id, s.house_name = house_id, house_name
    s.grp = group
    raw = await refresh(services)
    gs = parse_group(raw, group) if raw else None
    s.day_sigs = gs.signatures() if gs else {}
    services.storage.save(s)

    text = (
        f"{e('check')}  {escape(street.name)}, <b>{escape(house_name)}</b>\n"
        f"{e('bolt')} очередь <code>{escape(group)}</code> {e('star')}"
    )
    if gs:
        now = datetime.now(KYIV)
        text += f"\n\n{format_status_card(gs, now)}"
    text += f"\n\n{e('clock')}  {fmt_leads(s.leads)}"
    await reply(message, text, reply_markup=menu_keyboard(services, chat_id=message.chat_id))


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    message = query.message
    services = svc(context)

    if data == "addr":
        context.user_data["awaiting_address"] = True
        await reply(message, ADDRESS_PROMPT)
    elif data == "manual":
        await reply(
            message,
            "Узнайте свою очередь в приложении YASNO или на сайте ДТЭК КЭМ "
            "(dtek-kem.com.ua/ua/shutdowns) и отправьте её командой, например: /group 3.1",
        )
    elif data.startswith("t:"):
        s = services.storage.get(message.chat_id)
        if data == "t:enabled":
            s.enabled = not s.enabled
        elif data == "t:restore":
            s.notify_restore = not s.notify_restore
        services.storage.save(s)
        await query.edit_message_text(
            settings_text(s),
            parse_mode=ParseMode.HTML,
            reply_markup=settings_keyboard(s, services, chat_id=message.chat_id),
        )
    elif data.startswith("st:"):
        street_id = int(data.split(":")[1])
        house = context.user_data.get("pending_house")
        name = context.user_data.get("streets", {}).get(street_id)
        if not house or not name:
            await reply(message, ADDRESS_PROMPT)
            return
        await choose_house(message, context, Street(street_id, name), house)
    elif data.startswith("hs:"):
        _, street_id, house_id = data.split(":")
        street_name = context.user_data.get("street_names", {}).get(int(street_id), "улица")
        house_name = context.user_data.get("houses", {}).get(int(house_id), "?")
        try:
            group = await services.yasno.get_group(int(street_id), int(house_id))
        except YasnoError:
            await reply(message, "😕 YASNO сейчас не отвечает. Попробуйте ещё раз через пару минут.")
            return
        await save_address(message, context, Street(int(street_id), street_name), int(house_id), house_name, group)


# --- start / help / text -------------------------------------------------------------------


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = svc(context)
    s = services.storage.get(update.effective_chat.id)
    # Always persist chat row so address survives restarts (needs Railway Volume на /app/data).
    services.storage.save(s)
    services.bot = context.bot
    await ensure_webapp_menu_button(context.bot, services, update.effective_chat.id, force=True)
    await ensure_webapp_menu_button(context.bot, services, None, force=True)
    note = ""
    if not effective_webapp_url(services):
        note = (
            f"\n\n{e('warn')} Чтобы слева было <b>График</b> вместо «Меню»: "
            f"Railway → Networking → Generate Domain, переменная "
            f"<code>WEBAPP_URL=https://….up.railway.app</code>, затем снова /start."
        )
    await reply(
        update.effective_message,
        HELP + note,
        reply_markup=reply_menu(update, services),
    )
    if s.grp:
        await cmd_now(update, context)
        return
    default = services.config.default_address
    await reply(
        update.effective_message,
        f"🔎  Ищу очередь для\n<code>{escape(default)}</code>…",
    )
    await setup_address(update.effective_message, context, default)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await reply(update.effective_message, HELP, reply_markup=reply_menu(update, svc(context)))


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.effective_message.text or "").strip()
    routes = {
        BTN_NOW: cmd_now,
        BTN_TODAY: cmd_today,
        BTN_TOMORROW: cmd_tomorrow,
        BTN_SETTINGS: cmd_settings,
        # labels with unicode fallback when premium icons are off
        f"{fallback('bolt')} {BTN_NOW}": cmd_now,
        f"{fallback('calendar')} {BTN_TODAY}": cmd_today,
        f"{fallback('calendar2')} {BTN_TOMORROW}": cmd_tomorrow,
        f"{fallback('gear')} {BTN_SETTINGS}": cmd_settings,
        # legacy keyboards
        "⚡ Сейчас": cmd_now,
        "⚡️ Сейчас": cmd_now,
        "📅 Сегодня": cmd_today,
        "📆 Завтра": cmd_tomorrow,
        "📅 Завтра": cmd_tomorrow,
        "⚙️ Настройки": cmd_settings,
    }
    if text in routes:
        await routes[text](update, context)
    elif context.user_data.get("awaiting_address") or parse_address(text):
        await setup_address(update.effective_message, context, text)
    else:
        await reply(
            update.effective_message,
            "Не понял 🙂 Нажмите кнопку внизу или /help.",
            reply_markup=reply_menu(update, svc(context)),
        )


# --- background jobs -----------------------------------------------------------------------


async def send(context: ContextTypes.DEFAULT_TYPE, s: ChatSettings, text: str) -> None:
    try:
        await context.bot.send_message(s.chat_id, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    except Forbidden:
        log.info("Chat %s blocked the bot, pausing notifications", s.chat_id)
        s.enabled = False
        svc(context).storage.save(s)
    except TelegramError:
        log.exception("Failed to send a message to %s", s.chat_id)


async def poll_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    services = svc(context)
    raw = await refresh(services, force=True)
    if raw is None:
        return
    now = datetime.now(KYIV)
    for s in services.storage.all():
        if not s.grp:
            continue
        gs = parse_group(raw, s.grp)
        if gs is None:
            continue
        new = gs.signatures()
        old = s.day_sigs
        changed = []
        if old:
            for d in gs.days:
                key = d.day.isoformat()
                if key in old and old[key] != new[key]:
                    changed.append((d, old[key]))
                elif key not in old and d.published:
                    changed.append((d, ""))
        s.day_sigs = new
        services.storage.save(s)
        if not changed or not s.enabled:
            continue
        parts = []
        for d, before in changed:
            was_waiting = before == "" or before.startswith("WaitingForSchedule|")
            title = "Опубликован график" if was_waiting and d.published else "График обновился"
            parts.append(format_schedule_update(title, gs, d.day, now))
        await send(context, s, "\n\n".join(parts))


async def tick_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    services = svc(context)
    raw = services.raw
    if raw is None:
        return
    now = datetime.now(KYIV)
    for s in services.storage.all():
        if not s.grp or not s.enabled:
            continue
        gs = parse_group(raw, s.grp)
        if gs is None:
            continue
        sent = services.storage.sent_keys(s.chat_id)
        for notice in due_notices(outages(gs), s.leads, now, sent, s.notify_restore):
            services.storage.mark_sent(s.chat_id, notice.keys)
            await send(context, s, format_notice(notice, now))
        if s.digest_time:
            hh, mm = map(int, s.digest_time.split(":"))
            at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            key = f"digest:{now.date().isoformat()}"
            if at <= now < at + timedelta(minutes=30) and key not in sent:
                services.storage.mark_sent(s.chat_id, [key])
                await send(context, s, format_digest(gs, now))


async def group_check_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    services = svc(context)
    services.storage.purge_sent()
    for s in services.storage.all():
        if s.street_id is None or s.house_id is None:
            continue
        try:
            group = await services.yasno.get_group(s.street_id, s.house_id)
        except YasnoError:
            return
        if group == s.grp:
            continue
        old = s.grp
        s.grp = group
        gs = parse_group(services.raw, group) if services.raw else None
        s.day_sigs = gs.signatures() if gs else {}
        services.storage.save(s)
        if s.enabled:
            await send(context, s, format_group_change(old, group, gs, datetime.now(KYIV)))


# --- wiring --------------------------------------------------------------------------------


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.exception("Unhandled error", exc_info=context.error)


def build_application(config: Config) -> Application:
    if not config.token:
        raise SystemExit(
            "Не задан TELEGRAM_BOT_TOKEN. Создайте бота у @BotFather и положите токен в .env "
            "(см. .env.example). Проверить график без Telegram: python -m svitlo_bot check"
        )
    services = Services(config, Storage(config.db_path), YasnoClient(config.region_id, config.dso_id))

    async def post_init(app: Application) -> None:
        # Never let menu/commands setup kill the whole process — bot must keep polling.
        services.bot = app.bot
        try:
            await app.bot.set_my_commands(COMMANDS)
        except TelegramError:
            log.exception("set_my_commands failed")
        await ensure_webapp_menu_button(app.bot, services, None, force=True)
        if not effective_webapp_url(services):
            log.warning(
                "WEBAPP_URL пуст — слева «Меню». URL подхватится сам после первого "
                "HTTPS-запроса к публичному домену Railway, либо задайте WEBAPP_URL."
            )
        await refresh(services, force=True)

    async def post_shutdown(app: Application) -> None:
        await services.yasno.aclose()
        services.storage.close()

    app = (
        ApplicationBuilder()
        .token(config.token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.bot_data["svc"] = services
    services.bot = app.bot

    app.add_handler(TypeHandler(Update, gate), group=-1)
    for name, handler in {
        "start": cmd_start, "help": cmd_help, "app": cmd_app, "now": cmd_now, "today": cmd_today,
        "tomorrow": cmd_tomorrow, "address": cmd_address, "group": cmd_group,
        "remind": cmd_remind, "restore": cmd_restore, "digest": cmd_digest,
        "pause": cmd_pause, "resume": cmd_resume, "settings": cmd_settings,
    }.items():
        app.add_handler(CommandHandler(name, handler))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)

    jobs = app.job_queue
    jobs.run_repeating(poll_job, interval=config.poll_interval, first=10, name="poll")
    jobs.run_repeating(tick_job, interval=30, first=15, name="tick")
    jobs.run_repeating(group_check_job, interval=GROUP_RECHECK, first=120, name="group-check")
    return app
