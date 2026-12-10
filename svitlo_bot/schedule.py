"""Turning raw YASNO slots into outage intervals, reminders and human-readable text."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from .emoji import _IDS as EMOJI_IDS
from .emoji import e

KYIV = ZoneInfo("Europe/Kyiv")

STATUS_SCHEDULE = "ScheduleApplies"
STATUS_WAITING = "WaitingForSchedule"
STATUS_EMERGENCY = "EmergencyShutdowns"

STATUS_TEXT = {
    STATUS_SCHEDULE: "действует график отключений",
    STATUS_WAITING: "график ещё не опубликован",
    STATUS_EMERGENCY: "аварийные отключения, графики не действуют",
}

SLOT_ON = "NotPlanned"
SLOT_DEFINITE = "Definite"

WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


@dataclass(frozen=True)
class Slot:
    start: int  # minutes since local midnight
    end: int
    type: str

    @property
    def is_outage(self) -> bool:
        return self.type != SLOT_ON


@dataclass(frozen=True)
class DaySchedule:
    day: date
    status: str
    slots: tuple[Slot, ...]

    @property
    def published(self) -> bool:
        return self.status == STATUS_SCHEDULE or any(s.is_outage for s in self.slots)

    def signature(self) -> str:
        parts = [f"{s.start}-{s.end}-{s.type}" for s in self.slots if s.is_outage]
        return f"{self.status}|{','.join(parts)}"


@dataclass(frozen=True)
class Outage:
    start: datetime
    end: datetime
    definite: bool = True
    # True when the interval runs into a day whose schedule is not known yet,
    # so the real end time may be later than `end`.
    open_end: bool = False

    @property
    def duration(self) -> timedelta:
        return self.end - self.start


@dataclass(frozen=True)
class GroupSchedule:
    group: str
    days: tuple[DaySchedule, ...]
    updated_on: datetime | None

    def day(self, d: date) -> DaySchedule | None:
        return next((x for x in self.days if x.day == d), None)

    def signatures(self) -> dict[str, str]:
        return {d.day.isoformat(): d.signature() for d in self.days}


def _parse_date(value: str) -> date:
    return datetime.fromisoformat(value).date()


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def parse_group(raw: dict[str, Any], group: str) -> GroupSchedule | None:
    data = raw.get(group)
    if not isinstance(data, dict):
        return None
    days = []
    for key in ("today", "tomorrow"):
        day = data.get(key)
        if not isinstance(day, dict) or not day.get("date"):
            continue
        slots = tuple(
            Slot(int(s["start"]), int(s["end"]), str(s.get("type", SLOT_DEFINITE)))
            for s in day.get("slots") or []
        )
        days.append(DaySchedule(_parse_date(day["date"]), str(day.get("status", "")), slots))
    days.sort(key=lambda d: d.day)
    return GroupSchedule(group, tuple(days), _parse_dt(data.get("updatedOn")))


def available_groups(raw: dict[str, Any]) -> list[str]:
    def key(g: str) -> tuple[int, ...]:
        try:
            return tuple(int(p) for p in g.split("."))
        except ValueError:
            return (10**6,)

    return sorted((g for g, v in raw.items() if isinstance(v, dict)), key=key)


def _at(d: date, minutes: int, tz: ZoneInfo) -> datetime:
    # Slots are wall-clock minutes; aware datetime arithmetic with zoneinfo is wall-clock too.
    return datetime.combine(d, time(0), tzinfo=tz) + timedelta(minutes=minutes)


def outages(gs: GroupSchedule, tz: ZoneInfo = KYIV) -> list[Outage]:
    known_days = {d.day for d in gs.days if d.published}
    result: list[Outage] = []
    for d in gs.days:
        if d.status == STATUS_EMERGENCY:
            continue
        for s in sorted(d.slots, key=lambda s: s.start):
            if not s.is_outage or s.end <= s.start:
                continue
            open_end = s.end >= 1440 and (d.day + timedelta(days=1)) not in known_days
            item = Outage(_at(d.day, s.start, tz), _at(d.day, s.end, tz), s.type == SLOT_DEFINITE, open_end)
            prev = result[-1] if result else None
            if prev and prev.end >= item.start and prev.definite == item.definite:
                result[-1] = Outage(prev.start, max(prev.end, item.end), prev.definite, item.open_end)
            else:
                result.append(item)
    return result


def current_outage(items: list[Outage], now: datetime) -> Outage | None:
    return next((o for o in items if o.start <= now < o.end), None)


def next_outage(items: list[Outage], now: datetime) -> Outage | None:
    return next((o for o in items if o.start > now), None)


# --- notifications -------------------------------------------------------------------------

RESTORE_LEAD = timedelta(minutes=5)
RESTORE_WINDOW = timedelta(minutes=15)


@dataclass(frozen=True)
class Notice:
    kind: str  # "off" | "on_soon" | "on"
    outage: Outage
    keys: tuple[str, ...]


def due_notices(
    items: list[Outage],
    leads: list[int],
    now: datetime,
    already_sent: set[str],
    notify_restore: bool = True,
) -> list[Notice]:
    """Reminders that should be sent at `now`.

    If several lead times are due at once (e.g. the bot was offline), only one message is
    produced, but all of their keys are returned so none of them fires later.
    """
    notices: list[Notice] = []
    for o in items:
        if o.start > now and leads:
            stamp = o.start.isoformat()
            due = [f"off:{stamp}:{lead}" for lead in leads if o.start - timedelta(minutes=lead) <= now]
            unsent = tuple(k for k in due if k not in already_sent)
            if unsent:
                notices.append(Notice("off", o, unsent))
        if notify_restore and not o.open_end:
            stamp = o.end.isoformat()
            # T-5…T: "Свет скоро" (ещё до включения)
            if o.end - RESTORE_LEAD <= now < o.end:
                key = f"onsoon:{stamp}"
                if key not in already_sent:
                    notices.append(Notice("on_soon", o, (key,)))
            # T…T+15: свет уже должен быть (не «скоро»)
            if o.end <= now < o.end + RESTORE_WINDOW:
                key = f"on:{stamp}"
                if key not in already_sent:
                    notices.append(Notice("on", o, (key,)))
    return notices


# --- formatting ----------------------------------------------------------------------------
# Telegram has no custom fonts — only bold / italic / underline / blockquote / code.
# Prefer bold+italic hierarchy; avoid ASCII bars and heavy monospace.

_ICON_KEYS = set(EMOJI_IDS)


def fmt_duration(delta: timedelta) -> str:
    minutes = max(0, round(delta.total_seconds() / 60))
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{h} ч {m} мин"
    if h:
        return f"{h} ч"
    return f"{m} мин"


def fmt_hm(dt: datetime, day: date | None = None) -> str:
    if day is not None and dt.date() > day and dt.time() == time(0):
        return "24:00"
    return dt.strftime("%H:%M")


def fmt_day_label(d: date, today: date) -> str:
    prefix = {0: "Сегодня", 1: "Завтра", -1: "Вчера"}.get((d - today).days)
    base = f"{WEEKDAYS[d.weekday()]}, {d.strftime('%d.%m')}"
    return f"{prefix} · {base}" if prefix else base.capitalize()


def fmt_when(dt: datetime, now: datetime) -> str:
    delta_days = (dt.date() - now.date()).days
    day = {0: "сегодня", 1: "завтра"}.get(delta_days, dt.strftime("%d.%m"))
    return f"{day} в {dt.strftime('%H:%M')}"


def _time(text: str) -> str:
    """Time range in bold — cleaner than monospace for reading."""
    return f"<b>{escape(text)}</b>"


def _icon(name: str) -> str:
    return e(name) if name in _ICON_KEYS else name


def _head(icon: str, title: str, meta: str | None = None) -> str:
    line = f"{_icon(icon)}  <b>{title}</b>"
    if meta:
        line += f"\n<i>{meta}</i>"
    return line


def _quote(body: str) -> str:
    # Telegram blockquote: one visual card, soft left rule — looks more “designed”
    return f"<blockquote>{body}</blockquote>"


def _slot_line(start: datetime, end: datetime, d: date, now: datetime, definite: bool) -> str:
    span = f"{fmt_hm(start)} – {fmt_hm(end, d)}"
    dur = fmt_duration(end - start)
    if start <= now < end:
        return f"{e('live')}  {_time(span)}\n     <b>сейчас</b> · {dur}"
    if end <= now and now.date() >= d:
        return f"{e('check')}  {_time(span)}  ·  <i>{dur}</i>"
    if not definite:
        return f"{e('warn_soft')}  {_time(span)}  ·  {dur}  <i>возможно</i>"
    if start > now and (start.date() == now.date() or start - now < timedelta(hours=18)):
        return f"{e('storm')}  {_time(span)}  ·  {dur}\n     через {fmt_duration(start - now)}"
    return f"{e('storm')}  {_time(span)}  ·  {dur}"


def format_day(gs: GroupSchedule, d: date, now: datetime, tz: ZoneInfo = KYIV, *, show_past: bool = False) -> str:
    day = gs.day(d)
    head = _head("calendar", fmt_day_label(d, now.date()), f"очередь {escape(gs.group)}")
    if day is None:
        return f"{head}\n<i>нет данных</i>"
    if day.status == STATUS_EMERGENCY:
        return f"{head}\n{e('siren')}  <b>Авария</b> — графики не действуют"
    if not day.published:
        return f"{head}\n{e('hourglass')}  график ещё не вышел"

    day_start = _at(d, 0, tz)
    day_end = _at(d, 1440, tz)
    items = [o for o in outages(gs, tz) if o.start < day_end and o.end > day_start]
    if not items:
        return f"{head}\n{e('star')}  <i>отключений нет</i>"

    total = timedelta()
    visible: list[str] = []
    past_n = 0
    for o in items:
        start, end = max(o.start, day_start), min(o.end, day_end)
        total += end - start
        done = end <= now and now.date() >= d
        if done and not show_past:
            past_n += 1
            continue
        visible.append(_slot_line(start, end, d, now, o.definite))

    body_parts = []
    if past_n:
        body_parts.append(f"<i>прошло слотов: {past_n}</i>")
    body_parts.extend(visible)
    body_parts.append(f"{e('zzz')}  без света за сутки — <b>{fmt_duration(total)}</b>")
    return f"{head}\n{_quote(chr(10).join(body_parts))}"


def format_now(gs: GroupSchedule, now: datetime, tz: ZoneInfo = KYIV) -> str:
    today = gs.day(now.date())
    meta = f"очередь {escape(gs.group)} · {now.strftime('%H:%M')}"
    if today and today.status == STATUS_EMERGENCY:
        return f"{_head('siren', 'Авария', meta)}\nграфики не применяются"

    items = outages(gs, tz)
    cur = current_outage(items, now)
    if cur:
        if cur.open_end:
            detail = f"минимум до {fmt_when(cur.end, now)}\n<i>график на завтра ещё не вышел</i>"
        else:
            detail = f"до {fmt_when(cur.end, now)}\nосталось <b>{fmt_duration(cur.end - now)}</b>"
        kind = "" if cur.definite else " · возможно"
        return f"{_head('zzz', 'Света нет' + kind, meta)}\n{_quote(detail)}"

    nxt = next_outage(items, now)
    if nxt:
        kind = "возможное" if not nxt.definite else "следующее"
        detail = (
            f"{kind} через <b>{fmt_duration(nxt.start - now)}</b>\n"
            f"{_time(fmt_when(nxt.start, now))} → {_time(fmt_hm(nxt.end, nxt.start.date()))}"
        )
        return f"{_head('green', 'Свет есть', meta)}\n{_quote(detail)}"

    published = [d for d in gs.days if d.published and d.day >= now.date()]
    last = max((d.day for d in published), default=now.date())
    until = "завтра" if last > now.date() else "конца дня"
    return f"{_head('green', 'Свет есть', meta)}\n{e('star')}  <i>отключений нет до {until}</i>"


def format_status_card(gs: GroupSchedule, now: datetime, tz: ZoneInfo = KYIV) -> str:
    return f"{format_now(gs, now, tz)}\n\n{format_day(gs, now.date(), now, tz)}"


def format_notice(n: Notice, now: datetime) -> str:
    o = n.outage
    if n.kind in {"on", "on_soon"}:
        hm = _time(fmt_hm(o.end, o.start.date()))
        if n.kind == "on_soon" or now < o.end:
            left = fmt_duration(o.end - now)
            body = f"{e('idea')}  по графику в {hm}  ·  через <b>{left}</b>"
            return f"{_head('sparkles', 'Свет скоро')}\n{_quote(body)}"
        late = now - o.end
        if late < timedelta(minutes=1):
            body = f"{e('idea')}  по графику сейчас · {hm}"
        else:
            body = f"{e('idea')}  по графику с {hm}  ·  уже <b>{fmt_duration(late)}</b>"
        return f"{_head('sparkles', 'Свет должен быть')}\n{_quote(body)}"
    kind = "Отключение" if o.definite else "Возможное отключение"
    left = fmt_duration(o.start - now)
    if o.open_end:
        window = f"минимум {fmt_duration(o.duration)}"
    else:
        window = (
            f"{_time(fmt_hm(o.start, o.start.date()) + ' → ' + fmt_hm(o.end, o.start.date()))}"
            f" · {fmt_duration(o.duration)}"
        )
    body = (
        f"{e('clock')}  через <b>{left}</b> · {fmt_when(o.start, now)}\n"
        f"{e('storm')}  {window}\n"
        f"{e('battery')}  зарядите телефон"
    )
    return f"{_head('boom', kind)}\n{_quote(body)}"


def format_digest(gs: GroupSchedule, now: datetime, tz: ZoneInfo = KYIV) -> str:
    parts = [
        _head("sunrise", "Доброе утро", f"очередь {escape(gs.group)}"),
        "",
        format_now(gs, now, tz),
        "",
        format_day(gs, now.date(), now, tz),
    ]
    tomorrow = gs.day(now.date() + timedelta(days=1))
    if tomorrow and tomorrow.published:
        parts.extend(["", format_day(gs, tomorrow.day, now, tz)])
    return "\n".join(parts)


def format_schedule_update(title: str, gs: GroupSchedule, d: date, now: datetime) -> str:
    return f"{_head('announce', title)}\n{format_day(gs, d, now)}"


def format_group_change(old: str | None, new: str, gs: GroupSchedule | None, now: datetime) -> str:
    body = f"{escape(old or '—')}  {e('swap')}  <b>{escape(new)}</b>"
    text = f"{_head('swap', 'Очередь')}\n{_quote(body)}"
    if gs:
        text += "\n\n" + format_day(gs, now.date(), now)
    return text


def status_text(status: str) -> str:
    return STATUS_TEXT.get(status, status or "неизвестно")


def _hm_minutes(minutes: int) -> str:
    if minutes >= 1440:
        return "24:00"
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def schedule_payload(
    gs: GroupSchedule,
    now: datetime,
    *,
    address: str | None = None,
    tz: ZoneInfo = KYIV,
) -> dict[str, Any]:
    """JSON-friendly schedule for the Telegram Mini App."""
    items = outages(gs, tz)
    cur = current_outage(items, now)
    nxt = next_outage(items, now)
    today = gs.day(now.date())
    emergency = bool(today and today.status == STATUS_EMERGENCY)

    if emergency:
        status = {
            "has_light": None,
            "state": "emergency",
            "title": "Авария",
            "detail": "графики не применяются",
            "until": None,
            "next_start": None,
        }
    elif cur:
        status = {
            "has_light": False,
            "state": "outage",
            "title": "Света нет" if cur.definite else "Возможное отключение",
            "detail": (
                f"минимум до {fmt_when(cur.end, now)}"
                if cur.open_end
                else f"до {fmt_when(cur.end, now)} · осталось {fmt_duration(cur.end - now)}"
            ),
            "until": cur.end.isoformat(),
            "next_start": None,
        }
    elif nxt:
        status = {
            "has_light": True,
            "state": "light",
            "title": "Свет есть",
            "detail": f"следующее через {fmt_duration(nxt.start - now)} · {fmt_when(nxt.start, now)}",
            "until": nxt.start.isoformat(),
            "next_start": nxt.start.isoformat(),
        }
    else:
        status = {
            "has_light": True,
            "state": "light",
            "title": "Свет есть",
            "detail": "отключений по графику пока нет",
            "until": None,
            "next_start": None,
        }

    days = []
    for d in gs.days:
        slots = [
            {
                "start": s.start,
                "end": s.end,
                "type": s.type,
                "outage": s.is_outage,
                "start_hm": _hm_minutes(s.start),
                "end_hm": _hm_minutes(s.end),
            }
            for s in d.slots
        ]
        days.append(
            {
                "date": d.day.isoformat(),
                "label": fmt_day_label(d.day, now.date()),
                "status": d.status,
                "status_text": status_text(d.status),
                "published": d.published,
                "slots": slots,
            }
        )

    return {
        "address": address,
        "group": gs.group,
        "now": now.isoformat(),
        "now_hm": now.strftime("%H:%M"),
        "now_minutes": now.hour * 60 + now.minute,
        "status": status,
        "days": days,
        "updated_on": gs.updated_on.isoformat() if gs.updated_on else None,
    }
