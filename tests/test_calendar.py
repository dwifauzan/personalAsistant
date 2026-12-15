"""Calendar tool logic against an in-memory fake of the Google API: python -m unittest tests/test_calendar.py"""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_servers"))
import calendar_server as cs  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402


class _Req:
    def __init__(self, fn):
        self.execute = fn


class FakeEvents:
    def __init__(self):
        self.db, self.n = {}, 0

    def list(self, calendarId, timeMin, timeMax, **_):
        lo, hi = datetime.fromisoformat(timeMin), datetime.fromisoformat(timeMax)
        hits = [e for e in self.db.values()
                if datetime.fromisoformat(e["end"]["dateTime"]) > lo and datetime.fromisoformat(e["start"]["dateTime"]) < hi]
        return _Req(lambda: {"items": sorted(hits, key=lambda e: e["start"]["dateTime"])})

    def insert(self, calendarId, body):
        self.n += 1
        event = {**body, "id": str(self.n)}
        self.db[event["id"]] = event
        return _Req(lambda: event)

    def patch(self, calendarId, eventId, body):
        self.db[eventId].update(body)
        return _Req(lambda: self.db[eventId])

    def delete(self, calendarId, eventId):
        return _Req(lambda: self.db.pop(eventId))


class FakeService:
    def __init__(self):
        self.ev = FakeEvents()

    def events(self):
        return self.ev


def day(offset: int) -> str:
    return (datetime.now() + timedelta(days=offset)).strftime("%Y-%m-%d")


class CalendarTest(unittest.TestCase):
    def setUp(self):
        cs._service = FakeService()

    def test_create_defaults_to_30_minutes(self):
        e = cs.create_event("Dentist", f"{day(3)}T10:00")
        self.assertTrue(e["end"].endswith("10:30:00+07:00"))

    def test_move_by_title_with_bare_time_keeps_day_and_duration(self):
        cs.create_event("Dentist", f"{day(3)}T10:00", f"{day(3)}T11:00")
        e = cs.update_event("dentist", start="13:00")
        self.assertEqual(e["start"][:16], f"{day(3)}T13:00")
        self.assertEqual(e["end"][:16], f"{day(3)}T14:00")

    def test_delete_matches_some_words_of_title(self):
        cs.create_event("Meeting dengan Andi", f"{day(1)}T15:00")
        self.assertIn("Meeting dengan Andi", cs.delete_event("meeting sama Andi"))
        self.assertEqual(cs.list_events(f"{day(0)}T00:00", f"{day(7)}T00:00"), [])

    def test_ambiguous_and_missing_events_are_tool_errors(self):
        cs.create_event("Gym", f"{day(1)}T07:00")
        cs.create_event("Gym", f"{day(2)}T07:00")
        with self.assertRaisesRegex(ToolError, "several events"):
            cs.delete_event("gym")
        self.assertIn("Gym", cs.delete_event("gym", date=day(2)))
        with self.assertRaisesRegex(ToolError, "no event matching"):
            cs.delete_event("yoga")


if __name__ == "__main__":
    unittest.main()
