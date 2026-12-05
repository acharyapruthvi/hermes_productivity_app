"""Merge the to-do list between computers through a shared folder (iCloud, OneDrive, Dropbox...)."""
import copy
import json
import time
from datetime import datetime
from pathlib import Path

SYNC_NAME = "hermes_todo_sync.json"


def sync_file(folder):
    return Path(folder) / SYNC_NAME


def record_tombstone(data: dict, kind: str, record_id: str, now: float | None = None) -> float:
    """Record a deletion; legacy task ids stay in ``deleted``, projects in ``deleted_projects``."""
    key = {"tasks": "deleted", "projects": "deleted_projects"}.get(kind)
    if key is None:
        raise ValueError(f"Unsupported tombstone kind: {kind}")
    stamp = float(time.time() if now is None else now)
    data.setdefault(key, {})[record_id] = stamp
    return stamp


def clear_tombstone(data: dict, kind: str, record_id: str) -> float | None:
    """Remove one deletion marker for Undo; a missing marker is a no-op."""
    key = {"tasks": "deleted", "projects": "deleted_projects"}.get(kind)
    if key is None:
        raise ValueError(f"Unsupported tombstone kind: {kind}")
    value = data.setdefault(key, {}).pop(record_id, None)
    return None if value is None else float(value)


def stamp_changes(data, snapshot):
    """Mark tasks that changed since `snapshot` (dict id->task) and record deletions."""
    now = time.time()
    seen = set()
    for t in data["tasks"]:
        seen.add(t["id"])
        old = snapshot.get(t["id"])
        core = copy.deepcopy({k: v for k, v in t.items() if k not in ("updated", "pending")})
        if old is None or old != core or "updated" not in t:
            t["updated"] = now
        snapshot[t["id"]] = core
    project_snapshot = snapshot.setdefault("__projects__", {})
    for project in data.get("projects", []):
        # deep copy: a shallow one shares the "groups" list, so adding or renaming a group
        # changed the snapshot too and the edit was never stamped (and lost in the next merge)
        core = copy.deepcopy({k: v for k, v in project.items() if k != "updated"})
        if project["id"] not in project_snapshot or core != project_snapshot[project["id"]]:
            project["updated"] = datetime.now().isoformat(timespec="microseconds")
        project_snapshot[project["id"]] = core
    gone = [i for i in snapshot if i not in seen and i != "__projects__"]
    for i in gone:
        data.setdefault("deleted", {})[i] = now
        del snapshot[i]


def _timestamp(value):
    """Compare legacy numeric task timestamps and ISO project timestamps."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except ValueError:
                return 0.0
    return 0.0


def _merge_tombstones(local, remote, key, now):
    merged = {}
    for source in (remote, local):
        values = source.get(key, {})
        if not isinstance(values, dict):
            continue
        for record_id, value in values.items():
            stamp = _timestamp(value)
            merged[record_id] = max(stamp, merged.get(record_id, 0.0))
    return {record_id: stamp for record_id, stamp in merged.items() if stamp > now - 30 * 86400}


def merge(local, remote, now=None):
    """Return merged tasks and legacy task tombstones. Newest change wins."""
    now = time.time() if now is None else float(now)
    dele = _merge_tombstones(local, remote, "deleted", now)
    deleted_projects = _merge_tombstones(local, remote, "deleted_projects", now)
    projects, _ = merge_projects(local, remote, now)
    live_project_ids = {p["id"] for p in projects}
    by_id = {}
    for src in (remote.get("tasks", []), local.get("tasks", [])):
        for t in src:
            cur = by_id.get(t["id"])
            if cur is None or _timestamp(t.get("updated", 0)) >= _timestamp(cur.get("updated", 0)):
                by_id[t["id"]] = t
    tasks = []
    order = [t["id"] for t in local.get("tasks", [])] + [t["id"] for t in remote.get("tasks", [])]
    for i in dict.fromkeys(order):
        t = by_id[i]
        if dele.get(i, 0) > _timestamp(t.get("updated", 0)):
            continue
        if t.get("project_id") in deleted_projects and t["project_id"] not in live_project_ids:
            t["project_id"] = ""
            t["group_id"] = ""
        tasks.append(t)
    return tasks, dele


def merge_projects(local, remote, now=None):
    """Return merged projects and project tombstones, retaining deletions for 30 days."""
    now = time.time() if now is None else float(now)
    deleted = _merge_tombstones(local, remote, "deleted_projects", now)
    projects = [p for p in merge_records(local.get("projects", []), remote.get("projects", []))
                if deleted.get(p["id"], 0) <= _timestamp(p.get("updated", 0))]
    return projects, deleted


def merge_records(local, shared):
    """Union records by id; the most recently updated version wins."""
    merged = {record["id"]: record for record in local}
    for record in shared:
        current = merged.get(record["id"])
        if current is None or record.get("updated", "") >= current.get("updated", ""):
            merged[record["id"]] = record
    return list(merged.values())


def sync(data, folder, now=None):
    """Merge `data` with the shared file and write the result back."""
    path = sync_file(folder)
    try:
        remote = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        remote = {}
    before = json.dumps([data["tasks"], data.get("deleted", {}), data.get("projects", []),
                         data.get("deleted_projects", {}), data.get("daily_plan", {})], sort_keys=True)
    tasks, dele = merge(data, remote, now=now)
    projects, deleted_projects = merge_projects(data, remote, now=now)
    data["tasks"], data["deleted"] = tasks, dele
    data["projects"], data["deleted_projects"] = projects, deleted_projects
    data["daily_plan"] = {**remote.get("daily_plan", {}), **data.get("daily_plan", {})}
    after = json.dumps([tasks, dele, projects, deleted_projects, data["daily_plan"]], sort_keys=True)
    out = {"tasks": tasks, "deleted": dele, "projects": projects,
           "deleted_projects": deleted_projects, "daily_plan": data["daily_plan"]}
    old_out = {"tasks": remote.get("tasks", []), "deleted": remote.get("deleted", {}),
               "projects": remote.get("projects", []),
               "deleted_projects": remote.get("deleted_projects", {}),
               "daily_plan": remote.get("daily_plan", {})}
    if json.dumps(out, sort_keys=True) != json.dumps(old_out, sort_keys=True):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, indent=2), encoding="utf-8")
        tmp.replace(path)

def export_backup(data, path):
    """Write all current data to a JSON backup file."""
    path = Path(path)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)

def import_backup(path):
    """Read data from a JSON backup file."""
    path = Path(path)
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)

