"""Turning raw YASNO slots into outage intervals, reminders and human-readable text."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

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
    return f"{prefix}, {base}" if prefix else base.capitalize()


def fmt_when(dt: datetime, now: datetime) -> str:
    delta_days = (dt.date() - now.date()).days
    day = {0: "сегодня", 1: "завтра"}.get(delta_days, dt.strftime("%d.%m"))
    return f"{day} в {dt.strftime('%H:%M')}"


def format_day(gs: GroupSchedule, d: date, now: datetime, tz: ZoneInfo = KYIV) -> str:
    day = gs.day(d)
    title = f"📅 <b>{fmt_day_label(d, now.date())}</b> — группа {escape(gs.group)}"
    if day is None:
        return f"{title}\nДанных на этот день пока нет."
    lines = [title]
    if day.status == STATUS_EMERGENCY:
        lines.append("🚨 Аварийные отключения — графики не действуют, свет могут отключить в любой момент.")
        return "\n".join(lines)
    if not day.published:
        lines.append("⏳ График на этот день ещё не опубликован. Пришлю, как только появится.")
        return "\n".join(lines)

    day_start = _at(d, 0, tz)
    day_end = _at(d, 1440, tz)
    items = [o for o in outages(gs, tz) if o.start < day_end and o.end > day_start]
    if not items:
        lines.append("🟢 Отключений не запланировано.")
        return "\n".join(lines)

    total = timedelta()
    for o in items:
        start, end = max(o.start, day_start), min(o.end, day_end)
        total += end - start
        mark = "🔴" if o.definite else "🟡"
        note = "" if o.definite else " (возможно)"
        if o.start <= now < o.end:
            note += " ← сейчас"
        elif o.end <= now:
            mark = "▫️"
        lines.append(f"{mark} {fmt_hm(start)}–{fmt_hm(end, d)} ({fmt_duration(end - start)}){note}")
    lines.append(f"Без света за сутки: <b>{fmt_duration(total)}</b>")
    return "\n".join(lines)


def format_now(gs: GroupSchedule, now: datetime, tz: ZoneInfo = KYIV) -> str:
    today = gs.day(now.date())
    if today and today.status == STATUS_EMERGENCY:
        return "🚨 Сейчас действуют <b>аварийные отключения</b> — графики не применяются."
    items = outages(gs, tz)
    cur = current_outage(items, now)
    if cur:
        if cur.open_end:
            end = f"минимум до {fmt_when(cur.end, now)} (график на следующий день ещё не вышел)"
        else:
            end = f"до {fmt_when(cur.end, now)}, осталось {fmt_duration(cur.end - now)}"
        kind = "по графику" if cur.definite else "возможно"
        return f"🔴 Сейчас света нет ({kind}) — {end}."
    nxt = next_outage(items, now)
    text = "🟢 Сейчас свет по графику есть."
    if nxt:
        kind = "" if nxt.definite else " (возможное)"
        text += (
            f"\nСледующее отключение{kind}: <b>{fmt_when(nxt.start, now)}</b> "
            f"(через {fmt_duration(nxt.start - now)}), до {fmt_hm(nxt.end, nxt.start.date())}."
        )
    else:
        published = [d for d in gs.days if d.published and d.day >= now.date()]
        last = max((d.day for d in published), default=now.date())
        text += f"\nПо известным графикам отключений нет до конца {'завтрашнего дня' if last > now.date() else 'дня'}."
    return text


def format_notice(n: Notice, now: datetime) -> str:
    o = n.outage
    if n.kind == "on":
        return f"💡 По графику свет должен вернуться сейчас ({fmt_hm(o.end, o.start.date())})."
    kind = "отключение" if o.definite else "возможное отключение"
    if o.open_end:
        end = f"минимум {fmt_duration(o.duration)}, время включения уточнится"
    else:
        end = f"до {fmt_hm(o.end, o.start.date())}, {fmt_duration(o.duration)}"
    return (
        f"⚠️ Через <b>{fmt_duration(o.start - now)}</b> {kind} света "
        f"({fmt_when(o.start, now)}, {end}).\n"
        "Зарядите телефон и павербанки 🔋"
    )


def status_text(status: str) -> str:
    return STATUS_TEXT.get(status, status or "неизвестно")
