# Hermes Productivity Hub

A PyQt6 desktop app (Windows) for planning and doing focused work, with your local **Hermes agent** as the
planner. It has a to-do list with research projects and task groups, a Pomodoro timer with an animated
companion, Google Calendar, weather, a Daily Review, and a web version you can open from your Mac.

## How it talks to things

| Part | How it works |
|---|---|
| **Hermes** | Each request runs `hermes chat --query-file - -Q --oneshot` (`hermes_client.py`) with the chosen provider/model, and the reply is read as JSON. Jobs run one at a time in a queue, in the background. |
| **Google Calendar** | Through Hermes' **google-workspace** skill: the app runs `%LOCALAPPDATA%\hermes\skills\productivity\google-workspace\scripts\google_api.py` with the Python that has the Google libraries (`calendar_client.py`). Sign-in is handled by that skill; the app stores no Google tokens itself. |
| **Weather** | Open-Meteo, no key: city lookup at `https://geocoding-api.open-meteo.com/v1/search`, forecast at `https://api.open-meteo.com/v1/forecast` (`weather_widget.py`). Retries with backoff if the network is down. |
| **Web version** | A small server inside the app (`web_server.py`, port 8787), reached from the Mac over Tailscale. See [MAC_SETUP.md](MAC_SETUP.md). |

## Features

### Today
- Tasks with estimates. Quick-add understands metadata:
  `Draft intro 45m tomorrow 14:00 #MARCI_MOC/Writing !high every week`
  - `#project` files the task in a project; `#project/group` also puts it in a group (the group is created
    if it doesn't exist; write spaces as `_` or `-`).
  - `!high` / `!low`, `30m` / `1.5h`, `today` / `tomorrow [at] 14:00`, `every day|weekday|week|month`.
- **Plan my day**: Hermes suggests tasks around your calendar. Hermes can also split a big task into steps.
- **Clear** (on Today and in the web version) opens a menu. Nothing in it deletes or completes a task.
  - **Set aside for now**: hides today's tasks until you press **Bring back**, the day changes, or you start a group.
  - **Clear Today**: moves the tasks off Today until you put them back, even across days. They stay in their
    projects/groups. An **Undo** toast shows for 15 seconds.
  - **Cleared tasks… (n)**: lists every cleared task, including ones with no project. Tick tasks and press
    **Put back on Today**. Starting a group also brings back that group's cleared tasks, and the next
    occurrence of a repeating task shows on Today again.
  - Each task's details also have a **Show on Today** checkbox.
- **Work on group** (see below), and the banner for the afternoon check and replanning.
- Pomodoro timer (25/5) with the orb companion; after each session Hermes asks what you got done and picks
  what's next. Optional off-task nudge ("Nudge me if I drift off-task").
- Focus time goes to the task selected while the timer runs, second by second. Tick a task off mid-session
  and the status bar shows how long it actually took against the estimate. Switching tasks, Reset and quitting
  keep the time already worked, and a finished session always counts its full 25 minutes. A task that was
  never timed says so instead of "took 0m".

### Research projects and task groups (`Ctrl+2`)
- Projects hold tasks; inside a project, tasks can be sorted into **groups** (for example Figures, Writing).
- The task list shows collapsible group headers: `Figures — 2/5 done · 70 min left`. A group with more than
  8 open tasks shows "Large group — split it?".
- **New group**, and right-click a group header to rename, move up/down or delete it. Deleting a group
  moves its tasks to Ungrouped; it never deletes tasks.
- Double-click a task for details: project, group, estimate, actual time, due date, schedule, repeat, reminder.
- **AI suggest**: Hermes proposes tasks for the project, already sorted into groups (it reuses existing
  group names). **Use a template**, and **Schedule today** fits the project's tasks into your free time.
- **Delete project…** (next to Edit project, on desktop and web) names the project and how many open and done
  tasks it has, then offers **Delete project, keep tasks** (the default; the tasks lose their project and
  group) or **Delete project and its tasks** (red), or Cancel. A backup is written first. A toast with
  **Undo** stays for about 15 seconds and restores the project, its groups and tasks exactly; the undo data
  lives only in memory until the toast goes (the backup file remains).
- Deleting also cleans up what pointed at the project: the selected project (the page moves to a neighbour),
  an active "Work on group" inside it, afternoon-check / replan suggestions, and schedule blocks for deleted
  tasks. Daily Review keeps the old group name in "Focus by group".
- Sync: deleted projects (and deleted tasks) leave a tombstone for 30 days, so an older copy on another
  computer can't bring them back. Undo removes the tombstone.

### Work on group
Start it from the project page, the **Work on group** button on Today, or the tray icon menu.
- The picker lists every group with open tasks: project, open count, minutes left, and a **due soon**
  badge if any task is due within 3 days. Badged groups come first.
- Today then shows that group's tasks first, under a banner (`Working on: MARCI_MOC → Figures`, with
  **Exit**). Hermes selects the next task — earliest due date, then priority (high > normal > low), then
  list order — and starts a focus session.
- Tick a task off and the next one is selected. When the group is empty you get a toast, the orb shows
  "Done", and it offers the next due-soon group.
- Focus time is logged per group and shown in the Daily Review ("Focus by group").

### Afternoon check
Runs every 5 minutes in the background, separately from the timer and the off-task watcher. It nudges only
when **all** of these are true:
- it's inside the check window (default 13:00–17:00, weekdays);
- no focus session is running or paused;
- more than 75 minutes since your last focus session ended **and** since you last finished a task;
- you're at the computer (input in the last 10 minutes);
- no calendar event is happening now;
- it hasn't nudged in this quiet stretch yet, and fewer than 2 times today.

The nudge picks a group for you (due soon first, otherwise the one you worked on most recently):
"Figures has 3 tasks (70 min). Start?" It appears on Today with **Start**, **Replan rest of day** and
**Not now**, the orb shows "Heads up", and you get a desktop toast if the window isn't in front (clicking it
opens Hermes).

### Replan rest of day
From the check-in, the 4pm overload warning or the tray menu. Hermes gets your open tasks for today with
**calibrated estimates** (adjusted from how long your focus sessions on that project really took), the free
time left until the end of the work day minus calendar events, and returns what to keep and what to defer.
You see the plan first; **nothing changes until you confirm**. Deferred tasks get a due date of tomorrow 9:00.

Once a day at 16:00, if the remaining estimate is more than the free time left, you get
"~90 min over what's left today — replan?".

### Web version (Mac, or any browser)
The same live app in a browser: Today, Projects (groups, Work on group, task details, AI suggest), Calendar,
Hermes Chat and Daily Review, plus the check-in and replan banners, Ramble → project and the Theme picker. The PC must be on with Hermes running.

- On this PC: `http://127.0.0.1:8787`
- On the Mac (Tailscale on, same account): `https://your_computer.tail892e49.ts.net:port_number`

Sign in once per browser with the access key from the sidebar: **Mac access → Show access key…**.
See [MAC_SETUP.md](MAC_SETUP.md).

### Settings (in `app_data.json` → `settings`)

| Setting | Default | What it does |
|---|---|---|
| `due_soon_days` | `3` | "Due soon" badge if a task in the group is due within this many days |
| `checkin_start`, `checkin_end` | `"13:00"`, `"17:00"` | Afternoon check window |
| `checkin_weekdays_only` | `true` | Skip weekends |
| `checkin_gap_minutes` | `75` | Quiet time before a nudge |
| `checkin_daily_cap` | `2` | Most nudges per day |
| `checkin_idle_seconds` | `600` | Only nudge if you used the computer within this long |
| `overload_check_hour` | `16` | Hour of the once-a-day overload check |
| `work_end_hour` | `17` | End of the work day, for "free time left" |
| `ramble_model` | `"small.en"` | faster-whisper model for Ramble → project (for example `base.en` is faster, `medium.en` more accurate) |

Edit the file while the app is closed (it rewrites the file on save). Other keys: `review_hour` (default 18)
for the Daily Review reminder, `sync_folder` for syncing.

### Daily Review (`Ctrl+5`)
- Focus time, sessions, tasks done, streak, a 7-day chart, focus by group, and where your app time went
  (while the nudge option is on).
- Rate the day, add a note, then **Write my review with Hermes**: summary, wins, a tip, suggested tasks for
  tomorrow and stale tasks to let go (asks before removing). Reminder once a day after `review_hour`.
- About 90 days of history are kept in `app_data.json` under `history`.

### Research tools: deadlines, reading list, run log, weekly review
Logic in `research.py` (no Qt), window actions in `research_host.py`, desktop widgets in `research_view.py`;
the web page calls the same actions. Everything is stored inside each project, so it syncs with projects.
- **Deadline** (Projects → Deadline menu): a hard date for the project. The project shows a countdown such as
  "LPSC abstract due Mar 10, so 14 tasks over 6 weeks, about 4 h/week". **Plan backward** gives each open task
  without a date a target date, spread by effort in group order, leaving a buffer before the deadline
  (10% of the time left, 1–7 days). After a week, a project is marked **behind** if the last two weeks'
  focus time is under 75% of the pace needed, or a task is past its target date. A warning appears once a
  day from 9:00.
- **Reading list** tab: paste a DOI, arXiv ID or link. The app looks the paper up (arXiv API, Crossref, or
  the page's citation tags) and Hermes writes a three-line summary. If the lookup finds nothing (Crossref
  often has no abstract), Hermes is asked to search for it. **Start reading** adds a timed "Read: …" task
  (Reading group) on Today. Timing it marks the paper Reading, and finishing it marks it Read.
- **Run log** tab: date, what you ran, settings, result, output folder. Search covers all fields, with a
  7/30-day filter. **Draft from notes** asks Hermes to turn the day's notes (plus that day's focus sessions
  and finished tasks) into entries, marked as drafts until you confirm them.
- **Weekly Review** (`Ctrl+6`): per-project focus, tasks done, papers read and runs logged for the week
  (Monday–Sunday), projects with no activity for 2+ weeks, and **Plan next week with Hermes**, which
  picks up to three projects to push on with next steps you can add as tasks. Finished tasks are kept
  in `completions` so they still count after the nightly clean-up.

### Calendar (`Ctrl+3`)
Day / week / month views of Google Calendar; add and delete events; event colours by category (Hermes sorts
new event titles into workout, work, meeting, study, personal, meal, other).

### Hermes Chat (`Ctrl+4`)
Chat with Hermes; pick the provider/model at the top. Things to do become tasks on Today, and "put it in
my calendar" becomes events.
- Asking for tasks you already have, like "make my todos" or "add my abstract tasks to today", puts those
  tasks back on Today (cleared or set aside ones too) instead of making copies.
- Each reply ends with what actually changed, for example "(Added 2 to Today. Put 3 back on Today.)". If
  Hermes says it added something but sent nothing, the reply says so.
- Small models that answer with a plain numbered list, or with slightly broken JSON, still get their tasks
  added.

### Sync between computers
**Sync** in the sidebar: pick a folder that syncs (OneDrive, iCloud Drive, Dropbox). Tasks, projects (with
their groups) and day plans merge by newest change; deletions are kept as tombstones for 30 days.

### Pets: the orb and six characters
The focus companion in the Focus card is the orb by default. You can swap it for one of six pets. All of
them are drawn in code (desktop and web page) and share one simulation: the same states, eyes (two capsules
that follow the mouse, blink, wander, droop while you focus, close on a break and widen on a heads up),
speech bubble, pokes, thinking light, session ring and 4-minute idle greying. The state colours mean the
same for every character (focus indigo, break teal, heads up red, done gold, paused amber). The pets show
them on their outlines, spots, streaks or solar panel and keep their own body colours.

| Character | What it reacts to |
|---|---|
| Orb | The original: colour and light show the state (below) |
| Dust devil | Five swaying, spinning layers: slow when ready, fast while you focus, almost still when paused, calm on a break. Dust drifts off it |
| Frost | A hexagonal crystal. One small crystal floats around it per focus session finished today (up to 8). A highlight sweeps across it while you focus; it shrinks and drips on a break |
| Tardigrade | Its legs walk while a session runs. It squashes flat when today is overloaded and springs back after a replan; it curls into a ball when idle |
| Pebble rover | Drives one step to the right per task finished today (wraps round; resets each day). Wheels turn as it drives; it parks and lowers its mast when idle |
| Lamp moth | Wings flap slowly when ready, slower and wider while you focus. Its lamp glow grows with minutes of unbroken focus (up to 45); it flickers and dims when the off-task nudge fires. A pause, Reset or nudge starts the count again |
| Night sky | One star lights per task finished today, joined in a chain; faint stars wait ahead for each open task (up to 8). A twinkle runs along the chain when you finish a whole group |

**Picking one:** right-click the companion → **Character** (desktop and web; long-press on touch screens),
the sidebar's **Theme** menu → **Pet** (with thumbnails), or the **Pet** thumbnails under the Theme button on
the web page. It's saved as `pet_character` in `app_data.json` (`orb`, `dust`, `frost`, `tardigrade`,
`rover`, `moth`, `sky`); older data files without the key, or an unknown value, load the orb. Desktop and
web follow each other within one refresh. **Colour** is the orb's: it's greyed out while a pet is chosen.
The tray and window icon stay the orb. On the web page, pets slow right down when the system asks for
reduced motion.

**For developers:** `pet_characters.py` holds `PET_SPECS` (every pet's colours, sizes and speeds) and one
painter per pet. `pet_widget.PetWidget` runs the shared simulation and draws the eyes;
`set_context(sessions=, tasks_done=, open_tasks=, focus_minutes=, overloaded=, nudge=, group_done=)` hands it
the day's numbers (no extra timers; painting stops while hidden). `web_server.snapshot()` sends the same
`PET_SPECS` table to the page, so the JS painters in `web/app.html` can't drift from the desktop ones. The web
action is `{"type": "pet_character", "character": "..."}`.

| State | What the orb does |
|---|---|
| Ready | Slow breathing, blinks, eyes follow the mouse and wander when you're still |
| Focusing | Indigo, heavy-lidded eyes looking down, a ring fills as the session runs |
| Paused | Dims to amber and almost stops moving |
| Break | Teal, eyes closed in a relaxed arc |
| Done | Warm gold, pleased eyes and ripples when you add or finish a task (or a whole group) |
| Heads up | Red pulse, wide eyes and a shake: break over, off-task, or the afternoon check |
| Listening | Pulses to the beat when music plays during a break |
| Idle | Dims its resting colour and closes its eyes after 4 minutes without mouse movement on the PC; wakes when you move the mouse, use the web page, or pick a colour |

A spinning rim light while Hermes is thinking. Click it for a reply, five quick clicks to make it spin.

**Orb colour.** Ready and Idle show the orb's resting colour (Idle dimmed); Focusing, Paused, Break, Done,
Heads up and Listening keep their own state colours. Change it by right-clicking the orb (desktop and web;
long-press on touch screens) or, on the web, with the **Orb colour** swatches under the Theme button (the
current colour is ringed). The choice is saved as `pet_color` and both sides show it within one refresh.
One rule everywhere: choosing a theme sets the orb colour; a colour picked by hand afterwards stays across
refreshes and restarts until you choose a theme again.

### Ramble → project (`Ctrl+R`)
Talk (or type) about a piece of work and Hermes turns it into a project with groups and tasks.
Open it from **Ramble…** on the Projects page, `Ctrl+R`, or the tray menu; on the web page it's **🎙 Ramble** on Projects.
- Press **Record** and talk, or type. Speech is transcribed on this PC with faster-whisper (model
  `small.en` by default, on the GPU if CUDA works, otherwise the CPU). The first use downloads the model
  (~500 MB, one time). Without faster-whisper installed, typing still works (`pip install faster-whisper`).
- Pick **New project** or an existing project, then **Make it a project**. Hermes returns 2–5 groups of
  15–60 minute tasks and lists what it couldn't tell from what you said as **open questions**. It is told
  not to invent facts.
- Check the preview: rename the project, untick tasks, change minutes and priority.
- **Answer Hermes's questions** in the box under each one (blank = skip) and/or write a note, then press
  **Update tasks** (enabled once something is filled in). One Hermes job goes through the queue; the preview
  stays up with what you typed while it works. Hermes uses the answers to add, remove, split, merge, reorder
  or re-estimate tasks. Your hand edits win: unticked tasks stay out, renamed titles are kept, and answered
  questions drop off (unanswered ones stay, and it only adds a new question for a real gap).
- After an update the preview marks **new** and **changed** tasks, shows removed tasks greyed out (tick one to
  keep it), and a summary such as "3 added, 2 changed, 1 removed". Every round is a version: **Undo update**
  goes back one, any number of times. If an update fails, the current version and your answers stay and the
  error is shown. Nothing is saved as tasks until you press Create. Desktop and web share the same state.
- **Create** saves only the ticked tasks; **Back** returns to your text. Adding to an existing project reuses
  its groups and skips tasks it already has.
- What you said is kept in the project's notes (with a date when appended), followed by every answered
  question as "Q: … / A: …"; only questions still unanswered go in `open_questions`. Both sync.
- The draft is saved while you type and after each transcription, update or failure — including the preview,
  your answers, note and versions — and comes back if you close the window or restart. It's cleared only after Create. If you close the dialog while Hermes works, it
  reopens on the preview when the answer arrives.
- On the web page, recordings are sent to the PC (up to ~10 minutes / 25 MB) and transcribed there.
  The microphone needs the https link (or the PC itself).

### Design
Sidebar plus one page at a time (`theme.py`). On Windows 11 the window uses an acrylic backdrop (set
`HERMES_NO_GLASS=1` to turn it off). Shortcuts: `Ctrl+1`–`Ctrl+5` pages, `Ctrl+N` new task, `Ctrl+R` ramble,
`Ctrl+Enter` start/pause the timer. Closing the window keeps Hermes in the tray.

**Theme** (sidebar, under Mac access; also the **Theme** button on the web page):
- Colour themes: Classic, Forest, Sunset, Ocean, Lavender, Mars and Graphite, each in light and dark.
  Picking one also sets the orb's resting colour (its state colours, such as Focusing or Break, don't change).
- **Custom accent colour…** picks any colour. It is darkened or lightened just enough that white button text
  and the accent on cards stay readable (contrast at least 3:1). **Remove custom accent** goes back to the theme's.
- **Match system**, **Always light** or **Always dark**. A fixed choice wins when the system switches.
- Saved in `app_data.json` under `appearance` (`theme`, `mode`, `accent`), and the web page uses the same colours.

## Quick start

```powershell
pip install -r requirements.txt
# Hermes must be installed and on PATH (`hermes chat` works in a terminal).
# For the calendar, set up Hermes' google-workspace skill (sign in to Google there).
python main_window.py
```

Data lives in `%USERPROFILE%\.hermes_productivity_hub\app_data.json` (timestamped backups go to `backups\`
next to it). Older data files are upgraded automatically when the app opens.

## Project structure

```
main_window.py      the desktop app: Today, timer, Hermes queue, tray, wiring
focus_groups.py     task groups, Work-on-group, afternoon check and replan rules (no Qt; unit-tested)
ramble.py           Ramble → project: prompt, plan cleanup, apply to a project, draft, speech to text (no widgets)
ramble_dialog.py    the Ramble dialog: recording, transcription thread, preview
planning.py         quick-add parsing, recurrence, reminders, scheduling, calibrated estimates, backups
projects_view.py    Projects page and the task details dialog
review_view.py      Daily Review page
calendar_view.py    calendar views;  calendar_client.py  Google Calendar via the Hermes skill
hermes_client.py    runs `hermes chat --oneshot` and holds the prompts
pet_widget.py       the companion (orb + shared simulation);  pet_characters.py  the six pets and PET_SPECS
theme.py            colour themes, light/dark and stylesheet;  weather_widget.py  Open-Meteo
activity_watch.py   off-task nudge and idle detection;  sync_store.py  folder sync
web_server.py, web/ the web version;  push_notify.py  web push;  autostart.py  start at login
tests/              unit tests
```

## Tests

```powershell
$env:QT_QPA_PLATFORM="offscreen"; python -m unittest (Get-ChildItem tests\test_*.py | % { "tests." + $_.BaseName })
```

## Troubleshooting

- **Hermes doesn't answer**: run `hermes chat` in a terminal to check it works, and check the model picker
  in Hermes Chat.
- **Calendar is empty or says it can't load**: check the google-workspace skill in Hermes (its sign-in may
  have expired).
- **Weather says it can't reach the service**: it retries on its own (after 30 s, then less often, up to
  every 15 min). On the web page, click the weather to retry now.
