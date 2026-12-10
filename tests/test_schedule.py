from datetime import datetime, timedelta

from svitlo_bot.schedule import (
    KYIV,
    due_notices,
    format_day,
    format_notice,
    format_now,
    outages,
    parse_group,
    schedule_payload,
)


def raw_group(today_slots, tomorrow_slots=None, tomorrow_status="WaitingForSchedule", today_status="ScheduleApplies"):
    def slots(items):
        return [{"start": s, "end": e, "type": t} for s, e, t in items]

    return {
        "3.1": {
            "today": {"slots": slots(today_slots), "date": "2026-12-09T00:00:00+02:00", "status": today_status},
            "tomorrow": {
                "slots": slots(tomorrow_slots or []),
                "date": "2026-12-10T00:00:00+02:00",
                "status": tomorrow_status,
            },
            "updatedOn": "2026-12-08T19:15:01+00:00",
        }
    }


TODAY = [(0, 90, "NotPlanned"), (90, 300, "Definite"), (300, 600, "NotPlanned"),
         (600, 1020, "Definite"), (1020, 1260, "NotPlanned"), (1260, 1440, "Definite")]


def at(h, m=0, day=9):
    return datetime(2026, 12, day, h, m, tzinfo=KYIV)


def test_outages_and_open_end_when_tomorrow_unknown():
    gs = parse_group(raw_group(TODAY), "3.1")
    items = outages(gs)
    assert [(o.start, o.end) for o in items] == [
        (at(1, 30), at(5)), (at(10), at(17)), (at(21), at(0, day=10)),
    ]
    assert [o.open_end for o in items] == [False, False, True]


def test_outage_across_midnight_is_merged_once_tomorrow_is_published():
    tomorrow = [(0, 120, "Definite"), (120, 1440, "NotPlanned")]
    gs = parse_group(raw_group(TODAY, tomorrow, "ScheduleApplies"), "3.1")
    last = outages(gs)[-1]
    assert (last.start, last.end, last.open_end) == (at(21), at(2, day=10), False)


def test_emergency_day_has_no_scheduled_outages():
    gs = parse_group(raw_group(TODAY, today_status="EmergencyShutdowns"), "3.1")
    assert outages(gs) == []
    assert "авария" in format_now(gs, at(12)).lower()


DEFAULT_LEADS = [30, 25, 20, 15, 10, 5]


def test_reminders_every_five_minutes_from_half_hour():
    items = outages(parse_group(raw_group(TODAY), "3.1"))
    assert due_notices(items, DEFAULT_LEADS, at(9, 0), set()) == []

    first = due_notices(items, DEFAULT_LEADS, at(9, 31), set())
    assert len(first) == 1 and first[0].keys == ("off:2026-12-09T10:00:00+02:00:30",)

    sent = set(first[0].keys)
    assert due_notices(items, DEFAULT_LEADS, at(9, 34), sent) == []
    second = due_notices(items, DEFAULT_LEADS, at(9, 36), sent)
    assert second[0].keys == ("off:2026-12-09T10:00:00+02:00:25",)

    late = due_notices(items, DEFAULT_LEADS, at(9, 56), set())
    assert len(late) == 1 and set(late[0].keys) == {
        f"off:2026-12-09T10:00:00+02:00:{lead}" for lead in DEFAULT_LEADS
    }
    assert "4 мин" in format_notice(late[0], at(9, 56))


def test_restore_notice_skips_open_ended_outage():
    items = outages(parse_group(raw_group(TODAY), "3.1"))
    soon = due_notices(items, [], at(16, 56), set())
    assert [n.kind for n in soon] == ["on_soon"]
    assert "Свет скоро" in format_notice(soon[0], at(16, 56))
    assert "через" in format_notice(soon[0], at(16, 56))

    restore = due_notices(items, [], at(17, 2), set())
    assert [n.kind for n in restore] == ["on"]
    text = format_notice(restore[0], at(17, 2))
    assert "Свет должен быть" in text
    assert "по графику с" in text
    assert "Свет скоро" not in text

    assert due_notices(items, [], at(17, 2), set(), notify_restore=False) == []
    assert due_notices(items, [], at(0, 5, day=10), set()) == []


def test_format_day_and_now():
    gs = parse_group(raw_group(TODAY), "3.1")
    text = format_day(gs, at(12).date(), at(12))
    assert "10:00 – 17:00" in text
    assert "сейчас" in text
    assert "21:00 – 24:00" in text
    assert "13 ч 30 мин" in text
    assert "█" not in text and "░" not in text
    assert "blockquote" in text
    assert "прошло слотов: 1" in text
    assert "Света нет" in format_now(gs, at(12)) and "5 ч" in format_now(gs, at(12))
    assert "Свет есть" in format_now(gs, at(9)) and "1 ч" in format_now(gs, at(9))
    assert "ещё не вышел" in format_day(gs, at(12).date() + timedelta(days=1), at(12))


def test_signature_changes_when_slots_change():
    a = parse_group(raw_group(TODAY), "3.1").signatures()
    b = parse_group(raw_group(TODAY[:-1] + [(1260, 1440, "NotPlanned")]), "3.1").signatures()
    assert a["2026-12-09"] != b["2026-12-09"]


def test_schedule_payload_shape():
    gs = parse_group(raw_group(TODAY), "3.1")
    payload = schedule_payload(gs, at(12), address="вул. Тест, 1")
    assert payload["group"] == "3.1"
    assert payload["address"] == "вул. Тест, 1"
    assert payload["status"]["has_light"] is False
    assert len(payload["days"]) == 2
    assert payload["days"][0]["slots"]
