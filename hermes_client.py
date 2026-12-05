"""Talks to the Hermes agent by running `hermes chat -Q --oneshot` in the background."""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal

FALLBACK_EXE = Path.home() / "AppData/Local/hermes/hermes-agent/.hermes/bin/hermes.exe"
TIMEOUT_SECONDS = 300
CURRENT_PROVIDER = ""
CURRENT_MODEL = ""  # empty = whatever Hermes is set to use


def find_hermes():
    exe = shutil.which("hermes")
    if exe:
        return exe
    if FALLBACK_EXE.exists():
        return str(FALLBACK_EXE)
    return None


def kill_tree(proc):
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            proc.kill()
    except Exception:
        pass


def ask_hermes(prompt, max_turns=6, holder=None):
    """Send a prompt to Hermes, return its text answer. Raises RuntimeError on failure.
    `holder` (a list) receives the running process so another thread can stop it."""
    exe = find_hermes()
    if not exe:
        raise RuntimeError("Hermes was not found on this computer")
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    cmd = ([exe, "chat", "--query-file", "-", "-Q", "--oneshot", "--max-turns", str(max_turns)]
           + (["--provider", CURRENT_PROVIDER] if CURRENT_PROVIDER else [])
           + (["-m", CURRENT_MODEL] if CURRENT_MODEL else []))
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace", creationflags=flags)
    if holder is not None:
        holder.append(p)
    try:
        stdout, stderr = p.communicate(prompt, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        kill_tree(p)
        raise RuntimeError("Hermes took too long to answer")
    out = stdout.strip()
    if p.returncode != 0 and not out:
        raise RuntimeError(stderr.strip()[-200:] or "Hermes failed")
    return out


def extract_json(text):
    """Find the first JSON object/array in text (handles ```json fences and chatter)."""
    dec = json.JSONDecoder()
    for attempt in (text, _loosen_json(text)):
        for i, ch in enumerate(attempt):
            if ch in "[{":
                try:
                    return dec.raw_decode(attempt[i:])[0]
                except ValueError:
                    continue
    raise ValueError("Hermes did not return usable data")


def _loosen_json(text):
    """Fix the slips small models make in JSON: // comments, trailing commas, curly quotes."""
    text = re.sub(r"(?m)^\s*//.*$", "", text)
    text = text.replace("“", '"').replace("”", '"')
    return re.sub(r",\s*([}\]])", r"\1", text)


_LIST_ITEM = re.compile(r"^\s*(?:\d{1,2}[.)]|[-*•])\s+(?:\[[ xX]?\]\s*)?(.+?)\s*$")


def chat_from_text(text):
    """A chat answer that isn't JSON (small models sometimes write a plain list such as
    "Created 3 tasks: 1. **Draft intro** - outline ...", or JSON that is cut off). Keep the text
    as the reply and read the numbered or bulleted lines as tasks, so what Hermes says it added
    really is added."""
    text = str(text)
    if '"reply"' in text or '"tasks"' in text:  # broken JSON: salvage the pieces
        def strings(s):
            return [json.loads(f'"{x}"') for x in re.findall(r'"((?:[^"\\]|\\.)*)"', s)]
        reply = re.search(r'"reply"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
        today = re.search(r'"today"\s*:\s*\[(.*?)(?:\]|$)', text, re.S)
        titles = re.findall(r'"title"\s*:\s*"((?:[^"\\]|\\.)*)"', text.split('"events"')[0])
        try:
            return {"reply": json.loads(f'"{reply.group(1)}"') if reply else "",
                    "tasks": [{"title": json.loads(f'"{t}"')} for t in titles][:15],
                    "today": strings(today.group(1)) if today else []}
        except ValueError:
            pass
    tasks = []
    for line in str(text).splitlines():
        m = _LIST_ITEM.match(line)
        if not m:
            continue
        title = m.group(1)
        bold = re.match(r"\*\*(.+?)\*\*", title)
        if bold:  # "**Short title** - longer description": the bold part is the title
            title = bold.group(1)
        else:
            title = re.split(r"\s+[–—-]\s+|:\s", title, maxsplit=1)[0]
        title = re.sub(r"[*_`]+", "", title).strip(" .;:")
        mins = re.search(r"\((\d{1,3})\s*(?:min|m)\b", m.group(1))
        if 2 < len(title) <= 120:
            tasks.append({"title": title, "minutes": int(mins.group(1)) if mins else None})
    return {"reply": str(text).strip(), "tasks": tasks[:15]}


class HermesJob(QThread):
    """Runs one prompt. Emits done(kind, data, context) or failed(kind, message)."""
    done = pyqtSignal(str, object, object)
    failed = pyqtSignal(str, str, object)

    def __init__(self, kind, prompt, context=None, parent=None):
        super().__init__(parent)
        self.kind, self.prompt, self.context = kind, prompt, context
        self.cancelled = False
        self._proc = []

    def cancel(self):
        self.cancelled = True
        for p in self._proc:
            kill_tree(p)

    def run(self):
        try:
            text = ask_hermes(self.prompt, holder=self._proc)
            if self.cancelled:
                raise RuntimeError("Stopped")
            if self.kind == "chat":
                try:
                    data = extract_json(text)
                except Exception:
                    data = chat_from_text(text)
            else:
                data = extract_json(text)
            self.done.emit(self.kind, data, self.context)
        except Exception as e:
            self.failed.emit(self.kind, "Stopped" if self.cancelled else str(e), self.context)


JSON_RULE = ("Answer with ONLY one JSON object, no explanation, no markdown. "
             "Keep every task title short (under 70 characters) and concrete.")

def project_tasks_prompt(title, description, existing_groups=()):
    groups_txt = ", ".join(existing_groups) or "(none yet)"
    return (
        f"The user is starting a research project: \"{title}\".\n"
        f"Goal and description: {description or '(none given)'}\n"
        f"Task groups the project already has: {groups_txt}\n"
        "Suggest 5-12 concrete, small tasks to move this project forward, organised into 2-4 groups "
        "(for example Analysis, Figures, Writing). Reuse an existing group name when a task belongs there. "
        "Each task should be a specific action doable in 15-60 minutes; order groups and tasks logically. "
        "Keep each group to at most 6 tasks.\n"
        'Format: {"groups": [{"title": "...", "tasks": [{"title": "...", "minutes": 25}]}]}\n' + JSON_RULE)


def replan_prompt(now, free_minutes, work_end, tasks, events):
    """tasks: [{"id", "title", "minutes" (calibrated), "due", "priority", "group"}]"""
    lines = "\n".join(
        f'{t["id"]}: {t["title"]} ~{t["minutes"]} min'
        + (f', due {t["due"]}' if t.get("due") else "")
        + (f', priority {t["priority"]}' if t.get("priority", "normal") != "normal" else "")
        + (f', group {t["group"]}' if t.get("group") else "")
        for t in tasks) or "(none)"
    ev = "\n".join(f"- {e}" for e in events) or "(none)"
    total = sum(t["minutes"] for t in tasks)
    return (
        f"You are the planner inside the user's productivity app. It is {now.strftime('%A %H:%M')}; "
        f"the work day ends at {work_end}:00.\n"
        f"Free time left today (after calendar events): {free_minutes} min. "
        f"Open tasks need about {total} min (estimates already adjusted for how long this user really takes).\n"
        f"Remaining calendar events today:\n{ev}\n"
        f"Open tasks (id: title ~minutes, due, priority, group):\n{lines}\n"
        "Choose what to keep for the rest of today so it fits in the free time, and what to defer to tomorrow. "
        "Keep anything due today or overdue unless it truly cannot fit. Prefer finishing a group that is "
        "nearly done over starting a new one.\n"
        'Format: {"keep": ["<id>", ...], "defer": ["<id>", ...], '
        '"note": "one or two sentences explaining the plan"}\n' + JSON_RULE)


def plan_day_prompt(today, carried, meetings="", stats=None):
    carried_txt = "\n".join(f"- {t}" for t in carried) or "(none)"
    cal = ""
    if meetings:
        cal = ("The user's calendar for today (busy times - do NOT schedule tasks over these; "
               "fit tasks into the gaps and keep the total realistic):\n" + meetings + "\n")
    
    stats_txt = ""
    if stats:
        # Calculate average bias (actual / estimate)
        ratios = [s["actual"] / s["estimate"] for s in stats if s["estimate"] > 0]
        if ratios:
            avg_ratio = sum(ratios) / len(ratios)
            bias = "underestimates" if avg_ratio > 1 else "overestimates"
            stats_txt = f"Planning context: The user typically {bias} their tasks by {abs(avg_ratio - 1):.1%} on average.\n"
    
    return (
        f"You are the planner inside the user's productivity app. Today is {today}.\n"
        "Plan the user's day: use what you know about them (your memory, scheduled jobs, "
        "workouts, nutrition) to suggest 4-7 realistic tasks.\n"
        + stats_txt + cal +
        f"Unfinished tasks already carried over from before (do not repeat):\n{carried_txt}\n"
        "Order tasks by when to do them. Mention a meeting in a title only if the task is prep for it.\n"
        'Format: {"tasks": [{"title": "...", "minutes": 25}]}\n' + JSON_RULE)


def breakdown_prompt(title):
    return (
        f'The user added this to-do: "{title}".\n'
        "If it is already specific and doable in one sitting (under about 45 minutes), "
        'return {"tasks": [{"title": "<same>", "minutes": N}]}.\n'
        "If it is vague or big, split it into 3-6 small concrete steps in the order to do them: "
        '{"tasks": [{"title": "...", "minutes": N}]}.\n' + JSON_RULE)


def after_session_prompt(done_text, tasks):
    lines = "\n".join(f'{t["id"]}: {t["title"]} [{"done" if t["done"] else "open"}]' for t in tasks)
    return (
        "The user just finished a focus (Pomodoro) work session. What they said they did:\n"
        f'"{done_text}"\n\nCurrent to-do list (id: title [status]):\n{lines or "(empty)"}\n\n'
        "Decide which open tasks are now complete, add any new follow-up tasks needed, "
        "and pick the single best task to do next.\n"
        'Format: {"completed": ["<id>", ...], "new_tasks": [{"title": "...", "minutes": N}], '
        '"next": "<id or exact title of the task to do next>", '
        '"message": "one or two friendly sentences to the user"}\n' + JSON_RULE)


def categorize_prompt(titles):
    lines = "\n".join(f"- {t}" for t in titles)
    return (
        "Sort each calendar event title into exactly one category: workout, work, meeting, study, "
        "personal, meal, other. Use the meaning of the title (e.g. 'Leg day' is workout, "
        "'Coffee with Sam' is personal, 'Sprint planning' is meeting).\n"
        f"Titles:\n{lines}\n"
        'Format: {"categories": {"<title exactly as given>": "<category>"}}\n' + JSON_RULE)


def review_prompt(day_label, done, left, sessions, focus_minutes, usage, mood, note, week):
    done_txt = "\n".join(f"- {t}" for t in done) or "(nothing ticked off)"
    left_txt = "\n".join(f"- {t}" for t in left) or "(none)"
    usage_txt = "\n".join(f"- {a}: {m} min" for a, m in usage) or "(not tracked)"
    week_txt = ", ".join(f"{d}: {m} min" for d, m in week) or "(no data)"
    feel = f"They rated the day: {mood}." if mood else "They did not rate the day."
    return (
        f"You are the coach inside the user's productivity app. Write their end-of-day review for {day_label}.\n"
        f"Focus sessions: {sessions} ({focus_minutes} min of focused work).\n"
        f"Focus minutes over the last 7 days: {week_txt}\n"
        f"Tasks finished:\n{done_txt}\n"
        f"Tasks still open:\n{left_txt}\n"
        f"Time per app (tracked while the nudge option was on):\n{usage_txt}\n"
        f"{feel} Their note: \"{note or '(none)'}\"\n"
        "Be warm, honest and specific; no generic praise. For each open task decide whether to carry it "
        "to tomorrow (keep) or let it go (drop - only if it looks stale, done elsewhere or no longer useful). "
        "Suggest at most 3 NEW tasks for tomorrow, only if clearly useful.\n"
        'Format: {"summary": "2-3 sentences about how the day went", "wins": ["short win", ...], '
        '"keep": ["<exact open task title>"], "drop": ["<exact open task title>"], '
        '"tomorrow": [{"title": "...", "minutes": 25}], "tip": "one practical suggestion for tomorrow"}\n'
        + JSON_RULE)


def chat_prompt(history, todos, message, events=None, waiting=None):
    """todos: open tasks on the user's Today list. waiting: open tasks that are NOT on Today
    (cleared, or only in a project), which Hermes can put back on Today by exact title."""
    from datetime import datetime as _dt
    now = _dt.now()
    ev_txt = "\n".join(f"- {e}" for e in (events or [])) or "(none)"
    past = "\n".join(f"{who}: {txt}" for who, txt in history[-6:]) or "(start of chat)"
    todo_txt = "\n".join(f"- {t}" for t in todos) or "(empty)"
    wait_txt = "\n".join(f"- {t}" for t in (waiting or [])[:30]) or "(none)"
    return (
        "You are Hermes, the assistant chat inside the user's to-do app. "
        "The user types things they need to do or asks questions.\n"
        "If they mention new things to do, break them into small concrete steps (each doable in "
        "5-45 minutes, in the order to do them) and put them in tasks. They go on the user's Today list. "
        "If they want to work on things they already have that are not on Today (for example "
        "\"make my todos\" or \"add my abstract tasks to today\"), put those tasks' exact titles in today "
        "instead of making copies. "
        "If it is a question or chat with nothing to do, leave tasks and today empty and just answer. "
        "Do not repeat tasks already on Today. Only say you added something if it is in tasks or today.\n"
        "If they ask you to schedule, book, or put something in their calendar (or to plan things at set times), "
        "put each one in events with a start time and a category. Categories: workout, work, meeting, study, personal, meal, other. "
        "Use start as local time 'YYYY-MM-DD HH:MM' (24h) and minutes as the length. Never overlap existing events. "
        "Leave events empty unless they want something on the calendar.\n"
        f"Now: {now.strftime('%A %Y-%m-%d %H:%M')}\n"
        f"Upcoming calendar events:\n{ev_txt}\n"
        f"On Today now:\n{todo_txt}\n"
        f"Open tasks not on Today (in projects or cleared):\n{wait_txt}\n"
        f"Recent chat:\n{past}\n"
        f"User: {message}\n"
        'Format: {"reply": "short friendly answer (1-3 sentences)", '
        '"tasks": [{"title": "...", "minutes": 25}], '
        '"today": ["<exact title of a task not on Today>"], '
        '"events": [{"title": "...", "start": "2026-01-31 18:00", "minutes": 60, "category": "workout"}]}\n' + JSON_RULE)
