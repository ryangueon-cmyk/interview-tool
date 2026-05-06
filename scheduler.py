#!/usr/bin/env python3
"""
Interview Scheduler & Prep Packet Generator

Usage:
  python scheduler.py --candidate "Jane Doe" --email jane@example.com \
      --role "Senior Engineer" --resume /path/to/resume.pdf [--dry-run]

  python scheduler.py --candidate "Jane Doe" --email jane@example.com \
      --role "Senior Engineer" --resume "https://drive.google.com/..." [--dry-run]
"""
from __future__ import annotations

import argparse
import os
import sys
import zoneinfo
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv
from rich.console import Console

from lib import ui
from lib import calendar_client
from lib import drive_client
from lib import question_generator
from lib import slack_client

load_dotenv()
console = Console()

COMMON_TIMEZONES = [
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Phoenix",
    "America/Anchorage",
    "Pacific/Honolulu",
    "Europe/London",
    "Europe/Berlin",
    "Asia/Kolkata",
    "Asia/Tokyo",
    "Australia/Sydney",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_config(path: str = "config.yaml") -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def parse_window(cfg: dict) -> tuple[datetime, datetime]:
    import zoneinfo as zi
    tz = zi.ZoneInfo(cfg["target_window"]["timezone"])
    start = datetime.fromisoformat(cfg["target_window"]["start"]).replace(
        hour=0, minute=0, second=0, tzinfo=tz
    )
    end = datetime.fromisoformat(cfg["target_window"]["end"]).replace(
        hour=23, minute=59, second=59, tzinfo=tz
    )
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def working_hours(cfg: dict) -> tuple[int, int]:
    h_str: str = cfg["target_window"]["working_hours"]
    start_str, end_str = h_str.split("-")
    return int(start_str.split(":")[0]), int(end_str.split(":")[0])


def resolve_resume(resume_arg: str, drive_folder_id: str, dry_run: bool) -> tuple[str, str]:
    """
    Returns (resume_title, resume_text).
    Accepts a Google Drive URL, a Drive file ID, or a local path.
    """
    if dry_run:
        return "resume.pdf (dry-run)", "[Candidate resume text would be loaded here]"

    if resume_arg.startswith("https://drive.google.com") or resume_arg.startswith("https://docs.google.com"):
        file_id = _extract_drive_id(resume_arg)
        text = drive_client.read_file_text(file_id)
        return resume_arg.split("/")[-2] or "resume", text

    p = Path(resume_arg)
    if p.exists():
        # Upload to Drive then read back, or just read locally if PDF isn't a Doc
        if p.suffix.lower() == ".txt":
            return p.name, p.read_text()
        # For PDF/DOCX, upload to Drive first so we have a stable link
        file_id = drive_client.upload_file(str(p), drive_folder_id, p.name)
        text = drive_client.read_file_text(file_id)
        return p.name, text

    # Treat as bare Drive file ID
    text = drive_client.read_file_text(resume_arg)
    return resume_arg, text


def _extract_drive_id(url: str) -> str:
    for part in url.split("/"):
        if len(part) > 20 and "-" not in part[:5]:
            return part
    raise ValueError(f"Cannot extract file ID from URL: {url}")


def build_packet_body(
    candidate: dict,
    interviewer: dict,
    role: str,
    resume_title: str,
    rubric_title: str,
    questions: list[dict],
    date_str: str,
) -> str:
    lines = [
        f"PREP PACKET",
        f"Candidate: {candidate['name']}",
        f"Role: {role}",
        f"Interviewer: {interviewer['name']}",
        f"Focus: {', '.join(interviewer['focus_areas'])}",
        f"Interview Date: {date_str}",
        "",
        "=" * 60,
        "RESUME",
        f"Source: {resume_title}",
        "",
        "=" * 60,
        f"RUBRIC: {rubric_title}",
        "",
        "=" * 60,
        "SUGGESTED QUESTIONS",
        "",
    ]
    for i, q in enumerate(questions, 1):
        lines += [
            f"{i}. {q['question']}",
            f"   Signal: {q['signal']}",
            f"   Follow-up: {q['follow_up']}",
            "",
        ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Interview Scheduler & Prep Packet Generator")
    parser.add_argument("--candidate", required=True, help="Candidate full name")
    parser.add_argument("--email", required=True, help="Candidate email address")
    parser.add_argument("--role", required=True, help="Role they are applying for")
    parser.add_argument("--resume", required=True, help="Resume: Drive URL, Drive file ID, or local path")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    parser.add_argument("--dry-run", action="store_true", help="Preview all actions without writing anything")
    args = parser.parse_args()

    dry_run: bool = args.dry_run
    if dry_run:
        ui.console.print("\n[bold yellow]DRY RUN MODE — no writes will occur[/bold yellow]\n")

    cfg = load_config(args.config)
    panel: list[dict] = cfg["panel"]
    company_tz: str = cfg["target_window"]["timezone"]
    hiring_manager: dict = cfg["hiring_manager"]

    candidate = {"name": args.candidate, "email": args.email}

    # -----------------------------------------------------------------------
    # Step 1 — Intake prompts
    # -----------------------------------------------------------------------
    ui.header("Step 1 — Candidate Details")
    ui.console.print(f"Candidate: [bold]{candidate['name']}[/bold]  |  Email: [cyan]{candidate['email']}[/cyan]  |  Role: [bold]{args.role}[/bold]\n")

    candidate_tz = ui.prompt_choice(
        "What is the candidate's timezone?",
        COMMON_TIMEZONES + ["Other"],
    )
    if candidate_tz == "Other":
        candidate_tz = ui.prompt_str("Enter IANA timezone name (e.g. Europe/Amsterdam)")

    buffer_minutes = ui.prompt_int("Buffer time between back-to-back interviews (minutes)", default=15)

    window_start, window_end = parse_window(cfg)
    w_start_hour, w_end_hour = working_hours(cfg)

    ui.console.print(
        f"\nTarget window: [cyan]{cfg['target_window']['start']}[/cyan] → "
        f"[cyan]{cfg['target_window']['end']}[/cyan]  "
        f"({cfg['target_window']['working_hours']} {company_tz})"
    )
    override = ui.approval_gate("Use this window?")
    if not override:
        new_start = ui.prompt_str("Window start (YYYY-MM-DD)")
        new_end = ui.prompt_str("Window end (YYYY-MM-DD)")
        cfg["target_window"]["start"] = new_start
        cfg["target_window"]["end"] = new_end
        window_start, window_end = parse_window(cfg)

    duration_minutes: int = cfg.get("interview_duration_minutes") or ui.prompt_int(
        "Interview duration per slot (minutes)", default=45
    )

    # -----------------------------------------------------------------------
    # Step 2 — Panel review + multi-focus resolution
    # -----------------------------------------------------------------------
    ui.header("Step 2 — Interview Panel")
    ui.show_panel_summary(panel)

    focus_area_banks: dict[str, list[str]] = {}
    for interviewer in panel:
        if len(interviewer["focus_areas"]) > 1:
            ui.console.print(
                f"\n[bold]{interviewer['name']}[/bold] covers multiple focus areas: "
                f"{', '.join(interviewer['focus_areas'])}"
            )
            chosen = ui.prompt_multi_choice(
                "Which question bank(s) should Claude draw from for this interviewer?",
                interviewer["focus_areas"],
            )
            focus_area_banks[interviewer["email"]] = chosen
        else:
            focus_area_banks[interviewer["email"]] = interviewer["focus_areas"]

    # -----------------------------------------------------------------------
    # Step 3 — Read calendars
    # -----------------------------------------------------------------------
    ui.header("Step 3 — Calendar Availability")
    ui.info("Reading calendars…")

    delegated = os.environ.get("GOOGLE_DELEGATED_ACCOUNT", "")
    all_emails = [p["email"] for p in panel]

    if dry_run:
        busy: dict = {email: [] for email in all_emails}
        ui.info("(dry-run: treating all calendars as free)")
    else:
        busy = calendar_client.get_free_busy(all_emails, window_start, window_end, delegated)

    ui.show_availability_grid(
        panel, busy, window_start, window_end, w_start_hour, w_end_hour, company_tz
    )

    # -----------------------------------------------------------------------
    # Step 4 — Find slots
    # -----------------------------------------------------------------------
    options = calendar_client.find_slots(
        panel, busy, window_start, window_end,
        w_start_hour, w_end_hour, company_tz,
        duration_minutes, buffer_minutes,
    )

    if not options:
        ui.error("No valid slot found in the target window.")
        ui.console.print("\nOptions:")
        ui.console.print("  1. Extend the target window by 1 week")
        ui.console.print("  2. Reduce interview duration")
        ui.console.print("  3. Remove an optional panelist")
        ui.console.print("  4. Abort — I'll reschedule manually")
        choice = ui.prompt_choice("What would you like to do?", ["1", "2", "3", "4"])
        if choice == "4":
            ui.error("Aborting.")
            sys.exit(0)
        elif choice == "1":
            ui.console.print("[yellow]Please update target_window.end in config.yaml and rerun.[/yellow]")
            sys.exit(0)
        elif choice == "2":
            duration_minutes = ui.prompt_int("New interview duration (minutes)", default=30)
            options = calendar_client.find_slots(
                panel, busy, window_start, window_end,
                w_start_hour, w_end_hour, company_tz,
                duration_minutes, buffer_minutes,
            )
            if not options:
                ui.error("Still no valid slot. Aborting.")
                sys.exit(1)
        elif choice == "3":
            remove_name = ui.prompt_choice(
                "Remove which panelist?",
                [p["name"] for p in panel],
            )
            panel = [p for p in panel if p["name"] != remove_name]
            options = calendar_client.find_slots(
                panel, busy, window_start, window_end,
                w_start_hour, w_end_hour, company_tz,
                duration_minutes, buffer_minutes,
            )
            if not options:
                ui.error("Still no valid slot after removing panelist. Aborting.")
                sys.exit(1)

    # -----------------------------------------------------------------------
    # Step 5 — Choose schedule + approval gate #1
    # -----------------------------------------------------------------------
    ui.header("Step 5 — Proposed Schedule")

    if len(options) > 1:
        ui.console.print(f"Found {len(options)} possible schedule options.\n")
        for i, opt in enumerate(options, 1):
            first = opt[0]["start"].astimezone(zoneinfo.ZoneInfo(company_tz))
            ui.console.print(f"  [dim]{i}.[/dim] {first.strftime('%A, %B %-d at %-I:%M %p %Z')}")
        idx = ui.prompt_int(f"Choose a schedule (1–{len(options)})", default=1) - 1
        chosen_slots = options[idx]
    else:
        chosen_slots = options[0]

    ui.show_schedule_proposal(candidate, chosen_slots, company_tz, candidate_tz, buffer_minutes)

    if not ui.approval_gate("Send calendar invites to all interviewers and the candidate?"):
        ui.error("Aborted by user.")
        sys.exit(0)

    # -----------------------------------------------------------------------
    # Step 6 — Create calendar events
    # -----------------------------------------------------------------------
    ui.header("Step 6 — Creating Calendar Events")
    event_links = calendar_client.create_events(chosen_slots, candidate, dry_run=dry_run)
    for slot, link in zip(chosen_slots, event_links):
        ui.success(f"Invite created for {slot['interviewer_name']}: {link}")

    # -----------------------------------------------------------------------
    # Step 7 — Load Drive content + generate questions
    # -----------------------------------------------------------------------
    ui.header("Step 7 — Loading Drive Content & Generating Questions")

    drive_cfg = cfg["drive"]
    resume_title, resume_text = resolve_resume(args.resume, drive_cfg["rubrics_folder_id"], dry_run)
    ui.info(f"Resume loaded: {resume_title}")

    # Find rubric for this role
    if dry_run:
        rubric_title = f"{args.role} Rubric (dry-run)"
        rubric_text = "[Rubric content would be loaded here]"
    else:
        rubric_file = drive_client.find_file_by_name(drive_cfg["rubrics_folder_id"], args.role)
        if not rubric_file:
            ui.error(f"No rubric found for role '{args.role}' in Drive folder. Check config rubrics_folder_id.")
            sys.exit(1)
        rubric_title = rubric_file["name"]
        rubric_text = drive_client.read_file_text(rubric_file["id"], rubric_file["mimeType"])
        ui.info(f"Rubric loaded: {rubric_title}")

    packets: list[dict] = []
    for interviewer in panel:
        ui.info(f"Generating questions for {interviewer['name']}…")
        banks_to_use = focus_area_banks[interviewer["email"]]

        if dry_run:
            bank_text = "[Question bank content would be loaded here]"
        else:
            bank_texts = []
            for focus in banks_to_use:
                bank_file = drive_client.find_file_by_name(drive_cfg["question_bank_folder_id"], focus)
                if not bank_file:
                    ui.console.print(
                        f"[yellow]Warning: no question bank found for '{focus}'. Skipping.[/yellow]"
                    )
                    continue
                bank_texts.append(drive_client.read_file_text(bank_file["id"], bank_file["mimeType"]))
            bank_text = "\n\n".join(bank_texts)

        if dry_run:
            questions = [
                {
                    "question": f"[dry-run] Sample question {i} for {interviewer['name']}",
                    "signal": "Dry-run signal",
                    "follow_up": "Dry-run follow-up",
                }
                for i in range(1, 6)
            ]
        else:
            questions = question_generator.generate_questions(
                interviewer=interviewer,
                candidate=candidate,
                role=args.role,
                resume_text=resume_text,
                rubric_text=rubric_text,
                question_bank_text=bank_text,
            )

        packets.append({
            "interviewer": interviewer,
            "resume_title": resume_title,
            "rubric_title": rubric_title,
            "questions": questions,
        })

    # -----------------------------------------------------------------------
    # Step 8 — Preview prep packets + approval gate #2
    # -----------------------------------------------------------------------
    ui.header("Step 8 — Prep Packet Preview")

    doc_links: list[str] = []
    first_slot_start = chosen_slots[0]["start"].astimezone(zoneinfo.ZoneInfo(company_tz))
    date_str = first_slot_start.strftime("%Y-%m-%d")

    approve_all = False
    for i, packet in enumerate(packets):
        interviewer = packet["interviewer"]
        ui.show_packet_preview(interviewer, packet)

        if approve_all:
            approved = True
        else:
            choice = ui.approval_gate_all(
                f"Create Drive doc for {interviewer['name']}?",
                count=len(packets) - i,
            )
            if choice == "all":
                approve_all = True
                approved = True
            elif choice == "yes":
                approved = True
            else:
                approved = False
                ui.info(f"Skipping prep packet for {interviewer['name']}.")
                doc_links.append("")
                continue

        # -----------------------------------------------------------------------
        # Step 9 — Create Drive doc
        # -----------------------------------------------------------------------
        doc_title = f"Prep Packet — {candidate['name']} — {interviewer['name']} — {date_str}"
        body_text = build_packet_body(
            candidate, interviewer, args.role,
            packet["resume_title"], packet["rubric_title"],
            packet["questions"], date_str,
        )
        doc_url = drive_client.create_doc(
            title=doc_title,
            body_text=body_text,
            folder_id=drive_cfg["prep_packets_folder_id"],
            dry_run=dry_run,
        )
        doc_links.append(doc_url)
        ui.success(f"Doc created: {doc_url}")

    # Update calendar invite descriptions with doc links
    if not dry_run:
        for slot, doc_url in zip(chosen_slots, doc_links):
            if doc_url and "event_id" in slot:
                calendar_client.update_event_description(
                    calendar_id=slot["email"],
                    event_id=slot["event_id"],
                    description=f"Prep packet: {doc_url}",
                )

    # -----------------------------------------------------------------------
    # Step 10 — Slack preview + approval gate #3
    # -----------------------------------------------------------------------
    ui.header("Step 10 — Slack Confirmation")

    slack_msg = slack_client.build_confirmation_message(
        candidate=candidate,
        role=args.role,
        slots=chosen_slots,
        company_tz=company_tz,
        candidate_tz=candidate_tz,
    )
    ui.show_slack_preview(slack_msg)

    slack_target = hiring_manager.get("slack_id") or hiring_manager.get("slack_channel")
    ui.console.print(f"[dim]Will send to: {slack_target}[/dim]")

    if not ui.approval_gate(f"Post this message to Slack?"):
        ui.info("Slack message skipped.")
    else:
        # -----------------------------------------------------------------------
        # Step 11 — Post to Slack
        # -----------------------------------------------------------------------
        ts = slack_client.post_message(slack_target, slack_msg, dry_run=dry_run)
        ui.success(f"Slack message sent (ts={ts})")

    # -----------------------------------------------------------------------
    # Done
    # -----------------------------------------------------------------------
    ui.header("Done")
    ui.console.print(f"\n[bold green]Interview scheduled for {candidate['name']}.[/bold green]")
    ui.console.print(f"Panel: {', '.join(p['name'] for p in panel)}")
    ui.console.print(f"Prep packets: {len([d for d in doc_links if d])} created")
    if dry_run:
        ui.console.print("\n[bold yellow]This was a dry run — no changes were made.[/bold yellow]")


if __name__ == "__main__":
    main()
