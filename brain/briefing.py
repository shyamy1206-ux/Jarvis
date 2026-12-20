"""Milestone 12: Crisp 20-second morning briefing routine."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from brain.language import sanitize_spoken_reply
from brain.memory import MemoryStore
from brain.scheduler import LOCAL_TZ, ReminderScheduler


def run_morning_briefing(
    *,
    memory_store: MemoryStore | None = None,
    scheduler: ReminderScheduler | None = None,
    overnight_engine: Any | None = None,
    battery_percent: int | None = None,
    now: datetime | None = None,
    language: str = "en",
    consume_overnight_summaries: bool = True,
) -> dict[str, Any]:
    """Build a crisp spoken morning briefing (time/date, battery, today's reminders, team tasks, overnight jobs)."""
    current = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ)
    time_str = current.strftime("%I:%M %p").lstrip("0")
    date_str = current.strftime("%A, %d %B")

    reminders = scheduler.get_todays_reminders(scope=None, now=current) if scheduler else []
    team_tasks = (
        memory_store.list_facts(query="", limit=3, scope="team")
        if memory_store is not None
        else []
    )
    overnight_items = (
        overnight_engine.get_pending_briefing_summaries(mark_delivered=consume_overnight_summaries)
        if overnight_engine is not None
        else []
    )

    parts: list[str] = []
    if language == "hi":
        parts.append(f"सुप्रभात। अभी {time_str} बजे हैं, आज {date_str} है।")
        if battery_percent is not None:
            parts.append(f"लैपटॉप की बैटरी {battery_percent} प्रतिशत है।")
        if reminders:
            parts.append(f"आज आपके {len(reminders)} रिमाइंडर हैं: " + ", ".join(r["message"] for r in reminders[:3]) + "।")
        else:
            parts.append("आज कोई रिमाइंडर नहीं है।")
        if team_tasks:
            parts.append("टीम टास्क: " + ", ".join(f"{t['key'].replace('_', ' ')} {t['value']}" for t in team_tasks) + "।")
        if overnight_items:
            parts.append("रात का काम: " + " ".join(it["briefing_summary"] for it in overnight_items[:2]))
    elif language == "mr":
        parts.append(f"सुप्रभात. आता {time_str} वाजले आहेत, आज {date_str} आहे.")
        if battery_percent is not None:
            parts.append(f"लॅपटॉपची बॅटरी {battery_percent} टक्के आहे.")
        if reminders:
            parts.append(f"आज तुमचे {len(reminders)} रिमाइंडर आहेत: " + ", ".join(r["message"] for r in reminders[:3]) + ".")
        else:
            parts.append("आज कोणतेही रिमाइंडर नाहीत.")
        if team_tasks:
            parts.append("टीम कार्ये: " + ", ".join(f"{t['key'].replace('_', ' ')} {t['value']}" for t in team_tasks) + ".")
        if overnight_items:
            parts.append("रात्रीचे काम: " + " ".join(it["briefing_summary"] for it in overnight_items[:2]))
    else:
        parts.append(f"Good morning. It is {time_str} on {date_str}.")
        if battery_percent is not None:
            parts.append(f"Your laptop battery is at {battery_percent} percent.")
        if reminders:
            parts.append(
                f"You have {len(reminders)} reminder"
                + ("s" if len(reminders) != 1 else "")
                + " today: "
                + ", ".join(r["message"] for r in reminders[:3])
                + "."
            )
        else:
            parts.append("You have no reminders scheduled for today.")
        if team_tasks:
            parts.append("Top team tasks: " + ", ".join(f"{t['key'].replace('_', ' ')}: {t['value']}" for t in team_tasks) + ".")
        if overnight_items:
            parts.append(" ".join(it["briefing_summary"] for it in overnight_items[:2]))

    spoken = sanitize_spoken_reply(" ".join(parts))
    return {
        "spoken_text": spoken,
        "time": time_str,
        "date": date_str,
        "battery_percent": battery_percent,
        "reminder_count": len(reminders),
        "team_task_count": len(team_tasks),
        "overnight_count": len(overnight_items),
        "overnight_reports": [it.get("output_report_path") for it in overnight_items if it.get("output_report_path")],
    }
