# Handoff — Hermes Productivity Hub

_Written 2026-12-04. Read README.md first for how the app works; this file is about the current work._

## Goal

A PyQt6 desktop productivity app (Windows) with the local Hermes agent as planner, plus a web version of the
same live app for the Mac over Tailscale. The current round covers colour themes, Ramble → project on desktop
and web, iterative plan refinement with Undo, Clear Today, project deletion with task choices and Undo, and
the web orb. GitHub sharing has not started.

## Standing rules

- Hermes requests go through the existing queue (`enqueue(kind, prompt, ctx)` → `on_job_done` / `on_job_failed`).
- Old `app_data.json` files must still load: add defaults, never require new keys.
- The full test suite must pass before and after a change.
- Ask before deleting any file, including `_backup_before_themes_ramble/`.
- Never read or print the real web access key. Never touch the existing `tailscale serve` on port 443; this app
  uses 8443 → 127.0.0.1:8787.
- For live web checks, use a demo copy with its own test key and temporary data, never the real key or data.

## Where things stand

| Part | State |
|---|---|
| Colour themes | Implemented on desktop and web. Theme tests pass. Desktop screenshots for every theme are still pending. |
| Ramble → project | Desktop and web recording/typing, preview and Create are implemented. Answer fields, refinement notes, Update plan and Undo update now use the same queue on both surfaces. |
| Clear Today | Implemented on desktop and web; tasks are set aside, not deleted. |
| Project deletion | Implemented on desktop and web: Keep tasks / Delete tasks / Cancel, sync tombstones and immediate Undo. Unit and UI workflow tests pass. |
| Web orb | Implemented. JavaScript tests cover picking a pet colour, keeping it across a state poll, clearing the override and colour visibility/contrast. |
| README | Updated for Clear Today, project deletion, Ramble refinement/Undo and web orb colour behaviour. |
| Research tools | Deadlines + backward planning, reading list, run log, weekly review: desktop and web (`research.py`, `research_host.py`, `research_view.py`; tests in `test_research.py`, `test_research_ui.py`). Checked in an isolated demo (desktop offscreen screenshots, web in a browser) with Hermes stubbed. Real arXiv/Crossref lookup checked. A real Hermes summary/draft/weekly answer is not yet checked. |
| GitHub upload | Not started. The directory is not currently a Git repository; visibility and publication choices are still pending. |

Unit/API/JavaScript tests are not a substitute for a real microphone recording, a real Hermes response, or an
interactive browser run. Those limits must remain explicit until each check is actually performed. Check the
live process and port separately; do not infer the running app's state from tests.

## Files involved

New:
- `ramble.py`: Ramble logic with no widgets: prompt construction, plan cleanup/application, update prompts and
  summaries, draft helpers, and speech to text (`whisper_available`, `get_model`, `transcribe`,
  `model_downloaded`).
- `ramble_dialog.py`: non-modal Qt dialog with recording/transcription, editable preview, open-question
  answers, refinement notes, Update plan and Undo update.
- `tests/test_theme.py`, `tests/test_ramble.py`: theme and Ramble coverage.

Changed:
- `theme.py`: `THEMES`, `palette()`, `fit_accent()` / `readable_accent()`, `configure()`, `wants_dark()`,
  `web_vars()`.
- `main_window.py`: theme controls; shared `ramble_state`; queued `ramble` and `ramble_update` jobs;
  `ramble_undo_update`; Clear Today / Bring back; project deletion Undo. The Ramble update signature is
  `ramble_update(answers, edits_note, plan)`.
- `projects_view.py`: Ramble button and task-choice project deletion dialog, with Cancel as the safe default.
- `pet_widget.py`: orb colours and state rendering.
- `focus_groups.py`: `ramble_model` setting and `delete_project`, which supports keeping/deleting tasks,
  returns deep-copied Undo state, writes sync tombstones and cleans dependent references.
- `web_server.py`: theme, Ramble, Clear Today and project actions in the snapshot/API. Ramble follow-up actions
  are `ramble_update` and `ramble_undo_update`; serialized state includes `answers`, `versions` and
  `change_summary` with backward-compatible defaults. `POST /api/ramble/audio` requires sign-in and the
  X-Hermes header, has a 25 MB / ~10 minute limit, and transcribes off the GUI thread.
- `web/app.html`: themes, Ramble modal and follow-up controls, Clear Today, project deletion/Undo and the
  canvas orb. `ramblePlanFromPreview()` reads the rendered `[data-g]` groups and `[data-t]` rows. An explicit
  `S.pet_color` wins over a polled `pet.color` until the override is cleared.
- `requirements.txt`: optional `faster-whisper` line.
- `tests/test_web_server.py`, `tests/test_projects.py`, `tests/test_focus_groups.py`: API, UI workflow,
  deletion/Undo and real-JavaScript orb/Ramble checks.
- `README.md`: themes, Ramble and refinement, Clear Today, project deletion/Undo and web orb behaviour.

Data added to `app_data.json` (all optional; old files load):
- `appearance`: `{theme, mode, accent}`
- `ramble_draft`: `{text, project_id}`
- `today_aside`: `{day, ids}`
- `settings.ramble_model`
- `projects[].notes`, `projects[].open_questions`

Other:
- `_backup_before_themes_ramble/`: copies of the .py files and app.html from before spec 2. **Keep it until the user says to delete it.**
- `server.py` exists only in the backup. It was a broken stray (no `Path` import, no sign-in) and nothing imports it; it was left out on purpose.
- `web/access_key.txt` holds a key. **Never commit or share it.**

## Verification and remaining checks

The focused desktop follow-up workflow, web API update/Undo round trip, preview-during-update check, static
web controls check and JavaScript task-row serialization check pass. Project deletion/Undo, orb and theme
tests also pass. Use the complete discovered suite as the release gate and record its actual result rather
than relying on older counts in this handoff.

Use the same Microsoft Store Python 3.13 interpreter that runs the app. In bash on this PC:

```bash
cd /f/hermes_productivity_app
PYTHONPATH='C:/Users/DaVinci/AppData/Local/Packages/PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0/LocalCache/local-packages/Python313/site-packages' \
QT_QPA_PLATFORM=offscreen \
/c/Users/DaVinci/AppData/Local/Microsoft/WindowsApps/python3.13.exe \
  -W ignore::ResourceWarning -m unittest discover -s tests -p 'test_*.py' -v
```

Still to verify:

1. Run the complete suite after the final code edits and record the result.
2. In an isolated desktop instance with temporary `CONFIG_DIR` / `DATA_FILE`, exercise Delete project →
   Keep/Delete tasks → Undo, Ramble answer/refinement → Update → Undo with a controlled response, and
   representative themes with `widget.grab()` screenshots. Offscreen screenshots check layout/clipping only,
   not font appearance.
3. In a demo web instance with temporary data and a test-only key, exercise browser controls, project
   deletion/Undo and orb colour persistence. Stop the demo server afterwards.
4. A real microphone recording and a real Hermes response remain separate checks. The first speech-model use
   may download about 500 MB. Do not claim these passed unless actually run.
5. After changing Python files, restart the real app before expecting it to serve the new backend. `app.html`
   alone is read from disk on each request. Check the process/port separately before restarting.

## GitHub publication — waiting on user choices

- Private or public (private recommended).
- Install/use GitHub CLI, or have the user create the repository on github.com.
- Whether to replace the Tailscale address in `README.md` / `MAC_SETUP.md` with a placeholder.

Keep these out of the repository with `.gitignore`: `web/access_key.txt`, `.venv/`, `__pycache__/`,
`_backup_before_themes_ramble/`, the stray 128-byte `notepad.exe`, and any `*.key` / `.env` files. Real user
data lives in `%USERPROFILE%\.hermes_productivity_hub`, outside the project.

Ask before deleting `_backup_before_themes_ramble/` or any other file.

## How to run

- App: `python main_window.py` (it normally runs with `pythonw.exe`; to restart, stop the processes whose command line
  contains `main_window.py`, then start one copy and check that port 8787 is listening).
- Web: on the PC `http://127.0.0.1:8787`; on the Mac the https Tailscale link in README.md (port 8443). The
  microphone in the browser needs https or this PC.
