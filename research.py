"""Research features: project deadlines and backward planning, the reading list, the run log and
the weekly review. No Qt here, so all of it can be tested on its own; main_window.py, research_view.py
and web_server.py wire it into the two front ends.

Data (all optional, so older app_data.json files still load):
  project["deadline"] = {"date": "YYYY-MM-DD", "label": "LPSC abstract", "set_on": "YYYY-MM-DD"}
  project["papers"]   = [paper]   see new_paper()
  project["runs"]     = [run]     see new_run()
  data["completions"] = [{"task_id", "project_id", "title", "at"}]   finished tasks survive the
                        nightly clean-up here, so the weekly review can count them per project
  data["weekly_reviews"][monday_iso] = {"summary", "push": [...], "note", "written"}
  data["deadline_warned"] = "YYYY-MM-DD"   the last day the "you're behind" warning was shown
"""
from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timedelta

PAPER_STATUSES = ("to_read", "reading", "read")
STATUS_LABELS = {"to_read": "To read", "reading": "Reading", "read": "Read"}
READING_GROUP = "Reading"
READ_MINUTES = 45            # a "Read: ..." task's default estimate
BEHIND_RATIO = 0.75          # behind if the last two weeks' pace is under 75% of the pace needed
IDLE_DAYS = 14               # the weekly review lists projects with no activity for this long
USER_AGENT = "HermesProductivityHub/1.0 (paper lookup)"
JSON_RULE = ("Answer with ONLY one JSON object, no explanation, no markdown. "
             "Keep every task title short (under 70 characters) and concrete.")


def _uid():
    return uuid.uuid4().hex[:8]


def _today(today=None) -> date:
    return today or date.today()


def _date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)[:19]).date()
    except ValueError:
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return None


def migrate(data: dict) -> dict:
    """Fill in defaults for the research fields. Safe to run on every load."""
    for project in data.get("projects", []):
        if not isinstance(project.get("papers"), list):
            project["papers"] = []
        if not isinstance(project.get("runs"), list):
            project["runs"] = []
        dl = project.get("deadline")
        if dl and not (isinstance(dl, dict) and _date(dl.get("date"))):
            project["deadline"] = None
        for paper in project["papers"]:
            paper.setdefault("id", _uid())
            paper.setdefault("status", "to_read")
            if paper["status"] not in PAPER_STATUSES:
                paper["status"] = "to_read"
            for key in ("ref", "title", "abstract", "url", "notes", "year", "task_id", "added", "read_on"):
                paper.setdefault(key, "")
            paper.setdefault("authors", [])
            paper.setdefault("summary", [])
            if paper.get("lookup") in ("pending", "summarising"):
                paper["lookup"] = ""  # the app closed mid-lookup; "Summarise" starts it again
        for run in project["runs"]:
            run.setdefault("id", _uid())
            for key in ("date", "what", "params", "result", "output"):
                run.setdefault(key, "")
            run.setdefault("draft", False)
    if not isinstance(data.get("completions"), list):
        data["completions"] = []
    if not isinstance(data.get("weekly_reviews"), dict):
        data["weekly_reviews"] = {}
    return data


# ================================================================ 1. deadlines and backward planning
def set_deadline(project: dict, when, label: str = "", today=None) -> dict | None:
    """Give a project a hard deadline (a date, or "" / None to remove it)."""
    day = _date(when)
    if not day:
        project["deadline"] = None
        return None
    old = project.get("deadline") or {}
    project["deadline"] = {
        "date": day.isoformat(),
        "label": str(label or "").strip()[:80],
        # when the plan started; the pace check needs a week of history before it judges
        "set_on": old.get("set_on") or _today(today).isoformat(),
    }
    return project["deadline"]


def project_tasks(data, project_id, done=None):
    return [t for t in data.get("tasks", []) if t.get("project_id") == project_id
            and (done is None or bool(t.get("done")) == done)]


def remaining_minutes(task) -> int:
    """What is still left of a task: its estimate minus time already put in, at least 5 minutes."""
    est = int(task.get("minutes") or 25)
    spent = int(task.get("actual_minutes") or 0)
    return max(5, est - spent)


def focus_minutes(data, project_id, start: date, end: date) -> float:
    """Focus minutes logged for a project from start to end (inclusive)."""
    total = 0.0
    for e in data.get("focus_log", []):
        if e.get("project_id") != project_id:
            continue
        d = _date(e.get("start") or e.get("end"))
        if d and start <= d <= end:
            total += float(e.get("actual_minutes") or 0)
    return total


def _span_text(days: int) -> str:
    if days < 14:
        return f"{days} day{'s' if days != 1 else ''}"
    weeks = round(days / 7)
    return f"{weeks} weeks"


def _hours_text(minutes_per_week: float) -> str:
    h = minutes_per_week / 60
    if h < 1:
        return f"about {max(5, round(minutes_per_week / 5) * 5)} min/week"
    return f"about {round(h)} h/week" if h >= 2 else f"about {h:.1f} h/week"


def deadline_status(data: dict, project: dict, today=None) -> dict | None:
    """Everything the countdown shows. None when the project has no deadline.

    status: "on_track" | "behind" | "no_tasks" | "past" | "done"
    """
    dl = project.get("deadline") or {}
    due = _date(dl.get("date"))
    if not due:
        return None
    today = _today(today)
    days_left = (due - today).days
    open_tasks = project_tasks(data, project["id"], done=False)
    left = sum(remaining_minutes(t) for t in open_tasks)
    weeks = max(days_left, 1) / 7
    need_per_week = left / weeks if open_tasks else 0.0
    # pace: the last 14 days of focus time on this project, as minutes per week
    pace = focus_minutes(data, project["id"], today - timedelta(days=13), today) / 2
    set_on = _date(dl.get("set_on")) or today
    overdue = [t for t in open_tasks if _date(t.get("due")) and _date(t.get("due")) < today]
    label = dl.get("label") or "Deadline"
    when = due.strftime("%b %d").replace(" 0", " ")
    reasons = []
    if days_left < 0:
        status = "done" if not open_tasks else "past"
        headline = f"{label} was due {when}" + (f" · {len(open_tasks)} task(s) still open" if open_tasks else "")
    elif not open_tasks:
        status = "done" if project_tasks(data, project["id"], done=True) else "no_tasks"
        headline = (f"{label} due {when} · all tasks done" if status == "done"
                    else f"{label} due {when} · add tasks so Hermes can plan backward")
    else:
        n = len(open_tasks)
        headline = (f"{label} due {when}, so {n} task{'s' if n != 1 else ''} over "
                    f"{_span_text(max(days_left, 1))}, {_hours_text(need_per_week)}")
        judged = (today - set_on).days >= 7  # a week of history before calling it behind
        if overdue:
            reasons.append(f"{len(overdue)} task{'s are' if len(overdue) != 1 else ' is'} past its planned date")
        if judged and pace < need_per_week * BEHIND_RATIO:
            reasons.append(f"you've averaged {round(pace / 60, 1)} h/week on it over the last two weeks")
        if days_left == 0 or (days_left <= 2 and left > 4 * 60):
            reasons.append(f"{round(left / 60, 1)} h of work left with {days_left} day(s) to go")
        status = "behind" if reasons else "on_track"
    return {
        "date": due.isoformat(), "label": label, "when": when, "days_left": days_left,
        "open": len(open_tasks), "left_minutes": left,
        "need_minutes_per_week": round(need_per_week), "pace_minutes_per_week": round(pace),
        "status": status, "headline": headline, "reasons": reasons,
        "overdue": [t["id"] for t in overdue],
    }


def _ordered_open(data, project):
    """A project's open tasks in working order: group order, then list order."""
    order = {g["id"]: g.get("order", 0) for g in project.get("groups", [])}
    tasks = [(i, t) for i, t in enumerate(data.get("tasks", []))
             if t.get("project_id") == project["id"] and not t.get("done")]
    tasks.sort(key=lambda it: (order.get(it[1].get("group_id", ""), 1e9), it[0]))
    return [t for _i, t in tasks]


def backward_plan(data: dict, project: dict, today=None, replace=False) -> dict:
    """Work back from the deadline: give each open task a target date, spread by effort.

    Leaves a buffer before the deadline (10% of the time left, 1-7 days). Tasks that
    already have a due date keep it unless replace is True. Returns the proposal without
    changing anything: {"changes": [{"id", "title", "due"}], "end": date, "summary": str}."""
    dl = project.get("deadline") or {}
    due = _date(dl.get("date"))
    if not due:
        raise ValueError("Set a deadline first")
    today = _today(today)
    if due <= today:
        raise ValueError("The deadline has already passed")
    days = (due - today).days
    buffer = min(7, max(1, round(days * 0.1))) if days > 3 else 0
    end = due - timedelta(days=buffer)
    tasks = _ordered_open(data, project)
    if not tasks:
        return {"changes": [], "end": end.isoformat(), "summary": "No open tasks to plan."}
    total = sum(remaining_minutes(t) for t in tasks)
    span = (end - today).days
    changes, cumulative = [], 0
    for t in tasks:
        cumulative += remaining_minutes(t)
        target = today + timedelta(days=max(1, round(span * cumulative / total)) if span >= 1 else 0)
        target = min(target, end)
        if t.get("due") and not replace:
            continue
        changes.append({"id": t["id"], "title": t["title"],
                        "due": datetime.combine(target, time(17, 0)).isoformat(timespec="minutes")})
    st = deadline_status(data, project, today)
    summary = (f"{st['headline']}. " if st else "") + (
        f"Finish by {end.strftime('%b %d').replace(' 0', ' ')}"
        + (f", leaving {buffer} day{'s' if buffer != 1 else ''} of buffer" if buffer else "") + ".")
    return {"changes": changes, "end": end.isoformat(), "summary": summary}


def apply_backward_plan(data: dict, plan: dict) -> int:
    by_id = {t["id"]: t for t in data.get("tasks", [])}
    n = 0
    for c in plan.get("changes", []):
        t = by_id.get(c["id"])
        if t and not t.get("done"):
            t["due"] = c["due"]
            t["reminder_minutes"] = 0  # target dates, not appointments: no pop-up for each one
            t.pop("reminded_at", None)
            n += 1
    return n


def behind_projects(data: dict, today=None) -> list[tuple[dict, dict]]:
    out = []
    for p in data.get("projects", []):
        st = deadline_status(data, p, today)
        if st and st["status"] in ("behind", "past"):
            out.append((p, st))
    return out


def behind_message(project: dict, st: dict) -> str:
    why = "; ".join(st["reasons"]) if st["reasons"] else "it is past the deadline"
    return f"{project['title']}: you're behind for {st['label']} ({st['when']}). {why[0].upper() + why[1:]}."


# ================================================================ 2. reading list
_ARXIV_NEW = r"\d{4}\.\d{4,5}(?:v\d+)?"
_ARXIV_OLD = r"[a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?"
_DOI = r"10\.\d{4,9}/[^\s\"<>]+"


def parse_ref(text: str) -> dict:
    """Tell a DOI, an arXiv id and a URL apart. {"kind": "doi|arxiv|url|title", "id", "url"}."""
    s = str(text or "").strip()
    if not s:
        raise ValueError("Paste a DOI, arXiv ID or link")
    m = re.search(r"arxiv\.org/(?:abs|pdf|html)/(" + _ARXIV_NEW + "|" + _ARXIV_OLD + r")", s, re.I)
    if not m:
        m = re.fullmatch(r"(?:arxiv:\s*)?(" + _ARXIV_NEW + "|" + _ARXIV_OLD + r")", s, re.I)
    if m:
        aid = re.sub(r"\.pdf$", "", m.group(1))
        return {"kind": "arxiv", "id": aid, "url": f"https://arxiv.org/abs/{aid}"}
    m = re.search(r"(?:doi\.org/|^doi:\s*|^)(" + _DOI + ")", s, re.I)
    if m:
        doi = urllib.parse.unquote(m.group(1)).rstrip(".,;)")
        return {"kind": "doi", "id": doi, "url": f"https://doi.org/{doi}"}
    if re.match(r"https?://", s, re.I):
        return {"kind": "url", "id": s, "url": s}
    return {"kind": "title", "id": s, "url": ""}


def new_paper(text: str, today=None) -> dict:
    ref = parse_ref(text)
    return {
        "id": _uid(), "ref": str(text).strip()[:500], "kind": ref["kind"], "ref_id": ref["id"],
        "title": ref["id"][:300] if ref["kind"] == "title" else "", "authors": [], "year": "",
        "abstract": "", "url": ref["url"], "status": "to_read", "notes": "", "summary": [],
        "task_id": "", "added": _today(today).isoformat(), "read_on": "",
        "lookup": "pending" if ref["kind"] != "title" else "",
    }


def paper_label(paper) -> str:
    return paper.get("title") or paper.get("ref") or "Untitled paper"


def find_paper(project, paper_id):
    return next((p for p in (project or {}).get("papers", []) if p.get("id") == paper_id), None)


def _get(url, opener=None, timeout=15, accept="*/*"):
    if opener:
        return opener(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https hosts / user's own link)
        return r.read(2_000_000).decode("utf-8", errors="replace")


def _clean(text):
    text = re.sub(r"<[^>]+>", " ", html.unescape(str(text or "")))
    return re.sub(r"\s+", " ", text).strip()


def _arxiv(aid, opener=None):
    xml = _get("https://export.arxiv.org/api/query?id_list=" + urllib.parse.quote(aid), opener)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entry = ET.fromstring(xml).find("a:entry", ns)
    if entry is None or entry.find("a:title", ns) is None:
        raise ValueError("arXiv has no paper with that ID")
    title = _clean(entry.findtext("a:title", "", ns))
    if not title or title.lower() == "error":
        raise ValueError("arXiv has no paper with that ID")
    return {"title": title,
            "authors": [_clean(a.findtext("a:name", "", ns)) for a in entry.findall("a:author", ns)],
            "year": (entry.findtext("a:published", "", ns) or "")[:4],
            "abstract": _clean(entry.findtext("a:summary", "", ns)),
            "url": f"https://arxiv.org/abs/{aid}"}


def _crossref(doi, opener=None):
    raw = _get("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/"), opener,
               accept="application/json")
    msg = json.loads(raw).get("message", {})
    parts = (msg.get("issued") or msg.get("published-print") or msg.get("published-online") or {}).get("date-parts")
    authors = [" ".join(x for x in (a.get("given", ""), a.get("family", "")) if x) or a.get("name", "")
               for a in msg.get("author", [])]
    return {"title": _clean((msg.get("title") or [""])[0]),
            "authors": [a for a in authors if a],
            "year": str(parts[0][0]) if parts and parts[0] and parts[0][0] else "",
            "abstract": _clean(msg.get("abstract", "")),
            "venue": _clean((msg.get("container-title") or [""])[0]),
            "url": f"https://doi.org/{doi}"}


def _meta(page, *names):
    out = []
    for name in names:
        for m in re.finditer(r"<meta\s+[^>]*(?:name|property)=[\"']" + re.escape(name) + r"[\"'][^>]*>", page, re.I):
            c = re.search(r"content=[\"']([^\"']*)[\"']", m.group(0), re.I)
            if c and c.group(1).strip():
                out.append(_clean(c.group(1)))
    return out


def _webpage(url, opener=None):
    page = _get(url, opener, accept="text/html")
    doi = (_meta(page, "citation_doi", "dc.identifier", "DC.identifier") or [""])[0]
    m = re.search(_DOI, doi)
    found = {}
    if m:
        try:
            found = _crossref(m.group(0), opener)
        except Exception:  # noqa: the page's own tags are enough
            found = {}
    title = (_meta(page, "citation_title", "og:title", "dc.title") or [""])[0]
    if not title:
        t = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        title = _clean(t.group(1)) if t else ""
    date_txt = (_meta(page, "citation_publication_date", "citation_date", "citation_online_date") or [""])[0]
    return {"title": found.get("title") or title,
            "authors": found.get("authors") or _meta(page, "citation_author"),
            "year": found.get("year") or (re.search(r"\d{4}", date_txt).group(0) if re.search(r"\d{4}", date_txt) else ""),
            "abstract": found.get("abstract") or (_meta(page, "citation_abstract", "description", "og:description") or [""])[0],
            "url": url}


def fetch_metadata(paper: dict, opener=None) -> dict:
    """Look a paper up: arXiv's API, Crossref for a DOI, or the page's citation tags for a link.

    Network; call it off the GUI thread. opener(url) -> text replaces the network in tests."""
    kind, rid = paper.get("kind"), paper.get("ref_id") or paper.get("ref")
    if kind == "arxiv":
        return _arxiv(rid, opener)
    if kind == "doi":
        return _crossref(rid, opener)
    if kind == "url":
        return _webpage(rid, opener)
    raise ValueError("Nothing to look up")


def apply_metadata(paper: dict, meta: dict) -> dict:
    for key in ("title", "year", "abstract", "url", "venue"):
        value = str(meta.get(key) or "").strip()
        if value:
            paper[key] = value[:6000] if key == "abstract" else value[:400]
    authors = [str(a).strip()[:80] for a in meta.get("authors") or [] if str(a).strip()]
    if authors:
        paper["authors"] = authors[:40]
    paper["lookup"] = "done"
    return paper


def authors_short(paper) -> str:
    a = paper.get("authors") or []
    if not a:
        return ""
    last = lambda name: name.split()[-1] if name.split() else name
    if len(a) == 1:
        return last(a[0])
    if len(a) == 2:
        return f"{last(a[0])} & {last(a[1])}"
    return f"{last(a[0])} et al."


def citation(paper) -> str:
    bits = [authors_short(paper), f"({paper['year']})" if paper.get("year") else ""]
    return " ".join(b for b in bits if b)


def paper_summary_prompt(paper: dict, project: dict) -> str:
    have = bool(paper.get("abstract"))
    lookup = ("" if have else
              "The app could not fetch this paper's details. Use your arXiv search or web tools to look it "
              "up from the reference below, and fill in title, authors, year and abstract if you find them.\n")
    return (
        "You are the research assistant inside the user's productivity app. Summarise this paper for "
        f"their reading list in the project \"{project.get('title', '')}\" "
        f"({(project.get('description') or '').strip()[:300] or 'no description'}).\n"
        + lookup +
        f"Reference: {paper.get('ref') or paper.get('url')}\n"
        f"Title: {paper.get('title') or '(unknown)'}\n"
        f"Authors: {', '.join(paper.get('authors') or []) or '(unknown)'}\n"
        f"Year: {paper.get('year') or '(unknown)'}\n"
        f"Abstract: {paper.get('abstract') or '(not available)'}\n"
        "Write exactly 3 short lines (each under 160 characters): 1) the question and what they did, "
        "2) the data or method, 3) the main result and why it might matter for this project. "
        "Only state what the abstract or your lookup supports; say so if you could not find the paper.\n"
        'Format: {"summary": ["line 1", "line 2", "line 3"], "title": "", "authors": [], "year": "", '
        '"abstract": ""}\n' + JSON_RULE)


def apply_summary(paper: dict, answer) -> dict:
    if not isinstance(answer, dict):
        raise ValueError("summary was not an object")
    lines = answer.get("summary")
    if isinstance(lines, str):
        lines = [x for x in re.split(r"\n+", lines) if x.strip()]
    lines = [re.sub(r"^\s*(?:\d[.)]|[-*•])\s*", "", str(x)).strip()[:240] for x in (lines or []) if str(x).strip()]
    if not lines:
        raise ValueError("Hermes did not write a summary")
    paper["summary"] = lines[:3]
    # Hermes's lookup only fills gaps; what the app fetched itself wins
    fill = {k: answer.get(k) for k in ("title", "year", "abstract") if answer.get(k) and not paper.get(k)}
    if answer.get("authors") and not paper.get("authors") and isinstance(answer["authors"], list):
        fill["authors"] = answer["authors"]
    if fill:
        apply_metadata(paper, fill)
    return paper


def read_task_title(paper) -> str:
    return ("Read: " + paper_label(paper))[:120]


def set_paper_status(data: dict, paper: dict, status: str, today=None) -> None:
    if status not in PAPER_STATUSES:
        raise ValueError("Unknown reading status")
    paper["status"] = status
    paper["read_on"] = _today(today).isoformat() if status == "read" else ""


def sync_papers(data: dict, today=None) -> bool:
    """Keep a paper's status in step with its reading task: timed means reading, done means read."""
    tasks = {t["id"]: t for t in data.get("tasks", [])}
    changed = False
    for project in data.get("projects", []):
        for paper in project.get("papers", []):
            t = tasks.get(paper.get("task_id"))
            if not t:
                continue
            if t.get("done") and paper.get("status") != "read":
                set_paper_status(data, paper, "read", today)
                changed = True
            elif not t.get("done") and paper.get("status") == "to_read" and (
                    t.get("actual_seconds") or t.get("actual_minutes")):
                paper["status"] = "reading"
                changed = True
    return changed


# ================================================================ 3. run log
def new_run(what: str = "", params: str = "", result: str = "", output: str = "", day=None,
            draft: bool = False) -> dict:
    d = _date(day) or date.today()
    return {"id": _uid(), "date": d.isoformat(), "what": str(what).strip()[:300],
            "params": str(params).strip()[:4000], "result": str(result).strip()[:4000],
            "output": str(output).strip()[:500], "draft": bool(draft)}


def update_run(run: dict, fields: dict) -> dict:
    for key, limit in (("what", 300), ("params", 4000), ("result", 4000), ("output", 500)):
        if key in fields:
            run[key] = str(fields[key] or "").strip()[:limit]
    if "date" in fields:
        d = _date(fields["date"])
        if not d:
            raise ValueError("Use a date like 2026-12-04")
        run["date"] = d.isoformat()
    if "draft" in fields:
        run["draft"] = bool(fields["draft"])
    return run


def find_run(project, run_id):
    return next((r for r in (project or {}).get("runs", []) if r.get("id") == run_id), None)


def filter_runs(runs, text: str = "", days: int | None = None, today=None) -> list[dict]:
    """Newest first. text matches what, settings, result and output; days limits to recent runs."""
    today = _today(today)
    words = [w for w in str(text or "").casefold().split() if w]
    out = []
    for r in runs:
        d = _date(r.get("date"))
        if days and (not d or d < today - timedelta(days=days - 1)):
            continue
        hay = " ".join(str(r.get(k, "")) for k in ("what", "params", "result", "output", "date")).casefold()
        if all(w in hay for w in words):
            out.append(r)
    return sorted(out, key=lambda r: (r.get("date", ""), r.get("id", "")), reverse=True)


def day_notes(data: dict, project: dict, day: date) -> dict:
    """What the app knows about a day's work on a project, for drafting run log entries."""
    iso = day.isoformat()
    focus = [e for e in data.get("focus_log", [])
             if e.get("project_id") == project["id"] and str(e.get("start", ""))[:10] == iso]
    done = [c["title"] for c in data.get("completions", [])
            if c.get("project_id") == project["id"] and str(c.get("at", ""))[:10] == iso]
    focus_titles = {}
    for e in focus:
        focus_titles[e.get("title", "")] = focus_titles.get(e.get("title", ""), 0) + float(e.get("actual_minutes") or 0)
    rec = data.get("history", {}).get(iso, {})
    return {"focus": [(t, round(m)) for t, m in focus_titles.items() if t],
            "done": done, "note": rec.get("note", "")}


def run_draft_prompt(project: dict, day: date, notes: str, known: dict, recent_runs: list) -> str:
    focus_txt = "\n".join(f"- {t}: {m} min" for t, m in known.get("focus", [])) or "(none logged)"
    done_txt = "\n".join(f"- {t}" for t in known.get("done", [])) or "(none)"
    examples = "\n".join(f"- {r['date']} | {r['what']} | settings: {r['params'][:200]} | result: {r['result'][:150]}"
                         for r in recent_runs[:4]) or "(no earlier entries)"
    return (
        "You keep the experiment and run log for a researcher's project "
        f"\"{project.get('title', '')}\" ({(project.get('description') or '').strip()[:300] or 'no description'}).\n"
        f"Draft log entries for {day.strftime('%A %d %B %Y')} from their notes below. One entry per distinct "
        "run, processing job or experiment. Copy parameters, settings, versions, file names and paths exactly "
        "as written; never invent values. If the notes do not mention a run, return an empty list.\n"
        f"Their notes:\n\"\"\"\n{notes.strip() or '(no notes typed)'}\n\"\"\"\n"
        f"Focus time on this project that day:\n{focus_txt}\n"
        f"Tasks finished that day:\n{done_txt}\n"
        f"Day note: {known.get('note') or '(none)'}\n"
        f"Earlier entries, for the style they use:\n{examples}\n"
        'Format: {"runs": [{"what": "what was run, one line", "params": "key = value, one per line", '
        '"result": "what came out, one or two sentences", "output": "output folder or file path, or empty"}]}\n'
        "Answer with ONLY one JSON object, no explanation, no markdown.")


def runs_from_draft(answer, day) -> list[dict]:
    if not isinstance(answer, dict):
        raise ValueError("draft was not an object")
    items = answer.get("runs")
    if not isinstance(items, list):
        raise ValueError("Hermes did not return any runs")
    out = []
    for it in items[:10]:
        if not isinstance(it, dict):
            continue
        params = it.get("params", "")
        if isinstance(params, dict):
            params = "\n".join(f"{k} = {v}" for k, v in params.items())
        elif isinstance(params, list):
            params = "\n".join(str(x) for x in params)
        run = new_run(it.get("what", ""), params, it.get("result", ""), it.get("output", ""), day, draft=True)
        if run["what"]:
            out.append(run)
    return out


# ================================================================ completions (for the weekly review)
def record_completion(data: dict, task: dict, when: datetime | None = None) -> None:
    log = data.setdefault("completions", [])
    log[:] = [c for c in log if c.get("task_id") != task.get("id")]
    log.append({"task_id": task.get("id", ""), "project_id": task.get("project_id", ""),
                "title": task.get("title", ""), "at": (when or datetime.now()).replace(microsecond=0).isoformat()})
    del log[:-1500]


def undo_completion(data: dict, task: dict) -> None:
    data["completions"] = [c for c in data.get("completions", []) if c.get("task_id") != task.get("id")]


# ================================================================ 4. weekly review
def week_start(day=None) -> date:
    day = _date(day) or date.today()
    return day - timedelta(days=day.weekday())


def last_activity(data: dict, project: dict) -> date | None:
    pid = project["id"]
    days = [_date(e.get("start")) for e in data.get("focus_log", []) if e.get("project_id") == pid]
    days += [_date(c.get("at")) for c in data.get("completions", []) if c.get("project_id") == pid]
    days += [_date(p.get("read_on")) for p in project.get("papers", [])]
    days += [_date(p.get("added")) for p in project.get("papers", [])]
    days += [_date(r.get("date")) for r in project.get("runs", []) if not r.get("draft")]
    days += [_date(project.get("created"))]
    days = [d for d in days if d]
    return max(days) if days else None


def week_stats(data: dict, start=None, today=None) -> dict:
    today = _today(today)
    start = week_start(start or today)
    end = start + timedelta(days=6)
    upto = min(end, today)
    inside = lambda v: (lambda d: bool(d) and start <= d <= end)(_date(v))
    rows, idle = [], []
    for p in data.get("projects", []):
        pid = p["id"]
        done = [c["title"] for c in data.get("completions", []) if c.get("project_id") == pid and inside(c.get("at"))]
        read = [paper_label(x) for x in p.get("papers", []) if x.get("status") == "read" and inside(x.get("read_on"))]
        runs = [r for r in p.get("runs", []) if not r.get("draft") and inside(r.get("date"))]
        focus = focus_minutes(data, pid, start, end)
        open_tasks = project_tasks(data, pid, done=False)
        last = last_activity(data, p)
        idle_days = (upto - last).days if last else None
        st = deadline_status(data, p, today)
        row = {"id": pid, "title": p.get("title", ""), "focus": round(focus), "done": done[:12],
               "tasks_done": len(done), "papers_read": read, "runs": len(runs),
               "run_titles": [r["what"] for r in runs][:6],
               "open": len(open_tasks), "open_minutes": sum(remaining_minutes(t) for t in open_tasks),
               "last_activity": last.isoformat() if last else "", "idle_days": idle_days,
               "to_read": sum(1 for x in p.get("papers", []) if x.get("status") != "read"),
               "deadline": st}
        row["active"] = bool(focus or done or read or runs)
        rows.append(row)
        if idle_days is None or idle_days >= IDLE_DAYS:
            idle.append(row)
    rows.sort(key=lambda r: (-r["focus"], -r["tasks_done"], r["title"].casefold()))
    no_project = sum(float(e.get("actual_minutes") or 0) for e in data.get("focus_log", [])
                     if not e.get("project_id") and inside(e.get("start")))
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "label": f"{start.strftime('%b %d').replace(' 0', ' ')} – {end.strftime('%b %d').replace(' 0', ' ')}",
        "is_current": start == week_start(today),
        "projects": rows, "idle": [{"id": r["id"], "title": r["title"], "idle_days": r["idle_days"]} for r in idle],
        "totals": {"focus": round(sum(r["focus"] for r in rows) + no_project),
                   "tasks_done": sum(r["tasks_done"] for r in rows),
                   "papers_read": sum(len(r["papers_read"]) for r in rows),
                   "runs": sum(r["runs"] for r in rows)},
        "review": (data.get("weekly_reviews") or {}).get(start.isoformat()),
    }


def weekly_review_prompt(stats: dict, open_by_project: dict) -> str:
    lines = []
    for r in stats["projects"]:
        dl = r["deadline"]
        bits = [f"{r['focus']} min focus", f"{r['tasks_done']} tasks done", f"{len(r['papers_read'])} papers read",
                f"{r['runs']} runs logged", f"{r['open']} open tasks (~{r['open_minutes']} min)"]
        if dl:
            bits.append(f"deadline: {dl['headline']} [{dl['status']}]")
        if r["idle_days"] is None:
            bits.append("no activity recorded yet")
        elif r["idle_days"] >= IDLE_DAYS:
            bits.append(f"no activity for {r['idle_days']} days")
        done = "; ".join(r["done"][:6])
        nxt = "; ".join(open_by_project.get(r["id"], [])[:6])
        lines.append(f"- {r['title']}: " + ", ".join(bits)
                     + (f"\n    finished: {done}" if done else "") + (f"\n    open next: {nxt}" if nxt else ""))
    return (
        "You are the coach inside a researcher's productivity app. Write their weekly review for "
        f"the week {stats['label']}.\n"
        f"Totals: {stats['totals']['focus']} min focus, {stats['totals']['tasks_done']} tasks done, "
        f"{stats['totals']['papers_read']} papers read, {stats['totals']['runs']} runs logged.\n"
        f"Projects:\n" + ("\n".join(lines) or "(no projects)") + "\n"
        "Be specific and honest. Say what moved and what stalled. Pick at most 3 projects to push on next "
        "week, putting projects with a near or at-risk deadline first, and give 1-3 concrete next steps for "
        "each (each a small task doable in 15-90 minutes). Mention stalled projects worth either restarting "
        "or consciously pausing.\n"
        'Format: {"summary": "3-4 sentences on the week", "push": [{"project": "<exact project title>", '
        '"why": "one sentence", "next": [{"title": "...", "minutes": 45}]}], '
        '"stalled": "one or two sentences about projects that sat still, or empty"}\n' + JSON_RULE)


def clean_weekly_review(answer, data: dict) -> dict:
    if not isinstance(answer, dict):
        raise ValueError("review was not an object")
    titles = {p.get("title", "").casefold(): p for p in data.get("projects", [])}
    push = []
    for item in answer.get("push", [])[:3] if isinstance(answer.get("push"), list) else []:
        if not isinstance(item, dict):
            continue
        project = titles.get(str(item.get("project", "")).strip().casefold())
        steps = []
        for s in item.get("next", []) or []:
            if isinstance(s, str):
                s = {"title": s}
            if isinstance(s, dict) and str(s.get("title", "")).strip():
                m = s.get("minutes")
                steps.append({"title": str(s["title"]).strip()[:120],
                              "minutes": int(m) if isinstance(m, (int, float)) and 0 < m <= 480 else 45})
        push.append({"project_id": project["id"] if project else "",
                     "project": project["title"] if project else str(item.get("project", ""))[:100],
                     "why": str(item.get("why", "")).strip()[:300], "next": steps[:3]})
    return {"summary": str(answer.get("summary", "")).strip()[:1500], "push": push,
            "stalled": str(answer.get("stalled", "")).strip()[:600],
            "written": datetime.now().strftime("%a %H:%M")}


def missing_next_steps(data: dict, review: dict) -> list[dict]:
    """Next steps from a weekly review that aren't tasks in their project yet."""
    out = []
    for item in (review or {}).get("push", []):
        if not item.get("project_id"):
            continue
        have = {t["title"].casefold() for t in project_tasks(data, item["project_id"])}
        for s in item.get("next", []):
            if s["title"].casefold() not in have:
                out.append({"project_id": item["project_id"], **s})
    return out
