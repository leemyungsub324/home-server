"""Gmail / Google Calendar (읽기 전용)."""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
]


@dataclass
class Mail:
    sender: str
    subject: str
    snippet: str
    important: bool
    link: str


@dataclass
class Event:
    start: datetime
    end: datetime
    all_day: bool
    title: str
    calendar: str
    location: str = ""


class Google:
    def __init__(self, secrets_dir: str, tz: ZoneInfo):
        self.token_path = os.path.join(secrets_dir, "token.json")
        self.tz = tz
        self._creds = None

    @property
    def available(self) -> bool:
        return os.path.exists(self.token_path)

    def _credentials(self):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        if self._creds is None:
            self._creds = Credentials.from_authorized_user_file(self.token_path, SCOPES)
        if not self._creds.valid:
            self._creds.refresh(Request())
            with open(self.token_path, "w") as f:
                f.write(self._creds.to_json())
        return self._creds

    def _service(self, name: str, ver: str):
        from googleapiclient.discovery import build
        return build(name, ver, credentials=self._credentials(), cache_discovery=False)

    # ---------- Gmail ----------
    def _mails_since(self, since: datetime, limit: int) -> list[Mail]:
        svc = self._service("gmail", "v1")
        q = f"after:{int(since.timestamp())} -category:promotions -category:social -in:chats"
        res = svc.users().messages().list(userId="me", q=q, maxResults=limit).execute()
        out = []
        for m in res.get("messages", []):
            msg = svc.users().messages().get(
                userId="me", id=m["id"], format="metadata", metadataHeaders=["From", "Subject"]
            ).execute()
            h = {x["name"]: x["value"] for x in msg["payload"].get("headers", [])}
            sender = h.get("From", "")
            if "<" in sender:
                sender = sender.split("<")[0].strip().strip('"') or sender
            out.append(Mail(
                sender=sender[:40],
                subject=h.get("Subject", "(제목 없음)")[:120],
                snippet=msg.get("snippet", "")[:300],
                important="IMPORTANT" in msg.get("labelIds", []),
                link=f"https://mail.google.com/mail/u/0/#all/{m['id']}",
            ))
        return out

    async def mails_since(self, since: datetime, limit: int = 30) -> list[Mail]:
        return await asyncio.to_thread(self._mails_since, since, limit)

    # ---------- Calendar ----------
    def _parse(self, d: dict) -> tuple[datetime, bool]:
        if "dateTime" in d:
            return datetime.fromisoformat(d["dateTime"]).astimezone(self.tz), False
        return datetime.combine(date.fromisoformat(d["date"]), datetime.min.time(), self.tz), True

    def _events(self, start: datetime, end: datetime) -> list[Event]:
        svc = self._service("calendar", "v3")
        cals = svc.calendarList().list().execute().get("items", [])
        out = []
        for cal in cals:
            if not cal.get("selected", True):
                continue
            items = svc.events().list(
                calendarId=cal["id"], timeMin=start.isoformat(), timeMax=end.isoformat(),
                singleEvents=True, orderBy="startTime", maxResults=100,
            ).execute().get("items", [])
            for ev in items:
                if ev.get("status") == "cancelled":
                    continue
                s, all_day = self._parse(ev["start"])
                e, _ = self._parse(ev["end"])
                out.append(Event(s, e, all_day, ev.get("summary", "(제목 없음)"),
                                 cal.get("summaryOverride") or cal.get("summary", ""), ev.get("location", "")))
        return sorted(out, key=lambda x: (x.start, not x.all_day))

    async def events(self, start: datetime, days: int) -> list[Event]:
        return await asyncio.to_thread(self._events, start, start + timedelta(days=days))


def conflicts(events: list[Event]) -> list[tuple[Event, Event]]:
    timed = [e for e in events if not e.all_day]
    out = []
    for i, a in enumerate(timed):
        for b in timed[i + 1:]:
            if b.start >= a.end:
                break
            out.append((a, b))
    return out
