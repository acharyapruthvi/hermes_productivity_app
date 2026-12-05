"""The window's side of the research features: deadlines, the reading list, the run log and the
weekly review. ProductivityMainWindow mixes this in; the desktop panels (research_view.py) and the
web API (web_server.py) both call these methods, so the two front ends behave the same.

Hermes jobs go through the window's queue (enqueue -> on_job_done / on_job_failed) with these kinds:
  paper_summary  ctx {"project_id", "paper_id"}
  run_draft      ctx {"project_id", "day"}
  weekly_review  ctx "YYYY-MM-DD" (the Monday)
"""
from __future__ import annotations

from datetime import date, datetime

from PyQt6.QtCore import QThread, Qt, pyqtSignal

import focus_groups as fg
import research as rs

RESEARCH_KINDS = ("paper_summary", "run_draft", "weekly_review")


class PaperLookupJob(QThread):
    """Fetches a paper's title, authors and abstract (arXiv, Crossref or the page itself)."""
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, paper, parent=None):
        super().__init__(parent)
        self.paper = dict(paper)

    def run(self):
        try:
            self.done.emit(rs.fetch_metadata(self.paper))
        except Exception as e:  # noqa: network, parsing: Hermes gets a go at it instead
            self.failed.emit(str(e)[:160] or "lookup failed")


def _new_task(title, minutes, project_id, group_id=""):
    import uuid
    return {"id": uuid.uuid4().hex[:8], "title": title.strip()[:120], "done": False, "minutes": minutes,
            "actual_minutes": 0, "actual_seconds": 0, "project_id": project_id, "group_id": group_id,
            "pending": False, "reminder_minutes": 0}


class ResearchMixin:
    # ------------------------------------------------------------ helpers
    def _research_project(self, project_id):
        project = fg.find_project(self.data, project_id or self.data.get("selected_project_id"))
        if not project:
            raise KeyError("That project no longer exists")
        project.setdefault("papers", [])
        project.setdefault("runs", [])
        return project

    def _paper(self, project_id, paper_id):
        project = self._research_project(project_id)
        paper = rs.find_paper(project, paper_id)
        if not paper:
            raise KeyError("That paper is no longer on the list")
        return project, paper

    def _run(self, project_id, run_id):
        project = self._research_project(project_id)
        run = rs.find_run(project, run_id)
        if not run:
            raise KeyError("That log entry no longer exists")
        return project, run

    def research_changed(self, tasks=False):
        self.save_data()
        if tasks:
            self.render_tasks()
        if hasattr(self, "projects_page"):
            self.projects_page.refresh()
        page = getattr(self, "weekly_page", None)
        if page is not None and self.pages.currentWidget() is page:
            page.refresh()

    def research_busy(self, kind, match=None):
        """Is a Hermes job of this kind waiting or running (optionally for this context)?"""
        jobs = [(k, c) for k, _p, c in self.queue]
        if self.current_job is not None:
            jobs.append((self.current_job.kind, self.current_job.context))
        return any(k == kind and (match is None or match(c)) for k, c in jobs)

    # ------------------------------------------------------------ 1. deadlines
    def set_project_deadline(self, project_id, when, label=""):
        project = self._research_project(project_id)
        dl = rs.set_deadline(project, when, label)
        self.research_changed()
        return dl

    def deadline_plan(self, project_id):
        return rs.backward_plan(self.data, self._research_project(project_id))

    def apply_deadline_plan(self, project_id, replace=False):
        project = self._research_project(project_id)
        plan = rs.backward_plan(self.data, project, replace=replace)
        n = rs.apply_backward_plan(self.data, plan)
        self.research_changed(tasks=True)
        self.statusBar().showMessage(f"Planned backward: {n} task{'s' if n != 1 else ''} now have target dates", 6000)
        return n

    def check_deadlines(self, now=None):
        """Once a day from 9:00: say so if a project with a deadline is behind."""
        now = now or datetime.now()
        today = now.date().isoformat()
        if now.hour < 9 or self.data.get("deadline_warned") == today:
            return None
        found = rs.behind_projects(self.data, now.date())
        self.data["deadline_warned"] = today
        self.write_local()
        if not found:
            return None
        msg = rs.behind_message(*found[0])
        if len(found) > 1:
            msg += f" ({len(found) - 1} more project{'s' if len(found) > 2 else ''} behind.)"
        self.pet.say(msg, 12)
        self.notify("Deadline check", msg, "hermes-deadline", "/#projects")
        self.statusBar().showMessage(msg, 10000)
        return msg

    # ------------------------------------------------------------ 2. reading list
    def add_paper(self, project_id, text):
        project = self._research_project(project_id)
        paper = rs.new_paper(text)
        dup = next((p for p in project["papers"] if paper["ref_id"] and p.get("ref_id") == paper["ref_id"]), None)
        if dup:
            raise ValueError(f"Already on the list: {rs.paper_label(dup)}")
        project["papers"].insert(0, paper)
        self.research_changed()
        if paper["kind"] == "title":
            self.summarise_paper(project["id"], paper["id"])
        else:
            self._lookup_paper(project["id"], paper)
        return paper

    def _lookup_paper(self, project_id, paper):
        job = self._keep(PaperLookupJob(paper))
        pid, paper_id = project_id, paper["id"]

        def found(meta):
            try:
                _project, p = self._paper(pid, paper_id)
            except KeyError:
                return  # removed while it was being looked up
            rs.apply_metadata(p, meta)
            p.pop("lookup_error", None)
            self.research_changed()
            self.summarise_paper(pid, paper_id)

        def missed(msg):
            try:
                _project, p = self._paper(pid, paper_id)
            except KeyError:
                return
            p["lookup_error"] = msg
            self.research_changed()
            self.summarise_paper(pid, paper_id)  # Hermes can search for it itself

        job.done.connect(found)
        job.failed.connect(missed)
        job.start()

    def summarise_paper(self, project_id, paper_id):
        project, paper = self._paper(project_id, paper_id)
        if self.research_busy("paper_summary", lambda c: (c or {}).get("paper_id") == paper_id):
            return False
        paper["lookup"] = "summarising"
        self.save_data()
        self.enqueue("paper_summary", rs.paper_summary_prompt(paper, project),
                     {"project_id": project["id"], "paper_id": paper_id})
        if hasattr(self, "projects_page"):
            self.projects_page.refresh()
        return True

    def update_paper(self, project_id, paper_id, fields):
        _project, paper = self._paper(project_id, paper_id)
        if "status" in fields:
            rs.set_paper_status(self.data, paper, fields["status"])
            t = self.find_task(paper.get("task_id"))
            if fields["status"] == "read" and t and not t.get("done"):
                t["done"] = True  # finishing the paper finishes its reading task
                rs.record_completion(self.data, t)
                self.note_task_done(t["title"], True)
        if "notes" in fields:
            paper["notes"] = str(fields["notes"] or "").strip()[:8000]
        if "title" in fields and str(fields["title"]).strip():
            paper["title"] = str(fields["title"]).strip()[:400]
        self.research_changed(tasks=True)
        return paper

    def delete_paper(self, project_id, paper_id):
        project, paper = self._paper(project_id, paper_id)
        project["papers"].remove(paper)
        self.research_changed()
        return paper

    def start_reading(self, project_id, paper_id):
        """Reading counts as a timed task: a "Read: ..." task in the project's Reading group, on Today."""
        project, paper = self._paper(project_id, paper_id)
        t = self.find_task(paper.get("task_id"))
        if not t or t.get("done"):
            group = fg.find_group_by_title(project, rs.READING_GROUP) or fg.add_group(project, rs.READING_GROUP)
            t = _new_task(rs.read_task_title(paper), rs.READ_MINUTES, project["id"], group["id"])
            self.data["tasks"].append(t)
            paper["task_id"] = t["id"]
        t.pop("off_today", None)
        aside = self.data.get("today_aside")
        if isinstance(aside, dict) and t["id"] in aside.get("ids", []):
            aside["ids"] = [i for i in aside["ids"] if i != t["id"]]
        if paper.get("status") != "reading":
            rs.set_paper_status(self.data, paper, "reading")
        self.research_changed(tasks=True)
        for i in range(self.tasks_list.count()):
            if self.tasks_list.item(i).data(Qt.ItemDataRole.UserRole) == t["id"]:
                self.tasks_list.setCurrentRow(i)
                break
        return t

    # ------------------------------------------------------------ 3. run log
    def add_run(self, project_id, fields):
        project = self._research_project(project_id)
        run = rs.new_run(fields.get("what", ""), fields.get("params", ""), fields.get("result", ""),
                         fields.get("output", ""), fields.get("date") or date.today())
        if not run["what"]:
            raise ValueError("Say what you ran")
        project["runs"].append(run)
        self.research_changed()
        return run

    def update_run(self, project_id, run_id, fields):
        _project, run = self._run(project_id, run_id)
        rs.update_run(run, fields)
        if not run["what"]:
            raise ValueError("Say what you ran")
        self.research_changed()
        return run

    def delete_run(self, project_id, run_id):
        project, run = self._run(project_id, run_id)
        project["runs"].remove(run)
        self.research_changed()
        return run

    def draft_runs(self, project_id, notes="", day=None):
        project = self._research_project(project_id)
        day = rs._date(day) or date.today()
        known = rs.day_notes(self.data, project, day)
        if not notes.strip() and not known["focus"] and not known["done"] and not known["note"]:
            raise ValueError("Type a few notes about what you ran; there is nothing logged for that day yet")
        recent = rs.filter_runs([r for r in project["runs"] if not r.get("draft")])
        self.enqueue("run_draft", rs.run_draft_prompt(project, day, notes, known, recent),
                     {"project_id": project["id"], "day": day.isoformat()})
        self.statusBar().showMessage("Hermes is drafting log entries…", 4000)
        if hasattr(self, "projects_page"):
            self.projects_page.refresh()

    # ------------------------------------------------------------ 4. weekly review
    def request_weekly_review(self, start=None):
        stats = rs.week_stats(self.data, start)
        open_by = {p["id"]: [t["title"] for t in rs._ordered_open(self.data, p)]
                   for p in self.data.get("projects", [])}
        self.enqueue("weekly_review", rs.weekly_review_prompt(stats, open_by), stats["start"])
        page = getattr(self, "weekly_page", None)
        if page is not None:
            page.error = ""
            page.refresh()

    def add_weekly_steps(self, start=None):
        start = rs.week_start(start).isoformat()
        review = self.data.get("weekly_reviews", {}).get(start)
        steps = rs.missing_next_steps(self.data, review)
        for s in steps:
            self.data["tasks"].append(_new_task(s["title"], s["minutes"], s["project_id"]))
        self.research_changed(tasks=True)
        self.statusBar().showMessage(f"Added {len(steps)} next step{'s' if len(steps) != 1 else ''} to your projects", 5000)
        return len(steps)

    # ------------------------------------------------------------ Hermes answers
    def research_job_done(self, kind, data, ctx):
        if kind == "paper_summary":
            try:
                _project, paper = self._paper(ctx["project_id"], ctx["paper_id"])
            except KeyError:
                return
            rs.apply_summary(paper, data)
            paper["lookup"] = "done"
            paper.pop("lookup_error", None)
            self.research_changed()
        elif kind == "run_draft":
            try:
                project = self._research_project(ctx["project_id"])
            except KeyError:
                return
            runs = rs.runs_from_draft(data, ctx["day"])
            project["runs"].extend(runs)
            self.research_changed()
            self.statusBar().showMessage(
                f"Hermes drafted {len(runs)} log entr{'ies' if len(runs) != 1 else 'y'} for {project['title']}: "
                "check and confirm them in Run log" if runs else "Hermes found no runs in those notes", 8000)
        elif kind == "weekly_review":
            self.data.setdefault("weekly_reviews", {})[ctx] = rs.clean_weekly_review(data, self.data)
            # keep about half a year of weekly reviews
            for old in sorted(self.data["weekly_reviews"])[:-26]:
                del self.data["weekly_reviews"][old]
            page = getattr(self, "weekly_page", None)
            if page is not None:
                page.error = ""
            self.research_changed()
            self.pet.set_state("celebrate", "Weekly review ready.")

    def research_job_failed(self, kind, msg, ctx):
        if kind == "paper_summary":
            try:
                _project, paper = self._paper(ctx["project_id"], ctx["paper_id"])
            except (KeyError, TypeError):
                return
            paper["lookup"] = "failed"
            paper["lookup_error"] = ("Stopped" if msg == "Stopped" else "Hermes couldn't summarise it: " + msg)[:200]
            self.research_changed()
        elif kind == "weekly_review":
            page = getattr(self, "weekly_page", None)
            if page is not None:
                page.error = "Hermes couldn't write the weekly review: " + msg[:100]
                page.refresh()
