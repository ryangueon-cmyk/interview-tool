from __future__ import annotations

import sys
from datetime import datetime, timedelta
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich import box

console = Console()


def approval_gate(prompt: str, preview: str | None = None) -> bool:
    """Show preview content and ask for explicit y/n approval. Returns True if approved."""
    if preview:
        console.print(Panel(preview, border_style="yellow", padding=(0, 2)))
    console.print(f"\n[bold yellow]{prompt}[/bold yellow] [dim]\\[y/n][/dim] ", end="")
    while True:
        answer = input().strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        console.print("[dim]Please enter y or n:[/dim] ", end="")


def approval_gate_all(prompt: str, count: int) -> str:
    """Ask for approval with a 'y to all' option. Returns 'all', 'yes', or 'no'."""
    console.print(
        f"\n[bold yellow]{prompt}[/bold yellow] "
        f"[dim]\\[y / all / n][/dim] ",
        end="",
    )
    while True:
        answer = input().strip().lower()
        if answer in ("all", "a"):
            return "all"
        if answer in ("y", "yes"):
            return "yes"
        if answer in ("n", "no"):
            return "no"
        console.print("[dim]Please enter y, all, or n:[/dim] ", end="")


def prompt_str(label: str, default: str | None = None) -> str:
    hint = f" [{default}]" if default else ""
    console.print(f"[cyan]{label}{hint}:[/cyan] ", end="")
    value = input().strip()
    if not value and default:
        return default
    return value


def prompt_int(label: str, default: int | None = None) -> int:
    while True:
        raw = prompt_str(label, str(default) if default is not None else None)
        try:
            return int(raw)
        except ValueError:
            console.print("[red]Please enter a whole number.[/red]")


def prompt_choice(label: str, options: list[str]) -> str:
    """Present a numbered list and return the chosen option."""
    console.print(f"[cyan]{label}[/cyan]")
    for i, opt in enumerate(options, 1):
        console.print(f"  [dim]{i}.[/dim] {opt}")
    while True:
        console.print("[cyan]Choice:[/cyan] ", end="")
        raw = input().strip()
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1]
        console.print(f"[red]Enter a number between 1 and {len(options)}.[/red]")


def prompt_multi_choice(label: str, options: list[str]) -> list[str]:
    """Present numbered options; user enters comma-separated numbers."""
    console.print(f"[cyan]{label}[/cyan]")
    for i, opt in enumerate(options, 1):
        console.print(f"  [dim]{i}.[/dim] {opt}")
    while True:
        console.print("[cyan]Choices (comma-separated numbers):[/cyan] ", end="")
        raw = input().strip()
        try:
            indices = [int(x.strip()) for x in raw.split(",")]
            if all(1 <= i <= len(options) for i in indices):
                return [options[i - 1] for i in indices]
        except ValueError:
            pass
        console.print(f"[red]Enter comma-separated numbers between 1 and {len(options)}.[/red]")


def show_panel_summary(panel: list[dict]) -> None:
    t = Table(title="Interview Panel", box=box.SIMPLE_HEAVY, show_header=True)
    t.add_column("Interviewer", style="bold")
    t.add_column("Email", style="dim")
    t.add_column("Focus Areas")
    for p in panel:
        t.add_row(p["name"], p["email"], ", ".join(p["focus_areas"]))
    console.print(t)


def show_availability_grid(
    panel: list[dict],
    busy: dict[str, list[tuple[datetime, datetime]]],
    window_start: datetime,
    window_end: datetime,
    working_start_hour: int,
    working_end_hour: int,
    tz_name: str,
) -> None:
    """Render a text grid showing busy blocks per person per day."""
    import zoneinfo
    tz = zoneinfo.ZoneInfo(tz_name)

    days: list[datetime] = []
    d = window_start.replace(hour=0, minute=0, second=0, microsecond=0)
    while d <= window_end:
        if d.weekday() < 5:  # Mon–Fri only
            days.append(d)
        d += timedelta(days=1)

    slots_per_day = (working_end_hour - working_start_hour) * 2  # 30-min blocks
    block_width = max(slots_per_day, 8)

    t = Table(box=box.SIMPLE, show_header=True, title="Calendar Availability (██=busy ░=free)")
    t.add_column("", style="bold", min_width=16)
    for day in days:
        t.add_column(day.strftime("%a %-m/%-d"), min_width=block_width, justify="center")

    all_people = [p["email"] for p in panel]
    for email in all_people:
        name = next((p["name"].split()[0] for p in panel if p["email"] == email), email)
        person_busy = busy.get(email, [])
        row = [name]
        for day in days:
            bar = ""
            for slot_idx in range(slots_per_day):
                slot_start = day.replace(hour=working_start_hour) + timedelta(minutes=30 * slot_idx)
                slot_end = slot_start + timedelta(minutes=30)
                is_busy = any(
                    b_start < slot_end and b_end > slot_start
                    for b_start, b_end in person_busy
                )
                bar += "██" if is_busy else "░░"
            row.append(bar)
        t.add_row(*row)

    console.print(t)


def show_schedule_proposal(
    candidate: dict,
    slots: list[dict],
    company_tz: str,
    candidate_tz: str,
    buffer_minutes: int,
) -> str:
    """Render the full proposed schedule. Returns a string for the approval gate preview."""
    import zoneinfo
    c_tz = zoneinfo.ZoneInfo(candidate_tz)

    lines = [
        f"Proposed schedule for [bold]{candidate['name']}[/bold]",
        f"Candidate timezone: [cyan]{candidate_tz}[/cyan]  |  Panel timezone: [cyan]{company_tz}[/cyan]",
        f"Buffer between interviews: [cyan]{buffer_minutes} min[/cyan]\n",
    ]

    t = Table(box=box.ROUNDED, show_header=True)
    t.add_column(f"Time ({_tz_abbr(company_tz)})", style="bold cyan")
    t.add_column(f"Time ({_tz_abbr(candidate_tz)})", style="cyan")
    t.add_column("Interviewer", style="bold")
    t.add_column("Focus Area")

    for slot in slots:
        start: datetime = slot["start"]
        end: datetime = slot["end"]
        cand_start = start.astimezone(c_tz)
        cand_end = end.astimezone(c_tz)
        t.add_row(
            f"{start.strftime('%-I:%M %p')}–{end.strftime('%-I:%M %p')}",
            f"{cand_start.strftime('%-I:%M %p')}–{cand_end.strftime('%-I:%M %p')}",
            slot["interviewer_name"],
            ", ".join(slot["focus_areas"]),
        )

    console.print("\n".join(lines))
    console.print(t)

    # Build plain-text version for approval gate
    plain = f"Schedule for {candidate['name']}\n"
    for slot in slots:
        start = slot["start"]
        end = slot["end"]
        plain += (
            f"  {start.strftime('%a %b %-d  %-I:%M–')}{end.strftime('%-I:%M %p')} {_tz_abbr(company_tz)}"
            f"  →  {slot['interviewer_name']} ({', '.join(slot['focus_areas'])})\n"
        )
    return plain


def show_packet_preview(interviewer: dict, packet: dict) -> None:
    """Print a prep packet summary to the terminal."""
    console.print(Panel(
        f"[bold]Interviewer:[/bold] {interviewer['name']}  |  "
        f"[bold]Focus:[/bold] {', '.join(interviewer['focus_areas'])}\n\n"
        f"[bold]Resume:[/bold] {packet['resume_title']}\n"
        f"[bold]Rubric:[/bold] {packet['rubric_title']}\n\n"
        f"[bold]Generated Questions:[/bold]\n"
        + _format_questions(packet["questions"]),
        title=f"Prep Packet — {interviewer['name']}",
        border_style="blue",
        padding=(1, 2),
    ))


def _format_questions(questions: list[dict]) -> str:
    lines = []
    for i, q in enumerate(questions, 1):
        lines.append(f"\n[bold]{i}. {q['question']}[/bold]")
        lines.append(f"   [dim]Signal:[/dim] {q['signal']}")
        lines.append(f"   [dim]Follow-up:[/dim] {q['follow_up']}")
    return "\n".join(lines)


def show_slack_preview(message: str) -> None:
    console.print(Panel(message, title="Slack Message Preview", border_style="green", padding=(1, 2)))


def _tz_abbr(tz_name: str) -> str:
    import zoneinfo
    now = datetime.now(zoneinfo.ZoneInfo(tz_name))
    return now.strftime("%Z")


def error(msg: str) -> None:
    console.print(f"[bold red]Error:[/bold red] {msg}")


def success(msg: str) -> None:
    console.print(f"[bold green]✓[/bold green] {msg}")


def info(msg: str) -> None:
    console.print(f"[dim]{msg}[/dim]")


def header(msg: str) -> None:
    console.print(f"\n[bold white on blue] {msg} [/bold white on blue]\n")
