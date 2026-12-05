"""Ramble -> project: turn a spoken or typed brain-dump into a project with groups and tasks.

No widgets here (unit-tested). The dialog is ramble_dialog.py; the web page uses the same functions.
Flow: ramble_prompt() -> Hermes (job kind "ramble") -> clean_plan() -> preview -> apply_plan().
"""
from __future__ import annotations

import importlib.util
import json
import os
import threading
import uuid
from datetime import date
from pathlib import Path

from hermes_client import JSON_RULE, extract_json

PRIORITIES = ("high", "normal", "low")
MIN_MINUTES, MAX_MINUTES = 15, 60
MAX_GROUPS, MAX_TASKS = 5, 6
MAX_TRANSCRIPT = 20_000


def ramble_prompt(transcript: str, existing_project_titles=()) -> str:
    titles = ", ".join(f'"{t}"' for t in existing_project_titles if t) or "(none)"
    text = (transcript or "").strip()[:MAX_TRANSCRIPT]
    return (
        "The user rambled out loud about a piece of work they want to do. Turn it into a project plan.\n"
        f"Projects they already have (for context only): {titles}\n"
        "Rules:\n"
        "- Use ONLY what the user said. Do not invent facts, names, dates, numbers or deliverables.\n"
        "- Anything unclear or missing that matters for the plan goes in \"questions\" (short questions to the user).\n"
        "- \"description\": 2-3 sentences summarising the goal in the user's own terms.\n"
        f"- 2-{MAX_GROUPS} groups (for example Analysis, Figures, Writing), each with at most {MAX_TASKS} tasks.\n"
        f"- Each task is one concrete action of {MIN_MINUTES}-{MAX_MINUTES} minutes; priority is high, normal or low.\n"
        "Format: {\"title\": \"...\", \"description\": \"...\", "
        "\"groups\": [{\"title\": \"...\", \"tasks\": [{\"title\": \"...\", \"minutes\": 30, \"priority\": \"normal\"}]}], "
        "\"questions\": [\"...\"]}\n"
        "What the user said:\n\"\"\"\n" + text + "\n\"\"\"\n" + JSON_RULE)


def _answer_at(answers, index):
    if isinstance(answers, dict):
        value = answers.get(index + 1, answers.get(str(index + 1), ""))
    elif isinstance(answers, (list, tuple)):
        value = answers[index] if index < len(answers) else ""
    else:
        value = ""
    return str(value or "").strip()


def answer_map(questions, answers) -> dict:
    """{question: answer} with blanks dropped.

    `answers` may be keyed by question text (what the dialog and web page send), by number
    (1-based, older callers) or be a list in question order."""
    out = {}
    if isinstance(answers, dict):
        for i, q in enumerate(questions or []):
            a = answers.get(q)
            if a is None:
                a = answers.get(i + 1, answers.get(str(i + 1)))
            if str(a or "").strip():
                out[q] = str(a).strip()
        for q, a in answers.items():  # answers to questions from earlier rounds
            if isinstance(q, str) and not q.isdigit() and q not in out and str(a or "").strip():
                out[q] = str(a).strip()
    else:
        for i, q in enumerate(questions or []):
            a = _answer_at(answers, i)
            if a:
                out[q] = a
    return out


def normalize_edits(edits) -> dict:
    """Edits as {note, unticked, renamed, changed}; a plain string is just the note."""
    if not isinstance(edits, dict):
        return {"note": str(edits or "").strip(), "unticked": [], "renamed": [], "changed": []}
    return {"note": str(edits.get("note") or "").strip(),
            "unticked": [str(t) for t in edits.get("unticked") or [] if str(t).strip()],
            "renamed": [[str(o), str(n)] for o, n in edits.get("renamed") or []],
            "changed": [dict(c) for c in edits.get("changed") or [] if isinstance(c, dict)]}


def update_plan_prompt(transcript: str, plan: dict, answers, edits) -> str:
    """Prompt for one "Update tasks" round.

    plan: the current draft as ticked/edited in the preview. answers: {question: answer} (or
    numbered/list, see answer_map); skipped questions are listed as unanswered. edits: the free-form
    note, or {note, unticked, renamed, changed} describing what the user changed by hand."""
    current = plan if isinstance(plan, dict) else {}
    questions = current.get("questions") if isinstance(current.get("questions"), list) else []
    given = answer_map(questions, answers)
    answer_lines = [f"{i + 1}. Q: {q}\n   A: {given.get(q) or '(unanswered)'}" for i, q in enumerate(questions)]
    earlier = [(q, a) for q, a in given.items() if q not in questions]
    answer_lines += [f"- Q: {q}\n   A: {a}" for q, a in earlier]
    e = normalize_edits(edits)
    edit_lines = ([f"- Unticked (removed by the user, never re-add): {t}" for t in e["unticked"]]
                  + [f"- Renamed by the user: \"{o}\" -> \"{n}\" (keep the new title)" for o, n in e["renamed"]]
                  + [f"- Changed by the user: \"{c.get('title', '')}\""
                     + "".join(f", {k} {c[k]}" for k in ("minutes", "priority", "group") if k in c)
                     for c in e["changed"]])
    return (
        "Update the project plan using the original ramble, the current plan, the user's answers to your "
        "questions, their note and the edits they made by hand.\n"
        "Original transcript:\n\"\"\"\n" + (transcript or "").strip()[:MAX_TRANSCRIPT] + "\n\"\"\"\n"
        "Current ticked/edited plan JSON:\n" + json.dumps(current, ensure_ascii=False, indent=2) + "\n"
        "Numbered follow-up answers:\n" + ("\n".join(answer_lines) or "(none)") + "\n"
        "Free-form note and edit instructions:\n" + (e["note"] or "(none)") + "\n"
        "Edits the user made in the preview:\n" + ("\n".join(edit_lines) or "(none)") + "\n"
        "Rules:\n"
        "- Use the answers and the note to add, remove, split, merge, reorder or re-estimate tasks, "
        "and to rename or regroup them.\n"
        "- The current plan is authoritative: tasks absent from the current plan were unticked and must stay removed.\n"
        "- Do not re-add unticked tasks, even if they appear in the original transcript.\n"
        "- Preserve user edits to titles, minutes, priorities and groups unless the edit instructions explicitly change them "
        "or an answer clearly changes them.\n"
        "- Questions that have an answer are settled: leave them out of \"questions\". Keep or rephrase the unanswered "
        "ones, and add a new question only for a real gap.\n"
        "- Use ONLY what the user said. Do not invent facts, names, dates, numbers or deliverables.\n"
        "- \"description\": 2-3 sentences summarising the goal in the user's own terms.\n"
        f"- 2-{MAX_GROUPS} groups (for example Analysis, Figures, Writing), each with at most {MAX_TASKS} tasks.\n"
        f"- Each task is one concrete action of {MIN_MINUTES}-{MAX_MINUTES} minutes; priority is high, normal or low.\n"
        "Format: {\"title\": \"...\", \"description\": \"...\", "
        "\"groups\": [{\"title\": \"...\", \"tasks\": [{\"title\": \"...\", \"minutes\": 30, \"priority\": \"normal\"}]}], "
        "\"questions\": [\"...\"]}\n" + JSON_RULE)


def respect_edits(plan: dict, edits, answered=()) -> dict:
    """Enforce the user's hand edits on Hermes's (already cleaned) answer.

    Unticked titles stay out, renamed tasks keep the user's title, and answered questions go."""
    e = normalize_edits(edits)
    gone = {t.casefold() for t in e["unticked"]}
    renamed = {o.casefold(): n for o, n in e["renamed"] if o.strip() and n.strip()}
    done_q = {str(q).casefold() for q in answered}
    groups = []
    for g in plan.get("groups", []):
        tasks = []
        for t in g.get("tasks", []):
            title = renamed.get(t["title"].casefold(), t["title"])
            if title.casefold() in gone or any(x["title"].casefold() == title.casefold() for x in tasks):
                continue
            tasks.append(dict(t, title=title))
        if tasks:
            groups.append(dict(g, tasks=tasks))
    return dict(plan, groups=groups, questions=[q for q in plan.get("questions", []) if q.casefold() not in done_q])


def summarize_diff(diff: dict) -> str:
    """'3 added, 2 changed, 1 removed' (or 'No changes to the tasks')."""
    parts = [f"{len(diff.get(k) or [])} {k}" for k in ("added", "changed", "removed") if diff.get(k)]
    return ", ".join(parts) or "No changes to the tasks"


def preview_rows(plan: dict, diff: dict | None = None) -> list:
    """The rows the preview shows: the plan's tasks with added/changed marks, then the tasks the
    last update removed (greyed out and unticked, so they can be ticked back)."""
    diff = diff or {}
    added = {(m["new"]["group_index"], m["new"]["task_index"]) for m in diff.get("added", [])}
    changed = {(m["new"]["group_index"], m["new"]["task_index"]): m.get("fields", [])
               for m in diff.get("changed", [])}
    rows = []
    for gi, g in enumerate((plan or {}).get("groups", [])):
        for ti, t in enumerate(g.get("tasks", [])):
            key = (gi, ti)
            rows.append({"group": g["title"], "title": t["title"], "minutes": t.get("minutes", 25),
                         "priority": t.get("priority", "normal"), "ticked": True, "src": [gi, ti],
                         "mark": "added" if key in added else "changed" if key in changed else "",
                         "fields": changed.get(key, [])})
    for m in diff.get("removed", []):
        t = m["old"]["task"]
        rows.append({"group": m["old"]["group"] or "Tasks", "title": t.get("title", ""),
                     "minutes": t.get("minutes", 25), "priority": t.get("priority", "normal"),
                     "ticked": False, "src": None, "mark": "removed", "fields": []})
    return rows


def edits_from_rows(plan: dict, rows) -> tuple[dict, dict]:
    """Read the preview rows back: (the ticked plan, {unticked, renamed, changed}).

    Each row is {group, title, minutes, priority, ticked, src}; src is [group, task] in `plan`
    (None for a task the last update removed)."""
    plan = plan or {}
    groups, by_title = [], {}
    unticked, renamed, changed = [], [], []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        title = _text(r.get("title"), 120)
        group = _text(r.get("group"), 80) or "Tasks"
        minutes = _minutes(r.get("minutes"))
        pr = str(r.get("priority", "normal")).lower()
        pr = pr if pr in PRIORITIES else "normal"
        src = r.get("src")
        orig = None
        if isinstance(src, (list, tuple)) and len(src) == 2:
            try:
                orig = plan["groups"][int(src[0])]["tasks"][int(src[1])]
            except (KeyError, IndexError, TypeError, ValueError):
                orig = None
        if not r.get("ticked", True) or not title:
            if title or orig:
                unticked.append(title or orig["title"])
            continue
        if orig is not None:
            if orig["title"] != title:
                renamed.append([orig["title"], title])
            diff = {k: v for k, v in (("minutes", minutes), ("priority", pr))
                    if orig.get(k, 25 if k == "minutes" else "normal") != v}
            if diff:
                changed.append(dict(title=title, **diff))
        if group.casefold() not in by_title:
            by_title[group.casefold()] = {"title": group, "tasks": []}
            groups.append(by_title[group.casefold()])
        by_title[group.casefold()]["tasks"].append({"title": title, "minutes": minutes, "priority": pr})
    edited = dict(plan, groups=groups)
    return edited, {"unticked": unticked, "renamed": renamed, "changed": changed}


def _text(value, limit):
    return " ".join(str(value or "").split())[:limit]


def _minutes(value):
    try:
        m = int(round(float(value)))
    except (TypeError, ValueError):
        return 25
    return max(MIN_MINUTES, min(MAX_MINUTES, m))


def clean_plan(data) -> dict:
    """Normalise Hermes's answer (a dict, or text that may have chatter or ```json fences).

    Trims text, clamps minutes to 15-60, fixes priorities, drops empty groups/tasks and duplicate
    titles. Always returns {"title", "description", "groups", "questions"}; groups may be empty."""
    if isinstance(data, str):
        try:
            data = extract_json(data)
        except ValueError:
            data = {}
    if not isinstance(data, dict):
        data = {}
    groups, seen_groups, seen_tasks = [], {}, set()
    raw_groups = data.get("groups") if isinstance(data.get("groups"), list) else []
    if not raw_groups and isinstance(data.get("tasks"), list):  # flat answer
        raw_groups = [{"title": "Tasks", "tasks": data["tasks"]}]
    for g in raw_groups:
        if not isinstance(g, dict):
            continue
        gtitle = _text(g.get("title"), 80) or "Tasks"
        tasks = []
        for t in g.get("tasks") or []:
            if isinstance(t, str):
                t = {"title": t}
            if not isinstance(t, dict):
                continue
            title = _text(t.get("title"), 120)
            if not title or title.casefold() in seen_tasks:
                continue
            seen_tasks.add(title.casefold())
            pr = str(t.get("priority", "normal")).strip().lower()
            tasks.append({"title": title, "minutes": _minutes(t.get("minutes")),
                          "priority": pr if pr in PRIORITIES else "normal"})
        if not tasks:
            continue
        key = gtitle.casefold()
        if key in seen_groups:  # same group twice: merge
            seen_groups[key]["tasks"].extend(tasks)
            continue
        group = {"title": gtitle, "tasks": tasks}
        seen_groups[key] = group
        groups.append(group)
    for g in groups:
        g["tasks"] = g["tasks"][:MAX_TASKS]
    questions, seen_q = [], set()
    for q in data.get("questions") or []:
        q = _text(q, 200)
        if q and q.casefold() not in seen_q:
            seen_q.add(q.casefold())
            questions.append(q)
    return {"title": _text(data.get("title"), 100), "description": _text(data.get("description"), 1000),
            "groups": groups[:MAX_GROUPS], "questions": questions[:8]}


def _task_markers(plan):
    markers = []
    for gi, group in enumerate((plan or {}).get("groups") or []):
        for ti, task in enumerate(group.get("tasks") or []):
            if isinstance(task, dict):
                markers.append({"group": str(group.get("title") or ""), "group_index": gi,
                                "task_index": ti, "task": dict(task)})
    return markers


def _similar(a, b) -> bool:
    from difflib import SequenceMatcher
    return SequenceMatcher(None, str(a or "").casefold(), str(b or "").casefold()).ratio() >= 0.5


def diff_plans(old_plan: dict, new_plan: dict) -> dict:
    """Compare plan tasks, returning added/changed/removed old/new task markers."""
    old = _task_markers(old_plan)
    new = _task_markers(new_plan)
    unmatched_old = set(range(len(old)))
    added, changed = [], []
    for new_marker in new:
        title = str(new_marker["task"].get("title") or "").casefold()
        match = next((i for i in unmatched_old
                      if str(old[i]["task"].get("title") or "").casefold() == title), None)
        if match is None:  # a reworded title in the same plan position counts as a change...
            match = next((i for i in unmatched_old
                          if (old[i]["group_index"], old[i]["task_index"])
                          == (new_marker["group_index"], new_marker["task_index"])
                          and _similar(old[i]["task"].get("title"), new_marker["task"].get("title"))), None)
            # ...but an unrelated task there is a removal plus an addition (so it can be ticked back)
        if match is None:
            added.append({"old": None, "new": new_marker})
            continue
        unmatched_old.remove(match)
        old_marker = old[match]
        fields = []
        if old_marker["task"].get("title") != new_marker["task"].get("title"):
            fields.append("title")
        if old_marker["task"].get("minutes") != new_marker["task"].get("minutes"):
            fields.append("minutes")
        if old_marker["task"].get("priority", "normal") != new_marker["task"].get("priority", "normal"):
            fields.append("priority")
        if old_marker["group"] != new_marker["group"]:
            fields.append("group")
        if fields:
            changed.append({"old": old_marker, "new": new_marker, "fields": fields})
    removed = [{"old": old[i], "new": None} for i in sorted(unmatched_old)]
    return {"added": added, "changed": changed, "removed": removed}


def _new_task(title, minutes):
    """Same shape as main_window.new_task() (kept in step by a test)."""
    return {"id": uuid.uuid4().hex[:8], "title": title.strip()[:120], "done": False,
            "minutes": minutes, "actual_minutes": 0, "actual_seconds": 0, "project_id": "", "pending": False,
            "reminder_minutes": 15}


def apply_plan(data: dict, plan: dict, transcript: str = "", target_project_id: str | None = None,
               today: date | None = None, answers=None) -> dict:
    """Add the plan to the app data. Returns {"project", "added", "skipped", "new_project"}.

    With target_project_id, tasks go into that project: groups are reused by title, and tasks whose
    title the project already has are skipped. Otherwise a new project is created. The transcript and
    answered follow-up Q/A pairs are kept in project["notes"] (appended with a date if there are notes
    already); only unanswered questions go in project["open_questions"]."""
    plan = clean_plan(plan)
    today = today or date.today()
    project = None
    if target_project_id:
        project = next((p for p in data.get("projects", []) if p.get("id") == target_project_id), None)
        if project is None:
            raise KeyError("That project no longer exists")
    new = project is None
    if new:
        project = {"id": uuid.uuid4().hex[:8], "title": plan["title"] or "New project",
                   "description": plan["description"], "groups": []}
        data.setdefault("projects", []).append(project)
    elif plan["description"] and not project.get("description"):
        project["description"] = plan["description"]
    project.setdefault("groups", [])

    import focus_groups as fg
    have = {t.get("title", "").casefold() for t in data.get("tasks", []) if t.get("project_id") == project["id"]}
    added, skipped = 0, 0
    for g in plan["groups"]:
        group = fg.find_group_by_title(project, g["title"]) or fg.add_group(project, g["title"])
        for item in g["tasks"]:
            if item["title"].casefold() in have:
                skipped += 1
                continue
            have.add(item["title"].casefold())
            t = _new_task(item["title"], item["minutes"])
            t.update(project_id=project["id"], group_id=group["id"], priority=item["priority"])
            data.setdefault("tasks", []).append(t)
            added += 1

    transcript = (transcript or "").strip()
    given = answer_map(plan["questions"], answers)   # includes answers from earlier update rounds
    answered = list(given.items())
    unanswered = [q for q in plan["questions"] if q not in given]
    note_parts = ([transcript] if transcript else []) + [f"Q: {q}\nA: {a}" for q, a in answered]
    if note_parts:
        entry = "\n\n".join(note_parts)
        old = (project.get("notes") or "").strip()
        project["notes"] = f"{old}\n\n— Ramble, {today.isoformat()} —\n{entry}" if old else entry
    if plan["questions"] or answered:
        answered_questions = {q for q, _a in answered}
        qs = [q for q in (project.get("open_questions") or []) if q not in answered_questions]
        qs += [q for q in unanswered if q not in qs]
        project["open_questions"] = qs
    return {"project": project, "added": added, "skipped": skipped, "new_project": new}


# ---------------------------------------------------------------- speech to text (faster-whisper, optional)
DEFAULT_MODEL = "small.en"
SAMPLE_RATE = 16_000
MAX_SECONDS = 10 * 60
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
NO_WHISPER = "pip install faster-whisper for voice"
_models: dict = {}
_load_lock = threading.Lock()  # one model load at a time
_run_lock = threading.Lock()   # one transcription at a time (desktop and web share the model)


def whisper_available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def model_downloaded(name: str = DEFAULT_MODEL) -> bool:
    """True if the model is in the Hugging Face cache (so the first use won't download ~500 MB)."""
    if name in _models:
        return True
    root = Path(os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE")
                or Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub")
    return any(root.glob(f"models--*--faster-whisper-{name}/snapshots/*/model.bin"))


def get_model(name: str = DEFAULT_MODEL):
    """Load (once) and return the Whisper model: CUDA if it really works here, else CPU int8."""
    with _load_lock:
        if name in _models:
            return _models[name]
        from faster_whisper import WhisperModel
        model = None
        try:
            model = WhisperModel(name, device="cuda", compute_type="float16")
            import numpy as np
            list(model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))[0])  # cuDNN/cuBLAS missing fails here
        except Exception:  # noqa: no GPU, no CUDA libraries...
            model = WhisperModel(name, device="cpu", compute_type="int8")
        _models[name] = model
        return model


def pcm16_to_float(raw: bytes):
    import numpy as np
    return np.frombuffer(raw[: len(raw) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0


def decode_file(source):
    """Decode an audio file (path or file object; webm/ogg/mp4/wav...) to 16 kHz mono float32 with PyAV.

    faster-whisper's own decode_audio() passes an argument newer PyAV versions no longer accept, so this
    uses only the basic PyAV API. Stops after MAX_SECONDS."""
    import av
    import numpy as np
    chunks, total = [], 0
    with av.open(source, mode="r") as container:
        if not container.streams.audio:
            raise RuntimeError("That recording has no audio")
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)

        def take(frames):
            nonlocal total
            for f in frames or ():
                a = f.to_ndarray().reshape(-1)
                chunks.append(a)
                total += len(a)
        for frame in container.decode(stream):
            take(resampler.resample(frame))
            if total > SAMPLE_RATE * MAX_SECONDS:
                break
        take(resampler.resample(None))  # flush
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def transcribe(audio, name: str = DEFAULT_MODEL) -> str:
    """Text from audio: 16 kHz mono float32 samples, raw int16 PCM bytes, a file path or a file object
    (any format PyAV can read, such as the browser's webm/opus). Raises RuntimeError without faster-whisper."""
    if not whisper_available():
        raise RuntimeError(NO_WHISPER)
    if isinstance(audio, (bytes, bytearray)):
        audio = pcm16_to_float(bytes(audio))
    elif not hasattr(audio, "shape"):
        audio = decode_file(audio)
    audio = audio[: SAMPLE_RATE * MAX_SECONDS]
    if len(audio) < SAMPLE_RATE // 4:
        return ""
    model = get_model(name)
    with _run_lock:
        segments, _info = model.transcribe(audio, language="en" if name.endswith(".en") else None,
                                           vad_filter=True, beam_size=5)
        return " ".join(s.text.strip() for s in segments).strip()


# ---------------------------------------------------------------- shared state and the saved draft
STATES = ("idle", "listening", "transcribing", "thinking", "ready", "updating", "failed")

# The preview's working state, kept in ramble_draft so a close, restart or failed update loses nothing.
#   answers: {question: answer} typed for the current questions;  refine_note: the free-form box
#   qa: [[question, answer]] settled in earlier rounds;  unticked: titles the user removed
#   versions: earlier rounds, for "Undo update";  rows/diff/change_summary: what the preview shows
PREVIEW_KEYS = ("plan", "answers", "refine_note", "qa", "unticked", "versions", "rows", "diff", "change_summary")


def empty_state() -> dict:
    return {"status": "idle", "transcript": "", "plan": None, "error": "", "update_error": "", "project_id": "",
            "answers": {}, "refine_note": "", "qa": [], "unticked": [], "versions": [], "rows": [], "diff": {},
            "change_summary": ""}


def load_draft(data: dict) -> dict:
    """The saved draft (old data files have none, or only text/project_id)."""
    d = data.get("ramble_draft")
    if not isinstance(d, dict):
        return {"text": "", "project_id": ""}
    out = {"text": str(d.get("text", "")), "project_id": str(d.get("project_id", "") or "")}
    if isinstance(d.get("plan"), dict) and d["plan"].get("groups"):
        defaults = empty_state()
        for k in PREVIEW_KEYS:
            v = d.get(k, defaults[k])
            out[k] = v if isinstance(v, type(defaults[k]) if defaults[k] is not None else dict) else defaults[k]
        if not isinstance(out.get("answers"), dict):
            out["answers"] = {}
    return out


def save_draft(data: dict, text: str, project_id: str = "", preview: dict | None = None) -> None:
    d = {"text": text or "", "project_id": project_id or ""}
    if preview and isinstance(preview.get("plan"), dict):
        d.update({k: json.loads(json.dumps(preview.get(k))) for k in PREVIEW_KEYS if k in preview})
    data["ramble_draft"] = d


def clear_draft(data: dict) -> None:
    data.pop("ramble_draft", None)


def ticked_plan(plan: dict, keep) -> dict:
    """The plan with only the tasks whose (group index, task index) is in `keep`."""
    keep = {tuple(k) for k in keep}
    groups = []
    for gi, g in enumerate(plan.get("groups", [])):
        tasks = [t for ti, t in enumerate(g.get("tasks", [])) if (gi, ti) in keep]
        if tasks:
            groups.append(dict(g, tasks=tasks))
    return dict(plan, groups=groups)
