import asyncio
import copy
from datetime import datetime
from types import SimpleNamespace

from svitlo_bot import bot
from svitlo_bot.config import Config
from svitlo_bot.schedule import KYIV
from svitlo_bot.storage import Storage

from .test_schedule import TODAY, raw_group


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))


class FakeYasno:
    def __init__(self, raw, group="3.1"):
        self.raw = raw
        self.group = group

    async def planned_outages(self):
        return copy.deepcopy(self.raw)

    async def get_group(self, street_id, house_id):
        return self.group


def make_context(tmp_path, raw):
    config = Config(None, "вул. Старосільська, 1У", str(tmp_path / "bot.db"), 300, 25, 902)
    services = bot.Services(config, Storage(config.db_path), FakeYasno(raw))
    fake_bot = FakeBot()
    context = SimpleNamespace(application=SimpleNamespace(bot_data={"svc": services}), bot=fake_bot)
    return context, services, fake_bot


def freeze(monkeypatch, when):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return when

    monkeypatch.setattr(bot, "datetime", Frozen)


def subscribe(services, chat_id=1, grp="3.1"):
    s = services.storage.get(chat_id)
    s.grp, s.street_id, s.street_name, s.house_id, s.house_name = grp, 827, "вул. Старосільська", 38976, "1 Е"
    s.digest_time = None
    services.storage.save(s)


def test_poll_announces_tomorrow_schedule_and_changes(tmp_path, monkeypatch):
    freeze(monkeypatch, datetime(2026, 12, 9, 14, 0, tzinfo=KYIV))
    context, services, fake_bot = make_context(tmp_path, raw_group(TODAY))
    subscribe(services)

    asyncio.run(bot.poll_job(context))
    assert fake_bot.sent == []  # first poll only remembers the schedule

    services.yasno.raw = raw_group(TODAY, [(0, 120, "Definite"), (120, 1440, "NotPlanned")], "ScheduleApplies")
    asyncio.run(bot.poll_job(context))
    assert len(fake_bot.sent) == 1
    assert "Опубликован график" in fake_bot.sent[0][1] and "Завтра" in fake_bot.sent[0][1]
    assert "━━━" in fake_bot.sent[0][1]

    asyncio.run(bot.poll_job(context))
    assert len(fake_bot.sent) == 1


def test_tick_sends_reminders_once(tmp_path, monkeypatch):
    context, services, fake_bot = make_context(tmp_path, raw_group(TODAY))
    services.raw = raw_group(TODAY)
    subscribe(services)

    freeze(monkeypatch, datetime(2026, 12, 9, 9, 31, tzinfo=KYIV))
    asyncio.run(bot.tick_job(context))
    asyncio.run(bot.tick_job(context))
    assert len(fake_bot.sent) == 1 and "29 мин" in fake_bot.sent[0][1]
    assert "Отключение света" in fake_bot.sent[0][1]

    freeze(monkeypatch, datetime(2026, 12, 9, 17, 1, tzinfo=KYIV))
    asyncio.run(bot.tick_job(context))
    assert "Свет возвращается" in fake_bot.sent[-1][1]


def test_group_change_is_reported(tmp_path, monkeypatch):
    freeze(monkeypatch, datetime(2026, 12, 9, 14, 0, tzinfo=KYIV))
    raw = raw_group(TODAY)
    raw["5.1"] = raw["3.1"]
    context, services, fake_bot = make_context(tmp_path, raw)
    services.raw = raw
    subscribe(services)
    services.yasno.group = "5.1"

    asyncio.run(bot.group_check_job(context))
    assert services.storage.get(1).grp == "5.1"
    assert "3.1" in fake_bot.sent[0][1] and "5.1" in fake_bot.sent[0][1]
    assert "Очередь изменилась" in fake_bot.sent[0][1]
