"""Turning raw YASNO slots into outage intervals, reminders and human-readable text."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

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

RESTORE_WINDOW = timedelta(minutes=15)


@dataclass(frozen=True)
class Notice:
    kind: str  # "off" | "on"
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
        if notify_restore and not o.open_end and o.end <= now < o.end + RESTORE_WINDOW:
            key = f"on:{o.end.isoformat()}"
            if key not in already_sent:
                notices.append(Notice("on", o, (key,)))
    return notices


# --- formatting ----------------------------------------------------------------------------

RULE = "━━━━━━━━━━━━━━━━━━━━"
RULE_LIGHT = "┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈"
BAR_WIDTH = 24  # one cell ≈ 1 hour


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
    base = f"{WEEKDAYS[d.weekday()]} {d.strftime('%d.%m')}"
    return f"{prefix} · {base}" if prefix else base.capitalize()


def fmt_when(dt: datetime, now: datetime) -> str:
    delta_days = (dt.date() - now.date()).days
    day = {0: "сегодня", 1: "завтра"}.get(delta_days, dt.strftime("%d.%m"))
    return f"{day} в {dt.strftime('%H:%M')}"


def _code(text: str) -> str:
    return f"<code>{escape(text)}</code>"


def _header(icon: str, title: str, subtitle: str | None = None) -> str:
    """icon is an emoji.py key (e.g. 'bolt') or already-rendered markup."""
    mark = e(icon) if icon in {
        "bolt", "bolt_alt", "live", "red", "green", "warn", "warn_soft", "siren", "check",
        "sparkles", "fire", "idea", "bell", "calendar", "calendar_alt", "clock", "hourglass",
        "sunrise", "moon", "new_moon", "full_moon", "gear", "battery", "announce", "plug",
        "like", "swap",
    } else icon
    lines = [f"{mark}  <b>{title}</b>"]
    if subtitle:
        lines.append(f"<i>{subtitle}</i>")
    lines.append(RULE)
    return "\n".join(lines)


def _day_bar(items: list[Outage], d: date, now: datetime, tz: ZoneInfo) -> str:
    """Compact 24h strip: ░ light, █ outage, ◆ now."""
    cells = ["░"] * BAR_WIDTH
    day_start = _at(d, 0, tz)
    day_end = _at(d, 1440, tz)
    for o in items:
        start = max(o.start, day_start)
        end = min(o.end, day_end)
        if end <= start:
            continue
        a = int((start - day_start).total_seconds() // 3600)
        b = int(((end - day_start).total_seconds() + 3599) // 3600)
        for i in range(max(0, a), min(BAR_WIDTH, b)):
            cells[i] = "█"
    if now.date() == d:
        idx = min(BAR_WIDTH - 1, max(0, now.hour))
        cells[idx] = "◆"
    return _code("".join(cells))


def _slot_line(start: datetime, end: datetime, d: date, now: datetime, definite: bool) -> str:
    span = f"{fmt_hm(start)}–{fmt_hm(end, d)}"
    dur = fmt_duration(end - start)
    active = start <= now < end
    done = end <= now and now.date() >= d

    if active:
        return (
            f"{e('live')}  <b>{_code(span)}</b>  ·  {dur}\n"
            f"      <b>▸ сейчас без света</b>"
        )
    if done:
        return f"{e('check')}  {_code(span)}  ·  {dur}  <i>готово</i>"
    if definite:
        eta = f"через {fmt_duration(start - now)}" if start > now else ""
        tail = (
            f"\n      <i>{eta}</i>"
            if eta and (start.date() == now.date() or start - now < timedelta(hours=18))
            else ""
        )
        return f"{e('bolt')}  {_code(span)}  ·  {dur}{tail}"
    return f"{e('warn_soft')}  {_code(span)}  ·  {dur}  <i>возможно</i>"


def format_day(gs: GroupSchedule, d: date, now: datetime, tz: ZoneInfo = KYIV) -> str:
    day = gs.day(d)
    head = _header("calendar", fmt_day_label(d, now.date()), f"очередь {escape(gs.group)}")
    if day is None:
        return f"{head}\nДанных на этот день пока нет."
    if day.status == STATUS_EMERGENCY:
        return (
            f"{head}\n"
            f"{e('siren')}  <b>Аварийный режим</b>\n"
            "Графики не действуют — свет могут отключить в любой момент."
        )
    if not day.published:
        return (
            f"{head}\n"
            f"{e('hourglass')}  <b>График ещё не вышел</b>\n"
            "Пришлю сразу, как только YASNO опубликует."
        )

    day_start = _at(d, 0, tz)
    day_end = _at(d, 1440, tz)
    items = [o for o in outages(gs, tz) if o.start < day_end and o.end > day_start]
    if not items:
        return (
            f"{head}\n"
            f"{_day_bar([], d, now, tz)}\n"
            f"<i>00················12················24</i>\n\n"
            f"{e('sparkles')}  <b>Полный день со светом</b>\n"
            "Отключений не запланировано."
        )

    total = timedelta()
    lines = [
        head,
        _day_bar(items, d, now, tz),
        f"<i>█ отключение · ◆ сейчас · ░ свет</i>",
        "",
    ]
    for o in items:
        start, end = max(o.start, day_start), min(o.end, day_end)
        total += end - start
        lines.append(_slot_line(start, end, d, now, o.definite))
        lines.append("")
    light_h = max(0.0, 24.0 - total.total_seconds() / 3600)
    lines.append(RULE_LIGHT)
    lines.append(
        f"{e('new_moon')}  без света  <b>{fmt_duration(total)}</b>\n"
        f"{e('full_moon')}  со светом  <b>{fmt_duration(timedelta(hours=light_h))}</b>"
    )
    return "\n".join(lines).rstrip()


def format_now(gs: GroupSchedule, now: datetime, tz: ZoneInfo = KYIV) -> str:
    today = gs.day(now.date())
    if today and today.status == STATUS_EMERGENCY:
        return (
            f"{_header('bolt', 'Статус', f'очередь {escape(gs.group)}')}\n"
            f"{e('siren')}  <b>Аварийные отключения</b>\n"
            "Графики сейчас не применяются."
        )
    items = outages(gs, tz)
    cur = current_outage(items, now)
    head = _header("bolt", "Сейчас", f"очередь {escape(gs.group)} · {now.strftime('%H:%M')}")

    if cur:
        left = fmt_duration(cur.end - now)
        if cur.open_end:
            detail = (
                f"минимум до <b>{fmt_when(cur.end, now)}</b>\n"
                f"<i>{e('hourglass')} график на следующий день ещё не вышел</i>"
            )
        else:
            detail = (
                f"до <b>{fmt_when(cur.end, now)}</b>\n"
                f"{e('clock')}  осталось  <b>{left}</b>"
            )
        kind = "по графику" if cur.definite else "возможно"
        return (
            f"{head}\n"
            f"{e('live')}  <b>Света нет</b>\n"
            f"<i>{kind}</i>\n\n"
            f"{detail}"
        )

    nxt = next_outage(items, now)
    if nxt:
        kind = "возможное отключение" if not nxt.definite else "следующее отключение"
        return (
            f"{head}\n"
            f"{e('green')}  <b>Свет есть</b>\n\n"
            f"{e('bolt')}  {kind}\n"
            f"через  <b>{fmt_duration(nxt.start - now)}</b>\n"
            f"{_code(fmt_when(nxt.start, now))}  →  {_code(fmt_hm(nxt.end, nxt.start.date()))}"
        )

    published = [d for d in gs.days if d.published and d.day >= now.date()]
    last = max((d.day for d in published), default=now.date())
    until = "завтрашнего дня" if last > now.date() else "дня"
    return (
        f"{head}\n"
        f"{e('green')}  <b>Свет есть</b>\n\n"
        f"{e('sparkles')}  По известным графикам отключений нет\nдо конца {until}."
    )


def format_status_card(gs: GroupSchedule, now: datetime, tz: ZoneInfo = KYIV) -> str:
    """Full 'now' screen: live status + today's schedule."""
    return f"{format_now(gs, now, tz)}\n\n{format_day(gs, now.date(), now, tz)}"


def format_notice(n: Notice, now: datetime) -> str:
    o = n.outage
    if n.kind == "on":
        return (
            f"{_header('sparkles', 'Свет возвращается')}\n"
            f"{e('idea')}  По графику включение в  <b>{fmt_hm(o.end, o.start.date())}</b>\n\n"
            "Можно выключать фонарики."
        )
    kind = "Отключение света" if o.definite else "Возможное отключение"
    left = fmt_duration(o.start - now)
    if o.open_end:
        window = f"минимум  <b>{fmt_duration(o.duration)}</b>\nвремя включения уточнится"
    else:
        window = (
            f"{_code(fmt_hm(o.start, o.start.date()) + ' → ' + fmt_hm(o.end, o.start.date()))}\n"
            f"длительность  <b>{fmt_duration(o.duration)}</b>"
        )
    return (
        f"{_header('warn', kind)}\n"
        f"{e('clock')}  через  <b>{left}</b>\n"
        f"{fmt_when(o.start, now)}\n\n"
        f"{window}\n\n"
        f"{RULE_LIGHT}\n"
        f"{e('battery')}  Зарядите телефон и павербанки"
    )


def format_digest(gs: GroupSchedule, now: datetime, tz: ZoneInfo = KYIV) -> str:
    parts = [
        _header("sunrise", "Доброе утро", f"очередь {escape(gs.group)}"),
        format_now(gs, now, tz).split(RULE, 1)[-1].strip(),
        "",
        format_day(gs, now.date(), now, tz),
    ]
    tomorrow = gs.day(now.date() + timedelta(days=1))
    if tomorrow and tomorrow.published:
        parts.extend(["", format_day(gs, tomorrow.day, now, tz)])
    return "\n".join(parts)


def format_schedule_update(title: str, gs: GroupSchedule, d: date, now: datetime) -> str:
    return f"{_header('announce', title)}\n{format_day(gs, d, now)}"


def format_group_change(old: str | None, new: str, gs: GroupSchedule | None, now: datetime) -> str:
    text = (
        f"{_header('swap', 'Очередь изменилась')}\n"
        f"{_code(old or '—')}  →  <b>{escape(new)}</b>"
    )
    if gs:
        text += "\n\n" + format_day(gs, now.date(), now)
    return text


def status_text(status: str) -> str:
    return STATUS_TEXT.get(status, status or "неизвестно")
