from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
]


def _build_service(impersonate: str) -> Any:
    sa_file = os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"]
    creds = service_account.Credentials.from_service_account_file(
        sa_file, scopes=SCOPES
    ).with_subject(impersonate)
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def get_free_busy(
    emails: list[str],
    window_start: datetime,
    window_end: datetime,
    delegated_account: str,
) -> dict[str, list[tuple[datetime, datetime]]]:
    """Return busy intervals per email within the window."""
    service = _build_service(delegated_account)
    body = {
        "timeMin": window_start.isoformat(),
        "timeMax": window_end.isoformat(),
        "items": [{"id": email} for email in emails],
    }
    result = service.freebusy().query(body=body).execute()
    busy: dict[str, list[tuple[datetime, datetime]]] = {}
    for email in emails:
        intervals = []
        for period in result["calendars"].get(email, {}).get("busy", []):
            start = datetime.fromisoformat(period["start"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(period["end"].replace("Z", "+00:00"))
            intervals.append((start, end))
        busy[email] = intervals
    return busy


def find_slots(
    panel: list[dict],
    busy: dict[str, list[tuple[datetime, datetime]]],
    window_start: datetime,
    window_end: datetime,
    working_start_hour: int,
    working_end_hour: int,
    company_tz: str,
    interview_duration_minutes: int,
    buffer_minutes: int,
) -> list[list[dict]] | None:
    """
    Find a contiguous block where each panelist can interview sequentially with buffers.
    Returns a list of schedule options (each option is a list of slot dicts), or None.
    Each slot dict: {start, end, email, interviewer_name, focus_areas}
    """
    import zoneinfo
    tz = zoneinfo.ZoneInfo(company_tz)
    step = timedelta(minutes=15)
    duration = timedelta(minutes=interview_duration_minutes)
    buffer = timedelta(minutes=buffer_minutes)
    slot_count = len(panel)
    total_span = duration * slot_count + buffer * (slot_count - 1)

    options: list[list[dict]] = []
    day = window_start.replace(hour=0, minute=0, second=0, microsecond=0)

    while day <= window_end and len(options) < 5:
        if day.weekday() >= 5:
            day += timedelta(days=1)
            continue

        work_start = day.replace(hour=working_start_hour, tzinfo=tz).astimezone(timezone.utc)
        work_end = day.replace(hour=working_end_hour, tzinfo=tz).astimezone(timezone.utc)

        cursor = work_start
        while cursor + total_span <= work_end:
            slots: list[dict] = []
            ok = True
            t = cursor
            for interviewer in panel:
                slot_start = t
                slot_end = t + duration
                email = interviewer["email"]
                if _is_busy(email, busy, slot_start, slot_end):
                    ok = False
                    break
                slots.append({
                    "start": slot_start,
                    "end": slot_end,
                    "email": email,
                    "interviewer_name": interviewer["name"],
                    "focus_areas": interviewer["focus_areas"],
                })
                t = slot_end + buffer

            if ok:
                options.append(slots)
                cursor += total_span + buffer  # skip past this block to find distinct options
            else:
                cursor += step

        day += timedelta(days=1)

    return options if options else None


def _is_busy(
    email: str,
    busy: dict[str, list[tuple[datetime, datetime]]],
    start: datetime,
    end: datetime,
) -> bool:
    for b_start, b_end in busy.get(email, []):
        if b_start < end and b_end > start:
            return True
    return False


def create_events(
    slots: list[dict],
    candidate: dict,
    dry_run: bool = False,
) -> list[str]:
    """
    Create one calendar event per slot. Returns list of event URLs.
    All events are created using the interviewer's calendar (impersonation).
    """
    event_links: list[str] = []

    for slot in slots:
        if dry_run:
            event_links.append(f"(dry-run) Would create event for {slot['interviewer_name']}")
            continue

        delegated = os.environ["GOOGLE_DELEGATED_ACCOUNT"]
        event_body = {
            "summary": f"Interview: {candidate['name']} / {', '.join(slot['focus_areas'])}",
            "start": {"dateTime": slot["start"].isoformat()},
            "end": {"dateTime": slot["end"].isoformat()},
            "attendees": [
                {"email": slot["email"]},
                {"email": candidate["email"]},
            ],
            "description": slot.get("doc_link", "Prep packet will be linked here."),
            "sendUpdates": "all",
        }

        if dry_run:
            event_links.append(f"(dry-run) Would create event for {slot['interviewer_name']}")
            continue

        service = _build_service(delegated)
        created = service.events().insert(
            calendarId=slot["email"],
            body=event_body,
            sendUpdates="all",
        ).execute()
        event_links.append(created.get("htmlLink", ""))

    return event_links


def update_event_description(
    calendar_id: str,
    event_id: str,
    description: str,
    dry_run: bool = False,
) -> None:
    if dry_run:
        return
    delegated = os.environ["GOOGLE_DELEGATED_ACCOUNT"]
    service = _build_service(delegated)
    event = service.events().get(calendarId=calendar_id, eventId=event_id).execute()
    event["description"] = description
    service.events().update(calendarId=calendar_id, eventId=event_id, body=event).execute()
