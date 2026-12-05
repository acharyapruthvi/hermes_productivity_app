"""Web access to the running desktop app (e.g. from your MacBook over Tailscale).

The server lives inside the desktop app, so the browser sees the same live state:
tasks, the focus timer, Pixel, Hermes chat and the Daily Review.

Safety:
* Listens only on 127.0.0.1 and this PC's Tailscale address (100.x.y.z), never on
  0.0.0.0, so only devices signed in to your tailnet can reach it.
* You sign in once with the access key; the browser then keeps a session cookie
  (HttpOnly, SameSite=Strict). Changes must also send an X-Hermes header (CSRF guard).
* Every app change runs on the Qt GUI thread, so the web and the desktop never race.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

import focus_groups as fg
import ramble
import theme
from planning import parse_quick_add

ROOT = Path(__file__).parent
WEB_DIR = ROOT / "web"
DEFAULT_PORT = 8787
HTTPS_PORT = 8443  # tailscale serve --bg --https=8443 http://127.0.0.1:8787
COOKIE = "hermes_session"
TAILSCALE_EXE = r"C:\Program Files\Tailscale\tailscale.exe"


# ---------------------------------------------------------------------------
# Access key
# ---------------------------------------------------------------------------
def load_or_create_key(config_dir: Path) -> str:
    env = os.environ.get("HERMES_ACCESS_KEY", "").strip()
    if env:
        return env
    for f in (config_dir / "web_key.txt", WEB_DIR / "access_key.txt"):
        try:
            k = f.read_text(encoding="utf-8").strip()
            if k:
                return k
        except OSError:
            pass
    key = secrets.token_urlsafe(12)
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "web_key.txt").write_text(key, encoding="utf-8")
    return key


def tailscale_ip() -> str | None:
    exe = TAILSCALE_EXE if os.path.exists(TAILSCALE_EXE) else "tailscale"
    try:
        r = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=5,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)
        ip = (r.stdout or "").strip().splitlines()[0].strip() if r.returncode == 0 and r.stdout.strip() else ""
        return ip if ip.startswith("100.") else None
    except Exception:  # noqa
        return None


def tailscale_name() -> str | None:
    exe = TAILSCALE_EXE if os.path.exists(TAILSCALE_EXE) else "tailscale"
    try:
        r = subprocess.run([exe, "status", "--self", "--json"], capture_output=True, timeout=5,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)
        d = json.loads(r.stdout.decode("utf-8-sig"))
        return (d.get("Self", {}).get("DNSName") or "").rstrip(".") or None
    except Exception:  # noqa
        return None


# ---------------------------------------------------------------------------
# Run code on the GUI thread from a server thread
# ---------------------------------------------------------------------------
class _Bridge(QObject):
    request = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.request.connect(self._run)

    def _run(self, job):
        try:
            job["result"] = job["fn"]()
        except Exception as e:  # noqa
            job["error"] = e
        finally:
            job["event"].set()


# ---------------------------------------------------------------------------
class WebServer(QObject):
    status_changed = pyqtSignal(str)

    def __init__(self, window, config_dir: Path, port: int = DEFAULT_PORT):
        super().__init__(window)
        self.w = window
        self.port = port
        self.key = load_or_create_key(config_dir)
        self.token = hmac.new(self.key.encode(), b"hermes-web-session-v1", hashlib.sha256).hexdigest()
        self.bridge = _Bridge()
        self.servers: dict[str, ThreadingHTTPServer] = {}
        self.ts_ip: str | None = None
        self.ts_name: str | None = None
        self.icon_png = b""
        self.fails: dict[str, list[float]] = {}
        self._cal_cache: dict = {}
        from push_notify import PushNotifier
        self.push = PushNotifier(config_dir)
        self.retry = QTimer(self)
        self.retry.timeout.connect(self._bind_tailscale)

    # ---- lifecycle
    def start(self):
        from pet_widget import render_icon_png
        self.icon_png = render_icon_png(256)
        self._serve("127.0.0.1")
        self._bind_tailscale()
        if not self.ts_ip:
            self.retry.start(30_000)  # Tailscale may connect after login

    def stop(self):
        self.retry.stop()
        for s in self.servers.values():
            threading.Thread(target=lambda s=s: (s.shutdown(), s.server_close()), daemon=True).start()
        self.servers.clear()
        self.status_changed.emit(self.status_text())

    def _bind_tailscale(self):
        ip = tailscale_ip()
        if ip and ip not in self.servers:
            self.ts_ip = ip
            self.ts_name = tailscale_name()
            self._serve(ip)
        if self.ts_ip in self.servers:
            self.retry.stop()
        self.status_changed.emit(self.status_text())

    def _serve(self, host):
        try:
            srv = ThreadingHTTPServer((host, self.port), _make_handler(self))
        except OSError as e:
            print(f"[web] could not listen on {host}:{self.port}: {e}", file=sys.stderr)
            return
        srv.daemon_threads = True
        self.servers[host] = srv
        threading.Thread(target=srv.serve_forever, name=f"web-{host}", daemon=True).start()

    def running(self):
        return bool(self.servers)

    def urls(self):
        out = []
        if self.ts_name:  # HTTPS through `tailscale serve --https=8443` (needed for notifications)
            out.append(f"https://{self.ts_name}:{HTTPS_PORT}")
            out.append(f"http://{self.ts_name.split('.')[0]}:{self.port}")
        if self.ts_ip:
            out.append(f"http://{self.ts_ip}:{self.port}")
        return out

    def status_text(self):
        if not self.servers:
            return "Off"
        return "On" if self.ts_ip in self.servers else "Waiting for Tailscale"

    # ---- helpers for handlers
    def gui(self, fn, timeout=15):
        job = {"fn": fn, "event": threading.Event()}
        self.bridge.request.emit(job)
        if not job["event"].wait(timeout):
            raise TimeoutError("The desktop app is busy, try again")
        if "error" in job:
            raise job["error"]
        return job.get("result")

    def check_token(self, value):
        return bool(value) and hmac.compare_digest(value, self.token)

    def login_allowed(self, ip):
        now = time.time()
        recent = [t for t in self.fails.get(ip, []) if now - t < 600]
        self.fails[ip] = recent
        return len(recent) < 10

    def calendar(self, start: date, days: int):
        from calendar_client import fetch_range
        from calendar_view import CATEGORIES, category_of
        key = (start.isoformat(), days)
        hit = self._cal_cache.get(key)
        if hit and time.time() - hit[0] < 120:
            return hit[1]
        events = []
        for e in fetch_range(start, start + timedelta(days=days)):
            cat = category_of(e)
            events.append({"id": e.get("id"), "title": e.get("summary", "(no title)"), "start": e.get("start", ""),
                           "end": e.get("end", ""), "location": e.get("location", ""),
                           "category": cat, "color": CATEGORIES[cat][0]})
        self._cal_cache[key] = (time.time(), events)
        return events


# ---------------------------------------------------------------------------
# State and actions (these run on the GUI thread)
# ---------------------------------------------------------------------------
def snapshot(w):
    from pet_widget import CHARACTERS, PET_COLORS, PET_SPECS, STATE_LABELS
    p = w.pet
    hour = datetime.now().hour
    return {
        "greeting": "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening",
        "date": datetime.now().strftime("%A, %B %d").replace(" 0", " "),
        "today": date.today().isoformat(),
        "tasks": [dict(t, pending=bool(t.get("pending"))) for t in w.data["tasks"]],
        "projects": [dict(p, title=p.get("title") or p.get("name", "")) for p in w.data.get("projects", [])],
        "selected_project_id": w.data.get("selected_project_id", ""),
        "group_summaries": fg.group_summaries(w.data),
        "active_group": w.active_group(),
        "banner": w.banner_state(),
        "aside": sorted(w.aside_ids()),
        "order": _task_order(w),
        "replan": _replan_data(w),
        "sessions": w.data.get("sessions", 0),
        "timer": {"mode": w.pomodoro_mode, "remaining": max(0, w.remaining), "total": w.mode_seconds(),
                  "running": w.pomo_timer.isActive()},
        "pet": {"state": p.state, "label": STATE_LABELS.get(p.state, ""), "message": p.speech.text(),
                "color": p.color_name, "colors": PET_COLORS, "thinking": p._thinking,
                "happiness": round(p.happiness, 3), "music": p._music, "late": p._late,
                # the pets: which one, the shared drawing constants, and what they react to
                "character": p.character, "characters": [list(c) for c in CHARACTERS], "specs": PET_SPECS,
                "context": _pet_context(p)},
        "hermes": {"busy": w.current_job is not None, "waiting": len(w.queue), "status": w.hermes_status.text()},
        "hermes_says": w.hermes_says.text(),
        "focus_label": w.focus_label.text(),
        "auto_split": w.auto_split.isChecked(),
        "watch": w.watch_box.isChecked(),
        "weather": {"city": w.weather.place.text(), "temp": w.weather.temp.text(), "icon": w.weather.icon.text(),
                    "desc": w.weather.desc.text(), "extra": w.weather.extra.text()},
        "chat_count": len(w.chat_history),
        "typing": w.chat_view._typing is not None,
        "toast": getattr(w, "toast_log", [(0, "")])[-1],
        "review_due": w.nav["review"][3].text() == "●",
        "session_question": getattr(w, "_answer_dialog", None) is not None,
        "theme": theme.web_vars(),
        "themes": [{"key": k, "label": v["label"], "accent": theme.palette(k, False)["accent"],
                    "accent_dark": theme.palette(k, True)["accent"]} for k, v in theme.THEMES.items()],
        "ramble_state": _ramble_data(w),
        "research": _research_data(w),
        **model_data(w),
    }


def _research_data(w):
    """Deadline countdowns per project, which papers have a summary on the way, and Hermes's
    research jobs; the projects themselves (with papers, runs and deadline) are in "projects"."""
    import research as rs
    if not hasattr(w, "research_busy"):
        return {"deadlines": {}, "summarising": [], "drafting": [], "weekly_busy": False}
    jobs = [(k, c) for k, _p, c in w.queue]
    if w.current_job is not None:
        jobs.append((w.current_job.kind, w.current_job.context))
    return {
        "deadlines": {p["id"]: rs.deadline_status(w.data, p) for p in w.data.get("projects", [])
                      if p.get("deadline")},
        "summarising": [(c or {}).get("paper_id") for k, c in jobs if k == "paper_summary"],
        "drafting": [(c or {}).get("project_id") for k, c in jobs if k == "run_draft"],
        "weekly_busy": any(k == "weekly_review" for k, _c in jobs),
    }


def weekly_data(w, start):
    import research as rs
    s = rs.week_stats(w.data, start)
    s["busy"] = w.research_busy("weekly_review")
    s["missing_steps"] = rs.missing_next_steps(w.data, s["review"])
    return s


def _pet_context(p):
    """The pets' numbers; one-off events go out as 'seconds ago' since the page has its own clock."""
    c = p.context
    return {"sessions": c["sessions"], "tasks_done": c["tasks_done"], "open_tasks": c["open_tasks"],
            "focus_minutes": round(c["focus_minutes"], 2), "overloaded": c["overloaded"],
            "running": p.progress is not None and p.state in ("focus", "break", "media"),
            "nudge_age": round(p._t - c["nudge_t"], 2), "group_done_age": round(p._t - c["group_done_t"], 2)}


def _ramble_data(w):
    st = w.ramble_state
    return {"status": st.get("status", "idle"), "transcript": st.get("transcript", ""), "plan": st.get("plan"),
            "error": st.get("error", ""), "note": st.get("note", ""), "project_id": st.get("project_id", ""),
            "rev": st.get("rev", 0),
            "answers": st.get("answers") if isinstance(st.get("answers"), dict) else {},
            "refine_note": st.get("refine_note", ""), "rows": st.get("rows") or [],
            "qa": st.get("qa", []), "update_error": st.get("update_error", ""),
            "versions": len(st.get("versions") or []), "change_summary": st.get("change_summary", ""),
            "voice": ramble.whisper_available(), "voice_hint": ramble.NO_WHISPER}


def model_data(w):
    """The Hermes chat model picker, as the desktop shows it."""
    from PyQt6.QtCore import Qt
    box = w.model_box
    items = []
    for i in range(box.count()):
        data = box.itemData(i)
        label = box.itemText(i)
        if data is None:  # section header such as "── Local (Ollama…) ──"
            items.append({"i": i, "kind": "header", "label": label.strip(" ─").strip()})
        else:
            enabled = bool(box.model().item(i).flags() & Qt.ItemFlag.ItemIsEnabled)
            items.append({"i": i, "kind": "custom" if data[0] == "?" else "model", "label": label,
                          "provider": data[1] if data[0] == "?" else data[0], "enabled": enabled})
    return {"models": items, "model_index": box.currentIndex()}


def review_data(w, day: date):
    import review_view as rv
    s = rv.day_stats(w.data, day)
    week = [day - timedelta(days=6 - i) for i in range(7)]
    stats = [rv.day_stats(w.data, d) for d in week]
    new, drop = rv.review_actions(w.data, s["review"])
    busy = any(k == "review" for k, *_ in w.queue) or (w.current_job is not None and w.current_job.kind == "review")
    return {
        "day": day.isoformat(), "label": day.strftime("%A, %B %d").replace(" 0", " "),
        "is_today": day == date.today(),
        **{k: s[k] for k in ("done", "left", "sessions", "focus", "usage", "mood", "note", "review")},
        "week": [{"day": d.isoformat(), "short": "Today" if d == date.today() else d.strftime("%a"),
                  "focus": x["focus"], "sessions": x["sessions"]} for d, x in zip(week, stats)],
        "streak": rv.streak(w.data, day), "moods": rv.MOODS,
        "suggest_new": new, "suggest_drop": drop, "busy": busy,
    }


def chat_data(w):
    return {"messages": [{"who": who, "text": text} for who, text in w.chat_history],
            "typing": w.chat_view._typing is not None}


def _task_order(w):
    """Task ids in the order Today shows them (a working group's tasks come first)."""
    from PyQt6.QtCore import Qt
    return [w.tasks_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(w.tasks_list.count())]


def _replan_data(w):
    plan = getattr(w, "_replan_plan", None)
    if not plan:
        return None
    title = lambda i: (w.find_task(i) or {}).get("title", "")
    return {"note": plan["note"], "defer": [{"id": i, "title": title(i)} for i in plan["defer"]],
            "keep": len(plan["keep"])}


def _project(w, a):
    project = fg.find_project(w.data, a.get("project_id") or w.data.get("selected_project_id"))
    if not project:
        raise KeyError("That project no longer exists")
    return project


def _item_for(w, tid):
    from PyQt6.QtCore import Qt
    for i in range(w.tasks_list.count()):
        it = w.tasks_list.item(i)
        if it.data(Qt.ItemDataRole.UserRole) == tid:
            return i, it
    raise KeyError("That task no longer exists")


def do_action(w, a: dict):
    from PyQt6.QtCore import Qt
    kind = a.get("type")
    if hasattr(w, "pet") and hasattr(w.pet, "wake"):
        # Using the web page means the user is back, even if the PC's mouse hasn't moved.
        w.pet.wake()
    if kind == "add_task":
        title = str(a.get("title", "")).strip()[:120]
        if title:
            w.task_input.setText(title)
            w.add_task()
    elif kind == "toggle_task":
        _i, it = _item_for(w, a.get("id"))
        done = it.checkState() == Qt.CheckState.Checked
        it.setCheckState(Qt.CheckState.Unchecked if done else Qt.CheckState.Checked)
    elif kind in ("delete_task", "breakdown", "rename_task"):
        i, _it = _item_for(w, a.get("id"))
        w.tasks_list.setCurrentRow(i)
        if kind == "delete_task":
            w.delete_task()
        elif kind == "breakdown":
            w.break_down_selected()
        else:
            t = w.find_task(a.get("id"))
            title = str(a.get("title", "")).strip()[:120]
            if t and title:
                t["title"] = title
                w.save_data()
                w.render_tasks()
    elif kind == "clear_done":
        w.clear_done()
    elif kind == "plan_day":
        w.plan_my_day()
    elif kind == "timer":
        op = a.get("op")
        running = w.pomo_timer.isActive()
        if op == "start" and not running or op == "pause" and running:
            w.toggle_timer()
        elif op == "reset":
            w.reset_timer()
        elif op in ("work", "break") and w.pomodoro_mode != op:
            w.toggle_pomodoro_mode()
    elif kind == "chat":
        text = str(a.get("text", "")).strip()[:4000]
        if text:
            w.chat_input.setText(text)
            w.send_chat()
    elif kind == "session_answer":
        w.answer_session(str(a.get("text", ""))[:2000])
    elif kind == "stop_hermes":
        w.stop_hermes()
    elif kind == "set_model":
        if "index" in a:
            i = int(a["index"])
            data = w.model_box.itemData(i)
            if data is None or data[0] == "?":
                raise ValueError("Pick a model, or type one in")
            w.set_model_choice(*data)
        else:
            model = str(a.get("model", "")).strip()[:120]
            if not model:
                raise ValueError("Type a model name")
            w.set_model_choice(str(a.get("provider", "")).strip()[:60], model)
    elif kind == "refresh_models":
        w.refresh_models()
    elif kind == "refresh_weather":
        w.weather.refresh_weather()
    elif kind == "auto_split":
        w.auto_split.setChecked(bool(a.get("on")))
    elif kind == "watch":
        w.watch_box.setChecked(bool(a.get("on")))
    elif kind == "pet_color":
        w.set_pet_color(str(a.get("color", "")))
    elif kind == "pet_character":
        w.set_pet_character(str(a.get("character", "")))  # unknown names are refused
    elif kind == "pet_poke":
        w.pet.say(str(a.get("text", "Boop!"))[:80], 3)
    elif kind == "review_write":
        w.review_page.day = date.fromisoformat(a["day"])
        w.review_page.request_review()
    elif kind == "review_mood":
        w.day_record(a["day"])["mood"] = int(a["mood"]) if a.get("mood") else None
        w.save_data()
    elif kind == "review_note":
        w.day_record(a["day"])["note"] = str(a.get("note", "")).strip()[:300]
        w.save_data()
    elif kind == "review_add":
        import review_view as rv
        new, _drop = rv.review_actions(w.data, w.day_record().get("review"))
        w.add_review_tasks(new)
    elif kind == "review_drop":
        import review_view as rv
        _new, drop = rv.review_actions(w.data, w.day_record().get("review"))
        w.drop_tasks(drop)
    # ---- projects and groups
    elif kind == "create_project":
        title = str(a.get("title", "")).strip()[:100]
        if not title:
            raise ValueError("Give the project a name")
        project = w.create_project(title, str(a.get("description", ""))[:4000])
        w.select_project(project["id"])
    elif kind == "edit_project":
        project = _project(w, a)
        title = str(a.get("title", "")).strip()[:100]
        if title:
            project["title"] = title
        if "description" in a:
            project["description"] = str(a["description"]).strip()[:4000]
        w.save_data()
        w.projects_page.refresh()
    elif kind == "delete_project":
        if "keep_tasks" in a:
            keep = bool(a.get("keep_tasks"))
        else:  # older page versions sent delete_tasks
            keep = not bool(a.get("delete_tasks", False))
        w.delete_project(_project(w, a)["id"], keep_tasks=keep)
    elif kind in ("undo_delete_project", "undo_delete"):
        w.undo_delete_project()
    elif kind == "select_project":
        w.select_project(_project(w, a)["id"])
    elif kind in ("create_group", "rename_group", "move_group", "delete_group"):
        w.select_project(_project(w, a)["id"])  # the page's group operations act on the selected project
        page = w.projects_page
        if kind == "create_group":
            if not page.create_group(str(a.get("title", ""))):
                raise ValueError("Give the group a name")
        elif kind == "rename_group":
            if not page.rename_group(a.get("group_id"), str(a.get("title", ""))):
                raise ValueError("Couldn't rename that group")
        elif kind == "move_group":
            page.move_group(a.get("group_id"), int(a.get("direction", 1)))
        else:
            page.delete_group(a.get("group_id"))
        w.render_tasks()
    elif kind == "add_project_task":
        project = _project(w, a)
        title = str(a.get("title", "")).strip()[:120]
        if not title:
            raise ValueError("Type a task")
        meta = parse_quick_add(title)
        from main_window import new_task
        t = new_task(meta["title"], meta.get("minutes") or 25)
        group_id = a.get("group_id") or ""
        if group_id and not fg.find_group(project, group_id):
            raise ValueError("That group no longer exists")
        t.update(project_id=project["id"], group_id=group_id, priority=meta["priority"], repeat=meta["repeat"])
        if meta.get("due"):
            t["due"] = meta["due"]
        w.data["tasks"].append(t)
        w.save_data()
        w.render_tasks()
        w.projects_page.refresh()
    elif kind == "edit_task":
        t = w.find_task(a.get("id"))
        if not t:
            raise KeyError("That task no longer exists")
        if "title" in a and str(a["title"]).strip():
            t["title"] = str(a["title"]).strip()[:120]
        if "project_id" in a:
            pid = a["project_id"] or ""
            if pid and not fg.find_project(w.data, pid):
                raise ValueError("That project no longer exists")
            if pid != t.get("project_id"):
                t["group_id"] = ""
            t["project_id"] = pid
        if "group_id" in a:
            gid = a["group_id"] or ""
            if gid and not fg.find_group(fg.find_project(w.data, t.get("project_id")), gid):
                raise ValueError("That group isn't in this task's project")
            t["group_id"] = gid
        if "minutes" in a:
            t["minutes"] = max(5, min(480, int(a["minutes"])))
        if "priority" in a and a["priority"] in ("low", "normal", "high"):
            t["priority"] = a["priority"]
        if "on_today" in a:
            if a["on_today"]:
                t.pop("off_today", None)
            else:
                t["off_today"] = True
        if "due" in a:
            due = str(a["due"] or "")
            if due:
                datetime.fromisoformat(due)  # raises ValueError if it isn't a date and time
            t["due"] = due[:16]
            t.pop("reminded_at", None)
        w.save_data()
        w.render_tasks()
        w.projects_page.refresh()
    elif kind == "ai_suggest":
        w.generate_project_tasks(_project(w, a)["id"])
    elif kind == "schedule_project":
        w.schedule_project_tasks(_project(w, a)["id"])
    elif kind == "start_group":
        w.start_group(a.get("project_id"), a.get("group_id"))
    elif kind == "exit_group":
        w.exit_group()
    elif kind == "clear_today":
        w.clear_today()
    elif kind == "bring_back_today":
        w.bring_back_today()
    elif kind == "move_off_today":           # Clear Today for good (until put back)
        if not w.move_off_today():
            raise ValueError("Today is already empty")
    elif kind == "undo_move_off_today":
        w.undo_move_off_today()
    elif kind == "put_back_today":
        ids = a.get("ids")
        if not isinstance(ids, list):
            raise ValueError("Pick tasks to put back")
        w.put_back_on_today([str(i) for i in ids])
    elif kind == "replan":
        w.replan_rest_of_day()
    elif kind == "offer":
        w.press_offer(int(a.get("index", -1)))
    elif kind == "replan_confirm":
        box = getattr(w, "_replan_box", None)
        plan = getattr(w, "_replan_plan", None)
        if not plan:
            raise ValueError("There's no plan waiting")
        if a.get("accept"):
            w.apply_replan(plan)
        w._replan_plan = None
        if box is not None:
            try:
                box.done(0)
            except RuntimeError:
                pass
    # ---- appearance
    elif kind == "set_theme":
        # check everything first, then restyle the app once (restyling is the slow part)
        if "theme" in a and a["theme"] not in theme.THEMES:
            raise ValueError("Unknown theme")
        if "mode" in a and a["mode"] not in theme.APPEARANCES:
            raise ValueError("Unknown mode")
        acc = str(a.get("accent") or "")
        if acc and not theme.valid_hex(acc):
            raise ValueError("Pick a colour like #3366FF")
        if "theme" in a:
            w.set_theme(a["theme"], apply=False)
        if "mode" in a:
            w.appearance()["mode"] = a["mode"]
        if "accent" in a:
            w.appearance()["accent"] = acc.upper()
        w.apply_appearance()
    # ---- ramble -> project
    elif kind == "ramble_text":
        w.ramble_text_changed(str(a.get("text", ""))[:ramble.MAX_TRANSCRIPT], str(a.get("project_id", "") or ""),
                              from_web=True)
    elif kind == "ramble_plan":
        w.ramble_plan(str(a.get("text", ""))[:ramble.MAX_TRANSCRIPT], str(a.get("project_id", "") or ""))
    elif kind == "ramble_back":
        w.ramble_back()
    elif kind == "ramble_update":
        # {answers: {question: answer}, note, edits: [preview rows]} -- the same path as the dialog
        answers = a.get("answers", {})
        edits = a.get("edits", a.get("plan"))
        if not isinstance(answers, (dict, list)):
            raise ValueError("Answers must be question -> answer")
        if not isinstance(edits, (list, dict)):
            raise ValueError("There's no plan to update")
        w.ramble_update(answers, str(a.get("note", a.get("edits_note", "")))[:2000], edits,
                        title=a.get("title"))
    elif kind == "ramble_answers":
        answers = a.get("answers", {})
        w.ramble_save_answers(answers if isinstance(answers, dict) else {}, str(a.get("note", ""))[:2000])
    elif kind == "ramble_undo_update":
        if not w.ramble_undo_update():
            raise ValueError("There's no earlier version")
    elif kind == "ramble_create":
        plan = a.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("There's no plan to create")
        answers = a.get("answers")
        w.ramble_create(plan, str(a.get("project_id", "") or ""),
                        answers=answers if isinstance(answers, dict) else None)
    # ---- research: deadlines, reading list, run log, weekly review (research_host.py)
    elif kind == "set_deadline":
        w.set_project_deadline(_project(w, a)["id"], str(a.get("date", "") or ""), str(a.get("label", ""))[:80])
    elif kind == "plan_backward":
        pid = _project(w, a)["id"]
        if a.get("apply"):
            w.apply_deadline_plan(pid)
        else:  # a preview for the page to confirm; nothing changes
            return {**snapshot(w), "plan": w.deadline_plan(pid)}
    elif kind == "add_paper":
        paper = w.add_paper(_project(w, a)["id"], str(a.get("text", ""))[:500])
        return {**snapshot(w), "paper_id": paper["id"]}
    elif kind == "update_paper":
        fields = {k: a[k] for k in ("status", "notes", "title") if k in a}
        w.update_paper(_project(w, a)["id"], str(a.get("paper_id", "")), fields)
    elif kind == "delete_paper":
        w.delete_paper(_project(w, a)["id"], str(a.get("paper_id", "")))
    elif kind == "summarise_paper":
        w.summarise_paper(_project(w, a)["id"], str(a.get("paper_id", "")))
    elif kind == "start_reading":
        w.start_reading(_project(w, a)["id"], str(a.get("paper_id", "")))
    elif kind in ("add_run", "update_run"):
        fields = {k: str(a.get(k, "") or "") for k in ("date", "what", "params", "result", "output") if k in a}
        if kind == "add_run":
            run = w.add_run(_project(w, a)["id"], fields)
            return {**snapshot(w), "run_id": run["id"]}
        if "draft" in a:
            fields["draft"] = bool(a["draft"])
        w.update_run(_project(w, a)["id"], str(a.get("run_id", "")), fields)
    elif kind == "delete_run":
        w.delete_run(_project(w, a)["id"], str(a.get("run_id", "")))
    elif kind == "draft_runs":
        w.draft_runs(_project(w, a)["id"], str(a.get("notes", ""))[:20000], a.get("day") or None)
    elif kind == "weekly_write":
        w.request_weekly_review(a.get("start") or None)
    elif kind == "weekly_add":
        w.add_weekly_steps(a.get("start") or None)
    else:
        raise ValueError(f"Unknown action: {kind}")
    if w.pages.currentWidget() is w.review_page:
        w.review_page.refresh()
    return snapshot(w)


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------
STATIC = {
    "/": ("app.html", "text/html; charset=utf-8"),
}
# Browsers fetch these without cookies (manifest, service worker), and they hold no data.
PUBLIC = {
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
}


def _make_handler(server: WebServer):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Hermes"
        sys_version = ""

        def log_message(self, fmt, *args):  # quiet; errors only
            pass

        # ---- low level
        def _send(self, status, body: bytes, ctype, headers=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, status=200):
            self._send(status, json.dumps(data).encode(), "application/json; charset=utf-8")

        def _redirect(self, to, headers=None):
            self.send_response(303)
            self.send_header("Location", to)
            self.send_header("Content-Length", "0")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _cookie(self):
            raw = self.headers.get("Cookie", "")
            for part in raw.split(";"):
                k, _, v = part.strip().partition("=")
                if k == COOKIE:
                    return v
            return ""

        def _authed(self):
            return server.check_token(self._cookie())

        def _session_cookie(self):
            return {"Set-Cookie": f"{COOKIE}={server.token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=2592000"}

        def _body(self):
            n = min(int(self.headers.get("Content-Length", "0") or 0), 64_000)
            return self.rfile.read(n) if n else b""

        # ---- routes
        def do_GET(self):
            url = urlparse(self.path)
            qs = parse_qs(url.query)
            path = url.path
            if path == "/icon.png":
                return self._send(200, server.icon_png, "image/png")
            if path == "/login":
                return self._login_page()
            if path in PUBLIC:
                name, ctype = PUBLIC[path]
                return self._send(200, (WEB_DIR / name).read_bytes(), ctype)
            key = qs.get("key", [""])[0]
            if key:  # one-time link: sign in and drop the key from the address bar
                if server.login_allowed(self.client_address[0]) and hmac.compare_digest(key, server.key):
                    return self._redirect("/", self._session_cookie())
                server.fails.setdefault(self.client_address[0], []).append(time.time())
                return self._redirect("/login?bad=1")
            if not self._authed():
                if path.startswith("/api/"):
                    return self._json({"error": "signin"}, 401)
                return self._redirect("/login")
            if path in STATIC:
                name, ctype = STATIC[path]
                try:
                    return self._send(200, (WEB_DIR / name).read_bytes(), ctype)
                except OSError:
                    return self._send(404, b"missing", "text/plain")
            try:
                if path == "/api/state":
                    return self._json(server.gui(lambda: snapshot(server.w)))
                if path == "/api/chat":
                    return self._json(server.gui(lambda: chat_data(server.w)))
                if path == "/api/push":
                    ep = qs.get("endpoint", [""])[0]
                    return self._json({"available": server.push.ok, "key": server.push.public_key,
                                       "count": len(server.push.subscriptions()),
                                       "subscribed": bool(ep) and server.push.has(ep),
                                       "https_url": next((u for u in server.urls() if u.startswith("https://")), "")})
                if path == "/api/review":
                    d = date.fromisoformat(qs.get("day", [date.today().isoformat()])[0])
                    d = min(d, date.today())
                    return self._json(server.gui(lambda: review_data(server.w, d)))
                if path == "/api/weekly":
                    import research as rs
                    start = rs.week_start(qs.get("start", [date.today().isoformat()])[0])
                    start = min(start, rs.week_start())
                    return self._json(server.gui(lambda: weekly_data(server.w, start)))
                if path == "/api/calendar":
                    start = date.fromisoformat(qs.get("start", [date.today().isoformat()])[0])
                    days = max(1, min(31, int(qs.get("days", ["7"])[0])))
                    return self._json({"events": server.calendar(start, days)})
            except Exception as e:  # noqa
                return self._json({"error": str(e)[:200]}, 500)
            return self._send(404, b"Not found", "text/plain")

        def do_POST(self):
            path = urlparse(self.path).path
            if path == "/login":
                ip = self.client_address[0]
                if not server.login_allowed(ip):
                    return self._redirect("/login?locked=1")
                key = parse_qs(self._body().decode("utf-8", "replace")).get("key", [""])[0].strip()
                if key and hmac.compare_digest(key, server.key):
                    return self._redirect("/", self._session_cookie())
                server.fails.setdefault(ip, []).append(time.time())
                time.sleep(1)
                return self._redirect("/login?bad=1")
            if path == "/logout":
                return self._redirect("/login", {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0"})
            if not self._authed():
                return self._json({"error": "signin"}, 401)
            if self.headers.get("X-Hermes") != "1":
                return self._json({"error": "missing header"}, 400)
            if path == "/api/ramble/audio":
                return self._ramble_audio()
            try:
                payload = json.loads(self._body() or b"{}")
                if path == "/api/action":
                    return self._json(server.gui(lambda: do_action(server.w, payload)))
                if path == "/api/push/subscribe":
                    n = server.push.subscribe(payload.get("subscription"), payload.get("device", ""))
                    server.push.send("Notifications are on",
                                     "Hermes will tell you when a session or break ends, and more.",
                                     tag="hermes-welcome", only=payload["subscription"]["endpoint"])
                    return self._json({"ok": True, "count": n})
                if path == "/api/push/unsubscribe":
                    return self._json({"ok": True, "count": server.push.unsubscribe(str(payload.get("endpoint", "")))})
                if path == "/api/push/test":
                    server.push.send("Hermes", "Test notification: it works!", tag="hermes-test",
                                     only=str(payload.get("endpoint", "")) or None)
                    return self._json({"ok": True})
            except Exception as e:  # noqa
                return self._json({"error": str(e)[:200]}, 400)
            return self._send(404, b"Not found", "text/plain")

        def _ramble_audio(self):
            """A recording from the browser (webm/ogg/mp4/wav). Transcribed on this server thread, never the GUI's."""
            import io
            w = server.w
            if not ramble.whisper_available():
                return self._json({"error": ramble.NO_WHISPER}, 400)
            n = int(self.headers.get("Content-Length", "0") or 0)
            if n <= 0:
                return self._json({"error": "No audio received"}, 400)
            if n > ramble.MAX_UPLOAD_BYTES:
                return self._json({"error": "That recording is too long (the limit is about 10 minutes)"}, 413)
            body = self.rfile.read(n)
            model = server.gui(w.ramble_model)
            note = ("Downloading the speech model (~500 MB, one time)…" if not ramble.model_downloaded(model)
                    else "Transcribing…")
            server.gui(lambda: w.ramble_set("transcribing", note=note))
            try:
                text = ramble.transcribe(io.BytesIO(body), model)
            except Exception as e:  # noqa
                msg = str(e)[:200] or "Couldn't transcribe that"
                server.gui(lambda: w.ramble_set("failed", error=msg))
                return self._json({"error": msg}, 400)
            server.gui(lambda: w.ramble_append(text))
            return self._json(dict(server.gui(lambda: snapshot(w)), heard=text))

        def _login_page(self):
            qs = parse_qs(urlparse(self.path).query)
            msg = ("Too many tries. Wait a few minutes." if "locked" in qs else
                   "That key didn't work. Try again." if "bad" in qs else "")
            html = (WEB_DIR / "login.html").read_text(encoding="utf-8").replace("{{MESSAGE}}", msg)
            self._send(200, html.encode(), "text/html; charset=utf-8")

    return Handler
