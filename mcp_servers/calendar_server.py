"""Google Calendar MCP server (stdio).

First run: `python mcp_servers/calendar_server.py --login` to create token.json.
In server mode stdout is the MCP channel, so login cannot happen there.
"""

import functools
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

ROOT = Path(__file__).resolve().parents[1]
CREDENTIALS = ROOT / "credentials.json"
TOKEN = ROOT / "token.json"
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
TZ = os.getenv("TZ_NAME", "Asia/Jakarta")
CALENDAR_ID = os.getenv("CALENDAR_ID", "primary")

server = MCPServer("calendar")
_service = None


def _creds() -> Credentials:
    creds = Credentials.from_authorized_user_file(TOKEN, SCOPES) if TOKEN.exists() else None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN.write_text(creds.to_json())
        return creds
    raise RuntimeError("Google login missing: run `python mcp_servers/calendar_server.py --login`")


def _safe(fn):
    """Turn expected failures into ToolError so the model sees the reason, not a generic crash."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except HttpError as e:
            raise ToolError(f"Google Calendar {e.status_code}: {e.reason}") from e
        except (RuntimeError, ValueError) as e:
            raise ToolError(str(e)) from e
    return wrapper


def _api():
    global _service
    if _service is None:
        _service = build("calendar", "v3", credentials=_creds(), cache_discovery=False)
    return _service.events()


def _parse(value: str) -> datetime:
    """ISO 8601 in; naive times are taken as local time (TZ_NAME)."""
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=ZoneInfo(TZ))


def _when(dt: datetime) -> dict:
    return {"dateTime": dt.isoformat(), "timeZone": TZ}


def _short(event: dict) -> dict:
    start, end = event["start"], event["end"]
    return {
        "id": event["id"],
        "title": event.get("summary", "(no title)"),
        "start": start.get("dateTime", start.get("date")),
        "end": end.get("dateTime", end.get("date")),
        "description": event.get("description", ""),
    }


@server.tool()
@_safe
def list_events(start: str, end: str) -> list[dict]:
    """List calendar events (schedule and reminders) between two ISO 8601 times, e.g. 2026-12-15T00:00."""
    items = _api().list(
        calendarId=CALENDAR_ID,
        timeMin=_parse(start).isoformat(),
        timeMax=_parse(end).isoformat(),
        singleEvents=True,
        orderBy="startTime",
        maxResults=50,
    ).execute().get("items", [])
    return [_short(e) for e in items]


@server.tool()
@_safe
def create_event(title: str, start: str, end: str = "", description: str = "") -> dict:
    """Create a calendar event or reminder. start/end are ISO 8601; end defaults to start + 30 minutes."""
    begin = _parse(start)
    finish = _parse(end) if end else begin + timedelta(minutes=30)
    if finish <= begin:
        raise ValueError("end must be after start")
    body = {"summary": title, "description": description, "start": _when(begin), "end": _when(finish)}
    return _short(_api().insert(calendarId=CALENDAR_ID, body=body).execute())


def _find(event: str, date: str) -> dict:
    """Find one event by words of its title, on `date` (YYYY-MM-DD) or in the next 60 days."""
    if date:
        lo = _parse(date[:10]).replace(hour=0, minute=0)
        hi = lo + timedelta(days=1)
    else:
        lo = datetime.now(ZoneInfo(TZ)) - timedelta(hours=1)
        hi = lo + timedelta(days=60)
    items = _api().list(
        calendarId=CALENDAR_ID, timeMin=lo.isoformat(), timeMax=hi.isoformat(),
        singleEvents=True, orderBy="startTime", maxResults=250,
    ).execute().get("items", [])
    words = [w for w in event.lower().split() if len(w) > 2] or [event.lower()]
    title = lambda e: e.get("summary", "").lower()
    # all words first; else any word, so "meeting Andi" still finds "Meeting dengan Andi"
    matches = [e for e in items if all(w in title(e) for w in words)] or [e for e in items if any(w in title(e) for w in words)]
    if not matches:
        raise ValueError(f"no event matching '{event}'" + (f" on {date}" if date else " in the next 60 days"))
    if len(matches) > 1:
        found = "; ".join(f"{m.get('summary')} at {_short(m)['start']}" for m in matches[:5])
        raise ValueError(f"several events match '{event}': {found}. Ask the user which one, then pass its date.")
    return matches[0]


@server.tool()
@_safe
def update_event(event: str, date: str = "", new_title: str = "", start: str = "", end: str = "", description: str = "") -> dict:
    """Change an event. event: words from its title. date: its current day (YYYY-MM-DD), only needed if several match. start/end: new ISO 8601 time, or just HH:MM to keep the same day. Only the fields you pass change; moving start keeps the duration unless end is given."""
    found = _find(event, date)
    patch: dict = {}
    if new_title:
        patch["summary"] = new_title
    if description:
        patch["description"] = description
    old_start = _parse(found["start"].get("dateTime", found["start"].get("date")))
    old_end = _parse(found["end"].get("dateTime", found["end"].get("date")))
    # A bare time like "13:00" means the same day as the event.
    on_day = lambda v: _parse(f"{old_start:%Y-%m-%d}T{v}" if "-" not in v else v)
    if start:
        begin = on_day(start)
        patch["start"] = _when(begin)
        patch["end"] = _when(on_day(end) if end else begin + (old_end - old_start))
    elif end:
        patch["end"] = _when(on_day(end))
    if not patch:
        raise ValueError("nothing to update")
    return _short(_api().patch(calendarId=CALENDAR_ID, eventId=found["id"], body=patch).execute())


@server.tool()
@_safe
def delete_event(event: str, date: str = "") -> str:
    """Delete an event. event: words from its title. date: its day (YYYY-MM-DD), only needed if several match."""
    found = _find(event, date)
    _api().delete(calendarId=CALENDAR_ID, eventId=found["id"]).execute()
    return f"Deleted '{found.get('summary')}' at {_short(found)['start']}"


def login() -> None:
    if not CREDENTIALS.exists():
        sys.exit(f"Put your Google OAuth desktop client file at {CREDENTIALS}")
    creds = InstalledAppFlow.from_client_secrets_file(CREDENTIALS, SCOPES).run_local_server(port=0)
    TOKEN.write_text(creds.to_json())
    print(f"Saved {TOKEN}")


if __name__ == "__main__":
    login() if "--login" in sys.argv else server.run("stdio")
