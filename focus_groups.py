"""Task groups, "Work on group" mode, the afternoon check and replanning: the rules.

No Qt here, so everything can be tested on its own. main_window.py wires these into the UI.

Data (all in app_data.json):
  project["groups"]  = [{"id", "title", "order"}]
  task["group_id"]   = ""            (empty = Ungrouped)
  data["active_group"] = {"project_id", "group_id", "started"} or None
  data["settings"]   = see DEFAULT_SETTINGS
  data["checkin"]    = afternoon-check bookkeeping (last focus end, last task done, nudges today)
"""
from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime, time, timedelta

DEFAULT_SETTINGS = {
    "due_soon_days": 3,           # a group gets a "due soon" badge if a task is due within this many days
    "checkin_start": "13:00",     # afternoon check window
    "checkin_end": "17:00",
    "checkin_weekdays_only": True,
    "checkin_gap_minutes": 75,    # nudge after this long with no focus session and no finished task
    "checkin_daily_cap": 2,       # at most this many nudges a day
    "checkin_idle_seconds": 600,  # only nudge if you used the computer within this many seconds
    "overload_check_hour": 16,    # once a day at this hour: is there more work left than free time?
    "work_end_hour": 17,          # end of the working day, for "free time left today"
    "ramble_model": "small.en",   # faster-whisper model for Ramble -> project voice input
}

PRIORITY_RANK = {"high": 0, "normal": 1, "low": 2}


# ---------------------------------------------------------------- project deletion
def delete_project(data: dict, project_id: str, delete_tasks: bool = False,
                   now: float | None = None) -> dict:
    """Delete a project and return the deep-copied state needed to undo it."""
    import sync_store

    projects = data.setdefault("projects", [])
    project_index = next((i for i, p in enumerate(projects) if p.get("id") == project_id), None)
    if project_index is None:
        raise KeyError(project_id)
    project = projects.pop(project_index)
    affected = [(i, t) for i, t in enumerate(data.setdefault("tasks", []))
                if t.get("project_id") == project_id]
    deleted_task_ids = [t["id"] for _, t in affected] if delete_tasks else []
    references = {}
    if data.get("selected_project_id") == project_id:
        references["selected_project_id"] = project_id
        replacement = projects[min(project_index, len(projects) - 1)] if projects else None
        data["selected_project_id"] = replacement.get("id", "") if replacement else ""
    active_group = data.get("active_group")
    if isinstance(active_group, dict) and active_group.get("project_id") == project_id:
        references["active_group"] = copy.deepcopy(active_group)
        data["active_group"] = None
    group_last_worked = data.get("group_last_worked")
    if isinstance(group_last_worked, dict) and any(k.startswith(project_id + "/") for k in group_last_worked):
        references["group_last_worked"] = copy.deepcopy(group_last_worked)
        data["group_last_worked"] = {
            k: v for k, v in group_last_worked.items() if not k.startswith(project_id + "/")
        }
    draft = data.get("ramble_draft")
    if isinstance(draft, dict) and draft.get("project_id") == project_id:
        references["ramble_draft"] = copy.deepcopy(draft)
        draft["project_id"] = ""
    if deleted_task_ids:
        deleted_ids = set(deleted_task_ids)
        plans = data.get("daily_plan")
        if isinstance(plans, dict) and any(
                isinstance(plan, dict) and any(b.get("task_id") in deleted_ids for b in plan.get("blocks", [])
                                               if isinstance(b, dict))
                for plan in plans.values()):
            references["daily_plan"] = copy.deepcopy(plans)
            for plan in plans.values():
                if isinstance(plan, dict) and isinstance(plan.get("blocks"), list):
                    plan["blocks"] = [b for b in plan["blocks"]
                                      if not isinstance(b, dict) or b.get("task_id") not in deleted_ids]
        aside = data.get("today_aside")
        if isinstance(aside, dict) and any(task_id in deleted_ids for task_id in aside.get("ids", [])):
            references["today_aside"] = copy.deepcopy(aside)
            aside["ids"] = [task_id for task_id in aside["ids"] if task_id not in deleted_ids]
        stats = data.get("planning_stats")
        if isinstance(stats, list) and any(isinstance(s, dict) and s.get("task_id") in deleted_ids for s in stats):
            references["planning_stats"] = copy.deepcopy(stats)
            data["planning_stats"] = [s for s in stats
                                      if not isinstance(s, dict) or s.get("task_id") not in deleted_ids]
    focus_log = data.get("focus_log")
    if isinstance(focus_log, list) and any(isinstance(e, dict) and e.get("project_id") == project_id
                                           for e in focus_log):
        references["focus_log"] = copy.deepcopy(focus_log)
        data["focus_log"] = [e for e in focus_log
                             if not isinstance(e, dict) or e.get("project_id") != project_id]
    sync_store.record_tombstone(data, "projects", project_id, now)
    for task_id in deleted_task_ids:
        sync_store.record_tombstone(data, "tasks", task_id, now)
    undo = {
        "project": copy.deepcopy(project),
        "project_index": project_index,
        "tasks": [copy.deepcopy(t) for _, t in affected],
        "task_indexes": [i for i, _ in affected],
        "deleted_task_ids": deleted_task_ids,
        "project_tombstone": ("projects", project_id),
        "references": references,
    }
    if delete_tasks:
        data["tasks"] = [t for t in data["tasks"] if t.get("project_id") != project_id]
    else:
        for _, task in affected:
            task["project_id"] = ""
            task["group_id"] = ""
    return undo


# ---------------------------------------------------------------- data upgrade
def migrate(data: dict) -> dict:
    """Bring older app_data.json files up to date. Safe to run on every load."""
    for project in data.setdefault("projects", []):
        if not project.get("title") and project.get("name"):
            project["title"] = project["name"]
        project.pop("name", None)
        project.setdefault("title", "Untitled project")
        project.setdefault("description", "")
        groups = project.setdefault("groups", [])
        for i, group in enumerate(groups):
            group.setdefault("id", uuid.uuid4().hex[:8])
            group.setdefault("title", "Group")
            group.setdefault("order", i)
    for task in data.setdefault("tasks", []):
        task.setdefault("group_id", "")
    settings = data.setdefault("settings", {})
    for key, value in DEFAULT_SETTINGS.items():
        settings.setdefault(key, value)
    data.setdefault("active_group", None)
    data.setdefault("checkin", {})
    data.setdefault("group_last_worked", {})
    return data


def settings(data: dict) -> dict:
    return {**DEFAULT_SETTINGS, **(data.get("settings") or {})}


# ---------------------------------------------------------------- lookups
def find_project(data, project_id):
    return next((p for p in data.get("projects", []) if p.get("id") == project_id), None)


def find_group(project, group_id):
    return next((g for g in (project or {}).get("groups", []) if g.get("id") == group_id), None)


def resolve_group(project, group_id):
    """Like find_group, but a project's ungrouped tasks (group_id "") count as a group of
    their own, so a project with no groups can still be worked on."""
    if project and group_id == "":
        return {"id": "", "title": "All tasks" if not project.get("groups") else "Ungrouped", "order": 1e9}
    return find_group(project, group_id)


def find_group_by_title(project, title):
    title = title.casefold().replace("_", " ").replace("-", " ")
    return next((g for g in (project or {}).get("groups", [])
                 if g.get("title", "").casefold().replace("_", " ").replace("-", " ") == title), None)


def find_project_by_title(data, title):
    title = title.casefold().replace("_", " ").replace("-", " ")
    return next((p for p in data.get("projects", [])
                 if p.get("title", "").casefold().replace("_", " ").replace("-", " ") == title), None)


def add_group(project, title):
    groups = project.setdefault("groups", [])
    group = {"id": uuid.uuid4().hex[:8], "title": title.strip()[:120],
             "order": max((g.get("order", 0) for g in groups), default=-1) + 1}
    groups.append(group)
    return group


def group_key(project_id, group_id):
    return f"{project_id}/{group_id}"


def group_label(data, project_id, group_id):
    project = find_project(data, project_id)
    group = resolve_group(project, group_id)
    return f"{(project or {}).get('title', 'Project')} → {(group or {}).get('title', 'Group')}"


def open_tasks_in_group(data, project_id, group_id):
    return [t for t in data.get("tasks", [])
            if not t.get("done") and t.get("project_id") == project_id and t.get("group_id", "") == group_id]


# ---------------------------------------------------------------- next task
def _due(task):
    try:
        return datetime.fromisoformat(task["due"]) if task.get("due") else None
    except ValueError:
        return None


def next_task_in_group(tasks: list[dict]) -> dict | None:
    """The task to work on next: earliest due date, then priority (high > normal > low), then list order."""
    candidates = [(i, t) for i, t in enumerate(tasks) if not t.get("done")]
    if not candidates:
        return None

    def key(item):
        i, t = item
        due = _due(t)
        return (due is None, due or datetime.max, PRIORITY_RANK.get(t.get("priority", "normal"), 1), i)
    return min(candidates, key=key)[1]


# ---------------------------------------------------------------- group picker
def is_due_soon(task, now, days):
    due = _due(task)
    return due is not None and due <= now + timedelta(days=days)


def group_summaries(data: dict, now: datetime | None = None) -> list[dict]:
    """Every group that still has open tasks, for the picker. Due-soon groups come first."""
    now = now or datetime.now()
    days = settings(data)["due_soon_days"]
    out = []
    for project in data.get("projects", []):
        groups = sorted(project.get("groups", []), key=lambda g: g.get("order", 0))
        for group in groups + [resolve_group(project, "")]:
            tasks = open_tasks_in_group(data, project["id"], group["id"])
            if not tasks:
                continue
            dues = [d for d in (_due(t) for t in tasks) if d]
            out.append({
                "project_id": project["id"], "group_id": group["id"],
                "project": project.get("title", ""), "title": group.get("title", ""),
                "open": len(tasks), "minutes": sum(int(t.get("minutes") or 25) for t in tasks),
                "due_soon": any(is_due_soon(t, now, days) for t in tasks),
                "next_due": min(dues).isoformat(timespec="minutes") if dues else "",
            })
    out.sort(key=lambda s: (not s["due_soon"], s["next_due"] or "9999"))
    return out


def summary_text(s: dict) -> str:
    badge = "  · due soon" if s["due_soon"] else ""
    return f"{s['project']} → {s['title']}  ({s['open']} open · {s['minutes']} min){badge}"


def pick_group(data: dict, now: datetime | None = None, exclude: tuple = ()) -> dict | None:
    """For the afternoon nudge: a due-soon group first, otherwise the group worked on most recently."""
    groups = [s for s in group_summaries(data, now) if (s["project_id"], s["group_id"]) != tuple(exclude)]
    if not groups:
        return None
    due = [s for s in groups if s["due_soon"]]
    if due:
        return due[0]
    worked = data.get("group_last_worked", {})
    recent = [s for s in groups if group_key(s["project_id"], s["group_id"]) in worked]
    if recent:
        return max(recent, key=lambda s: worked[group_key(s["project_id"], s["group_id"])])
    return None


# ---------------------------------------------------------------- afternoon check
def _clock(value: str) -> time:
    h, m = (int(x) for x in value.split(":"))
    return time(h, m)


def _parse(value):
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def should_nudge(state: dict, now: datetime) -> bool:
    """Decide whether the afternoon check should nudge you now.

    state keys: settings, timer_running, timer_paused, last_focus_end, last_task_done,
    idle_seconds, in_meeting, last_nudge, nudges_today.
    """
    cfg = {**DEFAULT_SETTINGS, **(state.get("settings") or {})}
    if cfg["checkin_weekdays_only"] and now.weekday() >= 5:
        return False
    if not _clock(cfg["checkin_start"]) <= now.time() < _clock(cfg["checkin_end"]):
        return False
    if state.get("timer_running") or state.get("timer_paused"):
        return False
    if state.get("in_meeting"):
        return False
    if state.get("idle_seconds", 0) >= cfg["checkin_idle_seconds"]:
        return False
    if state.get("nudges_today", 0) >= cfg["checkin_daily_cap"]:
        return False
    gap = timedelta(minutes=cfg["checkin_gap_minutes"])
    marks = [m for m in (_parse(state.get("last_focus_end")), _parse(state.get("last_task_done")))
             if m and m.date() == now.date()]
    # the quiet stretch started at today's last session or finished task (or midnight if neither yet)
    gap_start = max(marks) if marks else datetime.combine(now.date(), time(0, 0))
    if now - gap_start <= gap:
        return False
    last_nudge = _parse(state.get("last_nudge"))
    if last_nudge and last_nudge >= gap_start:
        return False  # already nudged in this quiet stretch
    return True


def nudge_message(s: dict) -> str:
    n = s["open"]
    return f"{s['title']} has {n} task{'s' if n != 1 else ''} ({s['minutes']} min). Start?"


# ---------------------------------------------------------------- free time and replanning
def _event_bounds(event):
    start, end = event.get("start", ""), event.get("end", "")
    if not start or re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
        return None  # all-day events don't block time
    try:
        a = datetime.fromisoformat(start.replace("Z", "+00:00"))
        b = datetime.fromisoformat(end.replace("Z", "+00:00")) if end else a
    except ValueError:
        return None
    if a.tzinfo:
        a = a.astimezone().replace(tzinfo=None)
    if b.tzinfo:
        b = b.astimezone().replace(tzinfo=None)
    return a, b


def in_meeting(events, now):
    for e in events or []:
        bounds = _event_bounds(e)
        if bounds and bounds[0] <= now < bounds[1]:
            return True
    return False


def free_minutes_left(events, now: datetime, work_end_hour: int = 17) -> int:
    """Minutes between now and the end of the work day that no calendar event covers."""
    end = datetime.combine(now.date(), time(min(23, work_end_hour)))
    if now >= end:
        return 0
    busy = []
    for e in events or []:
        bounds = _event_bounds(e)
        if bounds and bounds[1] > now and bounds[0] < end:
            busy.append((max(now, bounds[0]), min(end, bounds[1])))
    busy.sort()
    free, cursor = 0, now
    for a, b in busy:
        if a > cursor:
            free += (a - cursor).total_seconds()
        cursor = max(cursor, b)
    free += max(0.0, (end - cursor).total_seconds())
    return int(free // 60)


def remaining_estimate(tasks, minutes_for=None) -> int:
    minutes_for = minutes_for or (lambda t: int(t.get("minutes") or 25))
    return sum(minutes_for(t) for t in tasks if not t.get("done"))


def apply_replan(tasks: list[dict], plan: dict, now: datetime | None = None) -> list[dict]:
    """Defer the tasks Hermes chose (due tomorrow at 9:00). Returns the deferred tasks."""
    now = now or datetime.now()
    tomorrow = datetime.combine(now.date() + timedelta(days=1), time(9, 0)).isoformat(timespec="minutes")
    ids = {str(i) for i in plan.get("defer", [])}
    moved = []
    for t in tasks:
        if t.get("id") in ids and not t.get("done"):
            t["due"] = tomorrow
            t.pop("reminded_at", None)
            moved.append(t)
    return moved


def clean_replan(plan, tasks) -> dict:
    """Keep only ids that exist and are open; anything not deferred is kept."""
    open_ids = [t["id"] for t in tasks if not t.get("done")]
    plan = plan if isinstance(plan, dict) else {}
    defer = [i for i in (str(x) for x in plan.get("defer", [])) if i in open_ids]
    keep = [i for i in open_ids if i not in defer]
    return {"keep": keep, "defer": defer, "note": str(plan.get("note", "")).strip()[:400]}


def ai_groups(data) -> list[dict]:
    """Normalise Hermes's AI-suggest answer to [{"title", "tasks": [{"title", "minutes"}]}].

    Accepts the grouped format and the older flat {"tasks": [...]} one."""
    if not isinstance(data, dict):
        return []
    groups = data.get("groups")
    if not isinstance(groups, list):
        groups = [{"title": "", "tasks": data.get("tasks", [])}]
    out = []
    for g in groups:
        if not isinstance(g, dict):
            continue
        tasks = []
        for t in g.get("tasks", []) or []:
            if isinstance(t, str):
                t = {"title": t}
            if not isinstance(t, dict):
                continue
            title = str(t.get("title", "")).strip()[:120]
            m = t.get("minutes")
            if title:
                tasks.append({"title": title, "minutes": int(m) if isinstance(m, (int, float)) and 0 < m < 600 else 25})
        if tasks:
            out.append({"title": str(g.get("title", "")).strip()[:120], "tasks": tasks})
    return out


def is_today(stamp, now=None):
    dt = _parse(stamp)
    return bool(dt) and dt.date() == (now or datetime.now()).date()
