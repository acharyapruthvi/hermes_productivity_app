"""Research planning, scheduling, estimate feedback, and backup helpers.

This module deliberately has no Qt dependencies so planning behavior can be tested
without starting the desktop application.
"""
from __future__ import annotations

import calendar
import json
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median

PRIORITIES = ("low", "normal", "high")
REPEAT_CHOICES = ("", "daily", "weekdays", "weekly", "monthly")
TEMPLATES = {
    "Conference abstract": [
        ("Define the research question and main result", 25),
        ("Draft motivation and methods", 45),
        ("Draft results and implications", 45),
        ("Create or select the key figure", 40),
        ("Revise against the word limit and submission checklist", 30),
    ],
    "Read a research paper": [
        ("Skim figures, abstract, and conclusions", 15),
        ("Read methods and results closely", 35),
        ("Record findings, questions, and reusable ideas", 20),
        ("File notes and add the citation", 10),
    ],
    "Weekly research review": [
        ("Review completed work and focus time", 15),
        ("Identify blockers and unfinished commitments", 15),
        ("Choose next week's most important outcomes", 20),
        ("Schedule the first concrete work session", 10),
    ],
}


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _iso(value: datetime) -> str:
    value = value.replace(microsecond=0)
    return value.isoformat(timespec="minutes" if value.second == 0 else "seconds")


def new_project(name: str, description: str = "") -> dict:
    name = name.strip()
    if not name:
        raise ValueError("Project name cannot be empty")
    stamp = _iso(_now())
    return {
        "id": uuid.uuid4().hex[:12],
        "title": name[:100],
        "description": description.strip()[:4000],
        "groups": [],
        "created": stamp,
        "updated": stamp,
    }


def parse_quick_add(text: str, now: datetime | None = None) -> dict:
    """Parse a compact task description without requiring an AI service."""
    now = now or _now()
    original = text.strip()
    if not original:
        raise ValueError("Task title cannot be empty")
    result = {
        "title": original,
        "project_name": "",
        "group_name": "",
        "priority": "normal",
        "minutes": None,
        "repeat": "",
        "due": "",
        "reminder_minutes": 15,
    }

    # "#project" or "#project/group" (use - or _ for spaces: #MARCI_MOC/final-figures)
    project = re.search(r"(?:^|\s)#([\w-]+)(?:/([\w-]+))?", result["title"], re.UNICODE)
    if project:
        result["project_name"] = project.group(1)
        result["group_name"] = project.group(2) or ""
        result["title"] = (result["title"][:project.start()] + " " + result["title"][project.end():])

    priority = re.search(r"(?:^|\s)!(high|normal|medium|low)\b", result["title"], re.I)
    if priority:
        value = priority.group(1).lower()
        result["priority"] = "normal" if value == "medium" else value
        result["title"] = result["title"][:priority.start()] + " " + result["title"][priority.end():]

    duration = re.search(
        r"(?:^|\s)(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b",
        result["title"], re.I,
    )
    if duration:
        amount = float(duration.group(1))
        unit = duration.group(2).lower()
        result["minutes"] = max(1, round(amount * (60 if unit.startswith("h") else 1)))
        result["title"] = result["title"][:duration.start()] + " " + result["title"][duration.end():]

    repeat = re.search(
        r"(?:^|\s)every\s+(weekdays?|daily|day|weekly|week|monthly|month)\b",
        result["title"], re.I,
    )
    if repeat:
        value = repeat.group(1).lower()
        result["repeat"] = {
            "day": "daily", "week": "weekly", "month": "monthly", "weekday": "weekdays"
        }.get(value, value)
        result["title"] = result["title"][:repeat.start()] + " " + result["title"][repeat.end():]

    day_match = re.search(r"(?:^|\s)(today|tomorrow)\b", result["title"], re.I)
    if day_match:
        due_day = now.date() + (timedelta(days=1) if day_match.group(1).lower() == "tomorrow" else timedelta())
        remainder = result["title"][day_match.end():]
        time_match = re.match(r"\s*(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", remainder, re.I)
        hour, minute = 9, 0
        end = day_match.end()
        if time_match:
            hour = int(time_match.group(1))
            minute = int(time_match.group(2) or 0)
            suffix = (time_match.group(3) or "").lower()
            if suffix == "pm" and hour < 12:
                hour += 12
            elif suffix == "am" and hour == 12:
                hour = 0
            if hour > 23 or minute > 59:
                raise ValueError("Invalid task time")
            end += time_match.end()
        result["due"] = _iso(datetime.combine(due_day, datetime.min.time()).replace(hour=hour, minute=minute))
        result["title"] = result["title"][:day_match.start()] + " " + result["title"][end:]

    result["title"] = re.sub(r"\s{2,}", " ", result["title"]).strip(" -\t")
    if not result["title"]:
        raise ValueError("Add a task title along with its metadata")
    if not result["due"]:
        result["reminder_minutes"] = 0
    return result


def next_due(due: str, repeat: str) -> str:
    if not due or repeat not in REPEAT_CHOICES[1:]:
        return ""
    current = datetime.fromisoformat(due)
    if repeat == "daily":
        following = current + timedelta(days=1)
    elif repeat == "weekly":
        following = current + timedelta(days=7)
    elif repeat == "weekdays":
        following = current + timedelta(days=1)
        while following.weekday() >= 5:
            following += timedelta(days=1)
    else:
        year = current.year + (1 if current.month == 12 else 0)
        month = 1 if current.month == 12 else current.month + 1
        following = current.replace(year=year, month=month, day=min(current.day, calendar.monthrange(year, month)[1]))
    return _iso(following)


def reminder_due(task: dict, now: datetime | None = None) -> bool:
    if task.get("done") or not task.get("due") or task.get("reminded_at"):
        return False
    now = now or _now()
    due = datetime.fromisoformat(task["due"])
    minutes = int(task.get("reminder_minutes") or 0)
    return timedelta(0) <= due - now <= timedelta(minutes=minutes)


def apply_template(name: str, project_id: str = "") -> list[dict]:
    if name not in TEMPLATES:
        raise KeyError(f"Unknown template: {name}")
    stamp = _iso(_now())
    return [
        {
            "id": uuid.uuid4().hex[:12], "title": title, "done": False,
            "minutes": minutes, "actual_seconds": 0, "project_id": project_id,
            "priority": "normal", "due": "", "repeat": "", "reminder_minutes": 15,
            "notes": "", "created": stamp, "updated": stamp,
        }
        for title, minutes in TEMPLATES[name]
    ]


def _event_time(value: str) -> datetime | None:
    if not value or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        return None


def build_schedule(
    tasks: list[dict], events: list[dict], day: date | None = None,
    work_start: int = 9, work_end: int = 17, default_minutes: int = 25,
    project_id: str = "", not_before: datetime | None = None,
) -> dict:
    """Place tasks into free periods; never silently drop work that does not fit.
    not_before (e.g. now) keeps blocks out of time that has already gone by."""
    day = day or date.today()
    start = datetime.combine(day, datetime.min.time()).replace(hour=work_start)
    end = datetime.combine(day, datetime.min.time()).replace(hour=work_end)
    if end <= start:
        raise ValueError("Work end must be after work start")
    if not_before and not_before > start:
        nb = not_before.replace(second=0, microsecond=0)
        start = nb + timedelta(minutes=-nb.minute % 5)  # next 5-minute mark
        if start > end:
            start = end
    busy = []
    for event in events:
        event_start = _event_time(event.get("start", ""))
        event_end = _event_time(event.get("end", ""))
        if event_start and event_end and event_end > start and event_start < end:
            busy.append((max(start, event_start), min(end, event_end)))
    busy.sort()
    free = []
    cursor = start
    for busy_start, busy_end in busy:
        if busy_start > cursor:
            free.append([cursor, min(busy_start, end)])
        cursor = max(cursor, busy_end)
    if cursor < end:
        free.append([cursor, end])
    free = [period for period in free if period[1] > period[0]]

    candidates = [
        dict(t) for t in tasks
        if not t.get("done") and (not project_id or t.get("project_id", "") == project_id)
    ]
    rank = {"high": 0, "normal": 1, "low": 2}
    candidates.sort(key=lambda t: (rank.get(t.get("priority", "normal"), 1), t.get("due") or "9999"))
    for task in candidates:
        task["_schedule_minutes"] = max(5, int(task.get("minutes") or default_minutes))
    planned = sum(t["_schedule_minutes"] for t in candidates)
    available = sum(int((b - a).total_seconds() // 60) for a, b in free)

    blocks = []
    unscheduled = []
    period_index = 0
    for task in candidates:
        needed = timedelta(minutes=task["_schedule_minutes"])
        placed = False
        while period_index < len(free):
            period_start, period_end = free[period_index]
            if period_start + needed <= period_end:
                block_end = period_start + needed
                blocks.append({
                    "task_id": task["id"], "title": task["title"],
                    "start": _iso(period_start), "end": _iso(block_end),
                    "minutes": task["_schedule_minutes"],
                })
                free[period_index][0] = block_end
                placed = True
                break
            period_index += 1
        if not placed:
            unscheduled.append({k: v for k, v in task.items() if not k.startswith("_")})

    overcommitted = planned > available or bool(unscheduled)
    message = (
        f"Plan needs {planned} min, but only {available} min are free. "
        f"{len(unscheduled)} task(s) need another time."
        if overcommitted else f"Plan fits: {planned} of {available} available minutes."
    )
    return {
        "blocks": blocks, "unscheduled": unscheduled,
        "planned_minutes": planned, "available_minutes": available,
        "overcommitted": overcommitted, "message": message,
    }


def record_focus(task: dict, focus_log: list[dict], seconds: int, start: str, end: str) -> dict | None:
    seconds = int(seconds)
    if seconds <= 0:
        return None
    task["actual_seconds"] = int(task.get("actual_seconds") or 0) + seconds
    entry = {
        "id": uuid.uuid4().hex[:12], "task_id": task["id"],
        "project_id": task.get("project_id", ""), "title": task.get("title", ""),
        "planned_minutes": task.get("minutes"), "actual_seconds": seconds,
        "actual_minutes": round(seconds / 60, 2), "start": start, "end": end,
    }
    focus_log.append(entry)
    return entry


def calibrated_minutes(task: dict, focus_log: list[dict]) -> dict:
    base = int(task.get("minutes") or 25)
    ratios = []
    for entry in focus_log:
        if entry.get("project_id") != task.get("project_id", ""):
            continue
        planned = entry.get("planned_minutes")
        actual = entry.get("actual_minutes")
        if planned and actual and planned > 0:
            ratios.append(float(actual) / float(planned))
    if not ratios:
        return {"minutes": base, "samples": 0, "ratio": 1.0}
    ratio = max(0.5, min(3.0, median(ratios)))
    minutes = max(5, int((base * ratio + 2.5) // 5 * 5))
    return {"minutes": minutes, "samples": len(ratios), "ratio": ratio}


def backup_now(data: dict, target: str | Path, keep: int = 10) -> Path:
    target = Path(target)
    folder = target.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = folder / f"hermes-{stamp}.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    backups = sorted(folder.glob("hermes-*.json"), reverse=True)
    for old in backups[max(1, keep):]:
        old.unlink(missing_ok=True)
    return path
