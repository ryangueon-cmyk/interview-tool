from __future__ import annotations

import os

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

_client: WebClient | None = None


def _get_client() -> WebClient:
    global _client
    if _client is None:
        _client = WebClient(token=os.environ["SLACK_BOT_TOKEN"])
    return _client


def post_message(target: str, text: str, dry_run: bool = False) -> str:
    """
    Post a message to a Slack user ID (U...) or channel (#channel or C...).
    Returns the message timestamp, or a dry-run placeholder.
    """
    if dry_run:
        return "(dry-run) Would post Slack message"

    client = _get_client()
    try:
        response = client.chat_postMessage(channel=target, text=text, mrkdwn=True)
        return response["ts"]
    except SlackApiError as e:
        raise RuntimeError(f"Slack error: {e.response['error']}") from e


def build_confirmation_message(
    candidate: dict,
    role: str,
    slots: list[dict],
    company_tz: str,
    candidate_tz: str,
) -> str:
    import zoneinfo
    from datetime import datetime

    tz = zoneinfo.ZoneInfo(company_tz)
    first_start: datetime = slots[0]["start"].astimezone(tz)
    last_end: datetime = slots[-1]["end"].astimezone(tz)

    panel_line = "  •  ".join(
        f"{s['interviewer_name']} ({', '.join(s['focus_areas'])})" for s in slots
    )

    date_str = first_start.strftime("%A, %B %-d")
    time_range = f"{first_start.strftime('%-I:%M %p')}–{last_end.strftime('%-I:%M %p')} {first_start.strftime('%Z')}"

    return (
        f":calendar: Interview scheduled for *{candidate['name']}* ({role})\n\n"
        f"*Panel:*  {panel_line}\n"
        f"*Date:*   {date_str}\n"
        f"*Times:*  {time_range}\n"
        f"*Candidate timezone:*  {candidate_tz}\n\n"
        f"Prep packets have been created in Drive and linked in each calendar invite."
    )
