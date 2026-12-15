"""Reminder job check without Telegram or Google: python -m unittest tests/test_remind.py"""

import asyncio
import os
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

os.environ.setdefault("TELEGRAM_TOKEN", "test")
os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
import bot  # noqa: E402


class FakeAgent:
    def __init__(self, events):
        self.events = events

    async def call(self, name, args):
        return True, self.events


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text):
        self.sent.append(text)


class Context:
    def __init__(self):
        self.bot = FakeBot()


def at(minutes: int) -> str:
    return (datetime.now(ZoneInfo(bot.TZ)) + timedelta(minutes=minutes)).isoformat()


class RemindTest(unittest.TestCase):
    def test_announces_upcoming_once_and_skips_running_and_all_day(self):
        bot.announced.clear()
        bot.agent = FakeAgent([
            {"id": "a", "title": "Dentist", "start": at(5), "end": at(35)},
            {"id": "b", "title": "Already running", "start": at(-10), "end": at(20)},
            {"id": "c", "title": "Holiday", "start": "2026-12-15", "end": "2026-12-16"},
        ])
        ctx = Context()
        asyncio.run(bot.remind(ctx))
        asyncio.run(bot.remind(ctx))
        self.assertEqual(len(ctx.bot.sent), 1)
        self.assertIn("Dentist", ctx.bot.sent[0])

    def test_moved_event_is_announced_again(self):
        bot.announced.clear()
        ctx = Context()
        bot.agent = FakeAgent([{"id": "a", "title": "Gym", "start": at(5), "end": at(60)}])
        asyncio.run(bot.remind(ctx))
        bot.agent = FakeAgent([{"id": "a", "title": "Gym", "start": at(8), "end": at(60)}])
        asyncio.run(bot.remind(ctx))
        self.assertEqual(len(ctx.bot.sent), 2)


if __name__ == "__main__":
    unittest.main()
