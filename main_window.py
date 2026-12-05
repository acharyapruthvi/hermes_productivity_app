"""Hermes Productivity Hub - main window (PyQt6), Apple-style design."""
import re
import json
import copy
import os
import sys
import uuid
from collections import deque
from datetime import date, datetime
from pathlib import Path

from PyQt6.QtCore import QDate, QEvent, QPointF, QRectF, QSize, QTime, Qt, QTimer, QVariantAnimation
from PyQt6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget,
    QStatusBar, QStyle, QStyledItemDelegate, QTimeEdit, QVBoxLayout, QWidget,
)

from hermes_client import (
    HermesJob, after_session_prompt, breakdown_prompt, plan_day_prompt,
)
from calendar_view import CalendarView
from calendar_client import BatchEventsJob, RangeJob, CreateEventJob, DeleteEventJob, CalendarJob, events_for_prompt, fmt_time
from weather_widget import WeatherWidget
import sync_store
import theme
from activity_watch import ActivityWatcher
from pet_widget import PetWidget
from review_view import ReviewPage
from projects_view import ProjectDialog, ProjectsPage, TaskDetailsDialog
from planning import (TEMPLATES, apply_template, backup_now, build_schedule, calibrated_minutes, next_due,
                      parse_quick_add, record_focus, reminder_due)
import focus_groups as fg
import activity_watch
import ramble
import research as rs
from research_host import RESEARCH_KINDS, ResearchMixin
from research_view import WeeklyReviewPage

CONFIG_DIR = Path.home() / ".hermes_productivity_hub"
DATA_FILE = CONFIG_DIR / "app_data.json"

# Chat messages that are about the user's own tasks ("make my todos", "add my abstract tasks to today");
# only these send Hermes the list of tasks that are off Today.
CHAT_ABOUT_TASKS = re.compile(r"\b(to-?dos?|today|tasks?|list|plan|project|work on|put back|bring back)\b", re.I)

POMODORO_WORK_DURATION_MINUTES = 25
POMODORO_BREAK_DURATION_MINUTES = 5

STYLE = theme.stylesheet()  # light by default; HermeProductivityApp follows the system

PAGES = ("today", "projects", "calendar", "chat", "review", "weekly")  # sidebar order; Ctrl+1..6
_RUNNING_JOBS = set()  # QThreads still working; see ProductivityMainWindow._keep
MINUTES_ROLE = Qt.ItemDataRole.UserRole + 1
PENDING_ROLE = Qt.ItemDataRole.UserRole + 2


# ---------------------------------------------------------------------------
# Small Apple-style building blocks
# ---------------------------------------------------------------------------
def card(title=None):
    """A rounded card; returns (frame, layout). Title is an optional headline."""
    frame = QFrame()
    frame.setObjectName("card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(20, 18, 20, 18)
    lay.setSpacing(12)
    if title:
        label = QLabel(title)
        label.setObjectName("title2")
        lay.addWidget(label)
    return frame, lay


def segmented(names, parent=None):
    """Segmented control -> (frame, {name: button}, group)."""
    frame = QFrame(parent)
    frame.setObjectName("segmented")
    row = QHBoxLayout(frame)
    row.setContentsMargins(2, 2, 2, 2)
    row.setSpacing(2)
    group = QButtonGroup(frame)
    group.setExclusive(True)
    buttons = {}
    for n in names:
        b = QPushButton(n)
        b.setCheckable(True)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        group.addButton(b)
        row.addWidget(b)
        buttons[n] = b
    return frame, buttons, group


def glass_supported():
    """Acrylic glass needs Windows 11 and a real screen (not the offscreen test platform).
    Set HERMES_NO_GLASS=1 to turn it off."""
    if sys.platform != "win32" or os.environ.get("HERMES_NO_GLASS"):
        return False
    if QApplication.instance() is None or QApplication.platformName() in ("offscreen", "minimal"):
        return False
    return sys.getwindowsversion().build >= 22000


def new_task(title, minutes=None, pending=False):
    return {"id": uuid.uuid4().hex[:8], "title": title.strip()[:120], "done": False,
            "minutes": minutes, "actual_minutes": 0, "actual_seconds": 0, "project_id": "", "pending": pending,
            "reminder_minutes": 15}


def _is_checked(v):
    return v == Qt.CheckState.Checked or v == 2 or getattr(v, "value", None) == 2


class Switch(QCheckBox):
    """iOS-style toggle switch with a label."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(160)
        self._anim.valueChanged.connect(self._set_pos)
        self.toggled.connect(self._animate)

    def _set_pos(self, v):
        self._pos = float(v)
        self.update()

    def _animate(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def setChecked(self, on):
        super().setChecked(on)
        self._pos = 1.0 if on else 0.0

    def sizeHint(self):
        fm = self.fontMetrics()
        return QSize(40 + 10 + fm.horizontalAdvance(self.text()) + 4, max(26, fm.height() + 6))

    def minimumSizeHint(self):
        return self.sizeHint()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        track = QRectF(0, (h - 24) / 2, 40, 24)
        off, on = theme.qc("fill_hover"), theme.qc("green")
        col = QColor(int(off.red() + (on.red() - off.red()) * self._pos),
                     int(off.green() + (on.green() - off.green()) * self._pos),
                     int(off.blue() + (on.blue() - off.blue()) * self._pos),
                     int(off.alpha() + (255 - off.alpha()) * self._pos))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(track, 12, 12)
        x = track.left() + 2 + self._pos * 16
        p.setBrush(QColor(0, 0, 0, 30))
        p.drawEllipse(QRectF(x, track.top() + 2.6, 20, 20))
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(x, track.top() + 2, 20, 20))
        p.setPen(theme.qc("text" if self.isEnabled() else "tertiary"))
        p.drawText(QRectF(50, 0, self.width() - 50, h), Qt.AlignmentFlag.AlignVCenter, self.text())


class ProgressLine(QWidget):
    """Thin rounded progress bar."""

    def __init__(self):
        super().__init__()
        self.frac, self.color = 0.0, "accent"
        self.setFixedHeight(6)

    def set_progress(self, frac, color="accent"):
        self.frac, self.color = max(0.0, min(1.0, frac)), color
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        r = QRectF(self.rect())
        p.setBrush(theme.qc("fill"))
        p.drawRoundedRect(r, 3, 3)
        if self.frac > 0:
            p.setBrush(theme.qc(self.color))
            p.drawRoundedRect(QRectF(r.left(), r.top(), max(6, r.width() * self.frac), r.height()), 3, 3)


class TaskDelegate(QStyledItemDelegate):
    """Draws tasks like Apple Reminders: round checkbox, title, separator."""
    ROW_H = 46

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), self.ROW_H + (16 if index.data(PENDING_ROLE) else 0))

    def circle(self, rect):
        return QRectF(rect.left() + 14, rect.top() + self.ROW_H / 2 - 10, 20, 20)

    def paint(self, p, opt, index):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(opt.rect)
        done = _is_checked(index.data(Qt.ItemDataRole.CheckStateRole))
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        hover = bool(opt.state & QStyle.StateFlag.State_MouseOver)
        if selected or hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qc("accent_soft") if selected else theme.qc("fill", 28))
            p.drawRoundedRect(r.adjusted(2, 1, -2, -1), 9, 9)
        c = self.circle(r)
        if done:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qc("accent"))
            p.drawEllipse(c)
            p.setPen(QPen(QColor("white"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            cc = c.center()
            p.drawPolyline([cc + QPointF(-4.5, 0.5), cc + QPointF(-1.2, 3.8), cc + QPointF(4.6, -3.2)])
        else:
            p.setPen(QPen(theme.qc("tertiary"), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c.adjusted(1, 1, -1, -1))

        x = c.right() + 14
        f = QFont(opt.font)
        f.setPixelSize(14)
        p.setFont(f)
        minutes = index.data(MINUTES_ROLE)
        right = r.right() - 14
        if minutes:
            cap = QFont(opt.font)
            cap.setPixelSize(12)
            p.setFont(cap)
            mt = f"{minutes} min"
            mw = p.fontMetrics().horizontalAdvance(mt) + 16
            pill = QRectF(right - mw, r.top() + self.ROW_H / 2 - 10, mw, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qc("fill"))
            p.drawRoundedRect(pill, 10, 10)
            p.setPen(theme.qc("secondary"))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, mt)
            right = pill.left() - 10
            p.setFont(f)
        p.setPen(theme.qc("tertiary" if done else "text"))
        text = p.fontMetrics().elidedText(index.data(Qt.ItemDataRole.DisplayRole) or "",
                                          Qt.TextElideMode.ElideRight, int(right - x))
        p.drawText(QRectF(x, r.top(), right - x, self.ROW_H), Qt.AlignmentFlag.AlignVCenter, text)
        if index.data(PENDING_ROLE):
            cap = QFont(opt.font)
            cap.setPixelSize(12)
            p.setFont(cap)
            p.setPen(theme.qc("accent"))
            p.drawText(QRectF(x, r.top() + self.ROW_H - 12, right - x, 18), Qt.AlignmentFlag.AlignVCenter,
                       "Hermes is breaking this into steps…")
        if not selected:
            p.setPen(QPen(theme.qc("grid"), 1))
            p.drawLine(int(x), int(r.bottom()), int(r.right() - 6), int(r.bottom()))
        p.restore()

    def editorEvent(self, event, model, option, index):
        t = event.type()
        if t in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
            if self.circle(QRectF(option.rect)).adjusted(-8, -8, 8, 8).contains(event.position()):
                if t == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                    self._toggle(model, index)
                return True
        if t == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Space:
            self._toggle(model, index)
            return True
        return False

    @staticmethod
    def _toggle(model, index):
        done = _is_checked(index.data(Qt.ItemDataRole.CheckStateRole))
        model.setData(index, (Qt.CheckState.Unchecked if done else Qt.CheckState.Checked).value,
                      Qt.ItemDataRole.CheckStateRole)


class ChatView(QScrollArea):
    """iMessage-style conversation."""

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("chatInner")
        self.v = QVBoxLayout(inner)
        self.v.setContentsMargins(4, 8, 8, 8)
        self.v.setSpacing(6)
        self.v.addStretch(1)
        self.placeholder = QLabel("Ask Hermes anything.\nFor example: “plan my mum's birthday” or "
                                  "“add gym tomorrow at 6pm”.")
        self.placeholder.setObjectName("muted")
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.v.addWidget(self.placeholder)
        self.v.addStretch(1)
        self._tail = self.v.itemAt(self.v.count() - 1)  # removed once messages arrive (they sit at the bottom)
        self.setWidget(inner)
        self.bubbles = []
        self._typing = None
        self.verticalScrollBar().rangeChanged.connect(
            lambda _a, b: self.verticalScrollBar().setValue(b))

    def _row(self, widget, mine):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if mine:
            row.addStretch(1)
            row.addWidget(widget)
        else:
            row.addWidget(widget)
            row.addStretch(1)
        self.v.addLayout(row)
        return row

    def _fit(self, b):
        """Size a bubble to its text, up to 72% of the view."""
        maxw = max(240, int(self.viewport().width() * 0.72))
        b.ensurePolished()
        fm = b.fontMetrics()
        natural = max((fm.horizontalAdvance(line) for line in b.text().split("\n")), default=0) + 30
        b.setFixedWidth(min(natural, maxw))

    def add(self, who, text):
        if self._tail is not None:
            self.v.removeItem(self._tail)
            self._tail = None
        self.placeholder.hide()
        self.set_typing(False)
        mine = who == "You"
        if not mine:
            name = QLabel("Hermes")
            name.setObjectName("caption")
            self._row(name, False)
        b = QLabel(text)
        b.setObjectName("bubbleMe" if mine else "bubbleThem")
        b.setWordWrap(True)
        b.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._fit(b)
        self._row(b, mine)
        self.bubbles.append(b)

    def set_typing(self, on):
        if on and self._typing is None:
            self._typing = QLabel("Hermes is typing…")
            self._typing.setObjectName("typing")
            self._typing_row = self._row(self._typing, False)
        elif not on and self._typing is not None:
            self._typing.deleteLater()
            self.v.removeItem(self._typing_row)
            self._typing = None

    def resizeEvent(self, e):
        super().resizeEvent(e)
        for b in self.bubbles:
            self._fit(b)


class Toast(QLabel):
    """Floating pill message at the bottom of the window (replaces the status bar)."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def show_message(self, text, ms=0):
        if not text:
            self.hide()
            return
        self.setText(text)
        self.adjustSize()
        self.reposition()
        self.raise_()
        self.show()
        self.timer.start(ms or 6000)

    def reposition(self):
        par = self.parentWidget()
        w = min(self.sizeHint().width(), par.width() - 80)
        self.resize(w, self.sizeHint().height())
        self.move((par.width() - w) // 2 + 110, par.height() - self.height() - 22)


class _StatusShim(QStatusBar):
    """Keeps the statusBar().showMessage(...) calls working, but shows a toast."""

    def __init__(self, toast, log):
        super().__init__()
        self.toast = toast
        self.log = log  # [(id, text)] so the web page can show the same messages

    def showMessage(self, text, timeout=0):  # noqa: N802 (Qt name)
        self.toast.show_message(text, timeout)
        if text:
            self.log.append((self.log[-1][0] + 1, text))
            del self.log[:-20]

    def clearMessage(self):  # noqa: N802
        self.toast.hide()


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------
class ProductivityMainWindow(ResearchMixin, QMainWindow):
    def __init__(self, auto_plan=True):
        super().__init__()
        if glass_supported():
            # Frosted acrylic behind the window (Windows 11). Must be set before the native window exists.
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            if not theme.GLASS:
                theme.GLASS = True
                QApplication.instance().setStyleSheet(theme.stylesheet())
        self.setWindowTitle("Hermes")
        self.resize(1200, 860)
        self.setMinimumSize(980, 700)

        self.data = self.load_data()
        self.apply_appearance(save=False)
        self.pomodoro_mode = "work"
        self.remaining = POMODORO_WORK_DURATION_MINUTES * 60
        self._session_secs = {}  # task id -> focus seconds this session not yet logged (see flush_focus)
        self._unbroken_secs = 0  # focus without a pause, reset or nudge (the lamp moth's glow)
        self._session_total = 0  # seconds counted in this focus session, across tasks
        self.pomo_timer = QTimer(self)
        self.pomo_timer.timeout.connect(self.tick)

        # Hermes jobs run one at a time (a local model is slow)
        self.queue = deque()
        self.current_job = None
        # Ramble -> project: shared by the dialog and the web page
        self.ramble_state = ramble.empty_state()
        draft = ramble.load_draft(self.data)  # a saved draft comes back after a restart
        self.ramble_state.update(transcript=draft["text"], project_id=draft["project_id"])
        if draft.get("plan"):  # the preview, its answers and versions come back too
            self.ramble_state.update({k: draft[k] for k in ramble.PREVIEW_KEYS if k in draft},
                                     status="ready", plan_text=draft["text"])
            if not self.ramble_state.get("rows"):
                self.ramble_state["rows"] = ramble.preview_rows(draft["plan"], draft.get("diff"))
        self._ramble_dlg = None

        self._snap = {}
        sync_store.stamp_changes(self.data, self._snap)
        self.sync_timer = QTimer(self)
        self.sync_timer.timeout.connect(lambda: self.data.get("sync_folder") and self.save_data())
        self.sync_timer.start(20000)
        self.init_ui()
        if self.data.get("sync_folder"):
            self.save_data()
        self.new_day_rollover()
        self.render_tasks()
        self.watcher = ActivityWatcher(
            self.data,
            is_working=lambda: self.pomo_timer.isActive() and self.pomodoro_mode == "work",
            open_task=lambda: next((t["title"] for t in self.data["tasks"] if not t.get("done")), ""),
            tasks_done=lambda: sum(1 for t in self.data["tasks"] if t.get("done")),
            parent=self)
        self.watcher.nudge.connect(self.show_nudge)
        if auto_plan and not self.data["tasks"]:
            QTimer.singleShot(600, self.plan_my_day)

    # ---------- storage ----------
    def load_data(self):
        try:
            d = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d.setdefault("tasks", [])
        d.setdefault("city", "New York")
        d.setdefault("day", "")
        d.setdefault("sessions", 0)
        d.setdefault("planned_day", "")
        d.setdefault("deleted", {})
        d.setdefault("sync_folder", "")
        d.setdefault("history", {})
        d.setdefault("review_hour", 18)
        d.setdefault("projects", [])
        d.setdefault("selected_project_id", "")
        d.setdefault("templates", {})
        d.setdefault("daily_plan", {})
        for t in d["tasks"]:  # upgrade tasks saved by older versions
            t.setdefault("id", uuid.uuid4().hex[:8])
            t.setdefault("minutes", None)
            t.setdefault("actual_minutes", 0)
            t.setdefault("project_id", "")
            t["pending"] = False
        return rs.migrate(fg.migrate(d))  # project titles, task groups, settings; papers, runs, deadlines

    def write_local(self):
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            DATA_FILE.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except OSError as e:
            self.statusBar().showMessage(f"Could not save: {e}", 5000)

    def export_backup_dialog(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export Backup", "hermes_backup.json", "JSON Files (*.json)")
        if path:
            sync_store.export_backup(self.data, path)
            self.statusBar().showMessage(f"Backup exported to {Path(path).name}", 6000)

    def import_backup_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Backup", "", "JSON Files (*.json)")
        if path:
            try:
                self.data = rs.migrate(fg.migrate(sync_store.import_backup(path)))
                self.save_data()
                self.render_tasks()
                if hasattr(self, "projects_page"):
                    self.projects_page.refresh()
                self.statusBar().showMessage("Backup imported successfully", 6000)
            except Exception as e:
                QMessageBox.critical(self, "Import Error", f"Could not import backup: {e}")

    def save_data(self, stamp=True):
        if not hasattr(self, "_snap"):
            self._snap = {}
        rs.sync_papers(self.data)  # a reading task that was timed or finished moves its paper along
        if stamp:
            sync_store.stamp_changes(self.data, self._snap)
        self.write_local()
        folder = self.data.get("sync_folder")
        if not folder:
            return
        try:
            changed = sync_store.sync(self.data, folder)
        except Exception as e:  # noqa
            self.statusBar().showMessage(f"Sync problem: {str(e)[:80]}", 6000)
            return
        if changed:
            self._snap = {}
            sync_store.stamp_changes(self.data, self._snap)
            self.write_local()
            if hasattr(self, "tasks_list"):
                self.render_tasks()
                self.statusBar().showMessage("To-do list updated from your other computer", 4000)

    def set_sync_folder(self):
        start = self.data.get("sync_folder") or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self, "Pick a folder that syncs between your computers (iCloud Drive, OneDrive, Dropbox...)", start)
        if folder:
            self.data["sync_folder"] = folder
            self.save_data()
            self.update_sync_button()
            self.statusBar().showMessage("Sync turned on", 4000)

    def stop_sync(self):
        self.data["sync_folder"] = ""
        self.write_local()
        self.update_sync_button()

    def update_sync_button(self):
        folder = self.data.get("sync_folder")
        self.sync_btn.setText("  Sync on" if folder else "  Sync off")
        self.sync_btn.setToolTip(folder or "Keep your to-do list the same on all your computers")

    def new_day_rollover(self):
        """On a new day: finished tasks are dropped, unfinished ones carry over."""
        today = date.today().isoformat()
        if self.data["day"] != today:
            if self.data["day"]:  # keep a record of the day that just ended for the Review page
                rec = self.day_record(self.data["day"])
                for t in self.data["tasks"]:
                    if t["done"] and t["title"] not in rec["done"]:
                        rec["done"].append(t["title"])
                rec["left"] = [t["title"] for t in self.data["tasks"] if not t["done"]]
                rec["sessions"] = max(rec.get("sessions", 0), self.data.get("sessions", 0))
                for old in sorted(self.data["history"])[:-90]:  # keep about three months
                    del self.data["history"][old]
            self.data["tasks"] = [t for t in self.data["tasks"] if not t["done"]]
            self.data["day"] = today
            self.data["sessions"] = 0
            self.save_data()

    def day_record(self, day=None):
        """History entry for a day (default today): sessions, focus minutes, finished tasks, review."""
        day = day or date.today().isoformat()
        rec = self.data.setdefault("history", {}).setdefault(day, {})
        rec.setdefault("done", [])
        rec.setdefault("sessions", 0)
        rec.setdefault("focus_minutes", 0)
        return rec

    def note_task_done(self, title, done=True):
        rec = self.day_record()
        if done and title not in rec["done"]:
            rec["done"].append(title)
        elif not done and title in rec["done"]:
            rec["done"].remove(title)

    # ---------- projects and task details ----------
    def current_project(self):
        pid = self.data.get("selected_project_id", "")
        return next((p for p in self.data.get("projects", []) if p["id"] == pid), None)

    def create_project(self, title, description=""):
        project = {"id": uuid.uuid4().hex[:8], "title": title.strip(),
                   "description": description.strip(), "groups": [], "papers": [], "runs": [],
                   # the weekly review counts a new project as active, not "quiet for 2+ weeks"
                   "created": date.today().isoformat()}
        self.data["projects"].append(project)
        self.save_data()
        if hasattr(self, "projects_page"):
            self.projects_page.refresh()
        return project

    def select_project(self, project_id):
        self.data["selected_project_id"] = project_id
        self.write_local()
        if hasattr(self, "projects_page"):
            self.projects_page.refresh_tasks()

    def add_project_dialog(self):
        dlg = ProjectDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            project = self.create_project(*dlg.values())
            self.select_project(project["id"])
            self.projects_page.refresh()

    def edit_project_dialog(self):
        project = self.current_project()
        if not project:
            return
        dlg = ProjectDialog(self, project)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            project["title"], project["description"] = dlg.values()
            self.save_data()
            self.projects_page.refresh()

    def add_project_task(self):
        task = new_task("New research task", 25)
        task["project_id"] = self.data.get("selected_project_id", "")
        dlg = TaskDetailsDialog(self, task, self.data["projects"])
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.data["tasks"].append(dlg.apply(task))
            self.save_data()
            self.render_tasks()
            self.projects_page.refresh()

    def edit_task(self, task_id=None):
        task = self.find_task(task_id or self.current_task_id())
        if not task:
            return
        dlg = TaskDetailsDialog(self, task, self.data["projects"])
        if dlg.exec() == QDialog.DialogCode.Accepted:
            dlg.apply(task)
            self.save_data()
            self.render_tasks()
            self.projects_page.refresh()

    def schedule_project_tasks(self, project_id, day=None):
        """Schedule today: put the project's open tasks on Today (undoing Clear Today for
        them) and time-block them into the rest of the day."""
        if not fg.find_project(self.data, project_id):
            self.statusBar().showMessage("Choose a project first", 3000)
            return None
        day = day or date.today()
        result = build_schedule(self.data["tasks"], getattr(self, "calendar_events", []),
                                day=day, project_id=project_id,
                                not_before=datetime.now() if day == date.today() else None)
        tasks = {task["id"]: task for task in self.data["tasks"]}
        for block in result["blocks"]:
            tasks[block["task_id"]]["scheduled_start"] = block["start"]
        moved = [t for t in self.data["tasks"] if not t.get("done") and t.get("project_id") == project_id]
        ids = {t["id"] for t in moved}
        for t in moved:
            t.pop("off_today", None)
        aside = self.data.get("today_aside")
        if isinstance(aside, dict) and aside.get("ids"):
            aside["ids"] = [i for i in aside["ids"] if i not in ids]
        self.data["daily_plan"][day.isoformat()] = result
        self.save_data()
        if hasattr(self, "projects_page"):
            self.projects_page.refresh_tasks()
        if day == date.today() and moved and hasattr(self, "tasks_list"):
            self.render_tasks()
            self.show_page("today")
        n = len(moved)
        self.statusBar().showMessage(f"{n} task{'s' if n != 1 else ''} on Today. {result['message']}", 8000)
        return result

    # ---------- Ramble -> project (dialog, web page and Hermes share self.ramble_state) ----------
    def open_ramble(self):
        from ramble_dialog import RambleDialog
        if self._ramble_dlg is None:
            self._ramble_dlg = RambleDialog(self)
        else:
            self._ramble_dlg.fill_targets()
            self._ramble_dlg.sync()
        self._ramble_dlg.show()
        self._ramble_dlg.raise_()
        self._ramble_dlg.activateWindow()
        return self._ramble_dlg

    def ramble_set(self, status, **changes):
        st = self.ramble_state
        st["status"] = status
        if status != "failed":
            st["error"] = ""
        if status != "transcribing":
            st.pop("note", None)
        st.update(changes)
        if self._ramble_dlg is not None:
            self._ramble_dlg.sync()

    def ramble_text_changed(self, text, project_id="", from_web=False):
        """Keep the draft: in the shared state and in app_data.json (survives a restart)."""
        st = self.ramble_state
        st["transcript"], st["project_id"] = text or "", project_id or ""
        if from_web:
            st["rev"] = st.get("rev", 0) + 1  # the dialog picks up text typed on the web page
        self._ramble_persist()
        if from_web and self._ramble_dlg is not None:
            self._ramble_dlg.sync()

    def _ramble_persist(self, text=None):
        """Write the draft (and, while a preview is open, its plan, answers and versions)."""
        st = self.ramble_state
        preview = st if st.get("plan") and st.get("status") in ("ready", "updating") else None
        ramble.save_draft(self.data, st.get("transcript", "") if text is None else text,
                          st.get("project_id", ""), preview)
        self.write_local()

    def ramble_model(self):
        return str(fg.settings(self.data).get("ramble_model") or ramble.DEFAULT_MODEL)

    def ramble_transcribe(self, audio):
        """Transcribe recorded audio in a QThread, then append the text to the draft."""
        from ramble_dialog import TranscribeJob
        job = self._keep(TranscribeJob(audio, self.ramble_model(), self))
        self.ramble_set("transcribing", note="Transcribing…")
        job.status.connect(lambda s: self.ramble_set("transcribing", note=s))
        job.done.connect(self.ramble_append)
        job.failed.connect(lambda m: self.ramble_set("failed", error=m))
        job.start()
        return job

    def ramble_append(self, text):
        text = (text or "").strip()
        st = self.ramble_state
        if text:
            cur = (st.get("transcript") or "").rstrip()
            self.ramble_text_changed(cur + ("\n" if cur else "") + text, st.get("project_id", ""), from_web=True)
        else:
            self.statusBar().showMessage("Didn't catch any words that time", 4000)
        self.ramble_set("idle")

    def ramble_plan(self, text, project_id=""):
        text = (text or "").strip()
        if not text:
            raise ValueError("Say or type something about the project first")
        if self.ramble_state["status"] == "thinking":
            raise ValueError("Hermes is already working on your ramble")
        if project_id and not fg.find_project(self.data, project_id):
            project_id = ""
        self.ramble_text_changed(text, project_id)
        titles = [p.get("title", "") for p in self.data.get("projects", [])]
        self.ramble_set("thinking", plan=None, plan_text=text)
        self.statusBar().showMessage("Hermes is turning your ramble into a plan…", 4000)
        self.enqueue("ramble", ramble.ramble_prompt(text, titles), {"text": text, "project_id": project_id})

    def ramble_ready(self, data, ctx):
        ctx = ctx or {}
        plan = ramble.clean_plan(data)
        if not plan["groups"]:
            self.on_job_failed("ramble", "Hermes didn't find any tasks in that", ctx)
            return
        self.ramble_set("ready", plan=plan, project_id=ctx.get("project_id", ""), plan_text=ctx.get("text", ""),
                        answers={}, refine_note="", qa=[], unticked=[], versions=[], diff={}, change_summary="",
                        update_error="", rows=ramble.preview_rows(plan))
        self._ramble_persist()
        dlg = self._ramble_dlg
        if dlg is None or not dlg.isVisible():  # closed while Hermes worked: reopen on the preview
            self.open_ramble()
            self.statusBar().showMessage("Your ramble is ready to check", 6000)
        self.notify("Ramble → project", "Hermes made a plan from your ramble. Check it, then Create.",
                    tag="hermes-ramble")

    def ramble_back(self):
        """Back to the text. The preview (and its answers) is dropped; the ramble text stays."""
        st = self.ramble_state
        text = st.get("plan_text") or st.get("transcript", "")
        fresh = ramble.empty_state()
        self.ramble_set("idle", **{k: fresh[k] for k in ramble.PREVIEW_KEYS}, update_error="")
        self._ramble_persist(text)

    def _ramble_all_answers(self, current=None):
        """Every answer given so far: earlier rounds' Q/A plus what is typed now (by question)."""
        st = self.ramble_state
        out = {q: a for q, a in st.get("qa", []) if str(a).strip()}
        cur = st.get("answers") if current is None else current
        questions = (st.get("plan") or {}).get("questions", [])
        out.update(ramble.answer_map(questions, cur or {}))
        return out

    def ramble_create(self, plan, project_id="", answers=None):
        """Save the ticked tasks of the (edited) plan. Clears the draft.

        The project notes get the transcript plus every answered Q/A pair; only questions still
        unanswered become open_questions."""
        if not ramble.clean_plan(plan)["groups"]:
            raise ValueError("Tick at least one task")
        st = self.ramble_state
        text = st.get("plan_text") or st.get("transcript", "")
        if isinstance(plan, dict) and not plan.get("questions") and (st.get("plan") or {}).get("questions"):
            plan = dict(plan, questions=st["plan"]["questions"])
        res = ramble.apply_plan(self.data, plan, text, project_id or None,
                                answers=self._ramble_all_answers(answers))
        ramble.clear_draft(self.data)
        rev = st.get("rev", 0) + 1
        self.ramble_state = dict(ramble.empty_state(), rev=rev)
        self.save_data()
        self.render_tasks()
        self.select_project(res["project"]["id"])
        if hasattr(self, "projects_page"):
            self.projects_page.refresh()
        self.show_page("projects")
        if self._ramble_dlg is not None:
            self._ramble_dlg.sync()
            self._ramble_dlg.hide()
        extra = f", skipped {res['skipped']} already there" if res["skipped"] else ""
        self.statusBar().showMessage(
            f"{'Created' if res['new_project'] else 'Updated'} {res['project']['title']}: "
            f"{res['added']} task{'s' if res['added'] != 1 else ''}{extra}", 6000)
        return res

    def ramble_update(self, answers, note, edited, title=None):
        """"Update tasks": send the answers, the note and the hand edits to Hermes (one queued job).

        answers: {question: answer} (a list in question order also works); blank = skipped.
        edited: the preview rows [{group, title, minutes, priority, ticked, src}] (or a plan dict).
        The preview stays up meanwhile ("updating") and everything typed is saved in the draft."""
        st = self.ramble_state
        if st.get("status") == "updating":
            raise ValueError("Hermes is already updating the tasks")
        if not isinstance(st.get("plan"), dict):
            raise ValueError("There's no plan to update")
        questions = st["plan"].get("questions", [])
        answers = ramble.answer_map(questions, answers if isinstance(answers, (dict, list, tuple)) else {})
        note = str(note or "").strip()
        if not answers and not note:
            raise ValueError("Answer a question or write a note first")
        if isinstance(edited, list):
            rows = copy.deepcopy(edited)
            plan, hand = ramble.edits_from_rows(st["plan"], rows)
        elif isinstance(edited, dict):
            plan, hand = copy.deepcopy(edited), {"unticked": [], "renamed": [], "changed": []}
            rows = ramble.preview_rows(plan)
        else:
            raise ValueError("There's no plan to update")
        if not plan.get("groups"):
            raise ValueError("Keep at least one ticked task in the plan")
        plan["questions"] = list(plan.get("questions") or questions)
        if title and str(title).strip():
            plan["title"] = str(title).strip()[:100]
        unticked = list(dict.fromkeys(st.get("unticked", []) + hand["unticked"]))
        edits = dict(hand, note=note, unticked=unticked)
        previous_text = st.get("plan_text") or st.get("transcript", "")
        # keep what was typed (and the edited rows) visible and saved while Hermes works
        self.ramble_set("updating", answers=answers, refine_note=note, rows=rows, update_error="", error="")
        # the version "Undo update" returns to: this plan, as edited, with these answers
        snapshot = {k: copy.deepcopy(st.get(k)) for k in ramble.PREVIEW_KEYS if k != "versions"}
        snapshot["plan_text"] = previous_text
        self._ramble_persist()
        prompt = ramble.update_plan_prompt(previous_text, plan, self._ramble_all_answers(answers), edits)
        text = previous_text + ("\n\nFollow-up note:\n" + note if note else "")
        ctx = {"previous": snapshot, "edited_plan": plan, "edits": edits, "answers": answers,
               "note": note, "text": text.strip(), "project_id": st.get("project_id", "")}
        self.enqueue("ramble_update", prompt, ctx)
        return True

    def ramble_save_answers(self, answers, note):
        """Keep typed answers and the note (debounced from the dialog and the web page)."""
        st = self.ramble_state
        if st.get("status") != "ready" or not isinstance(st.get("plan"), dict):
            return False
        questions = st["plan"].get("questions", [])
        st["answers"] = ramble.answer_map(questions, answers if isinstance(answers, (dict, list)) else {})
        st["refine_note"] = str(note or "")[:2000]
        self._ramble_persist()
        return True

    def ramble_update_ready(self, data, ctx):
        st = self.ramble_state
        answers = ctx["answers"]
        qa = [list(p) for p in st.get("qa", [])] + [[q, a] for q, a in answers.items()]
        answered = [q for q, _ in qa]
        plan = ramble.respect_edits(ramble.clean_plan(data), ctx["edits"], answered)
        if not plan["groups"]:
            raise ValueError("Hermes returned no tasks")
        diff = ramble.diff_plans(ctx["edited_plan"], plan)
        summary = ramble.summarize_diff(diff)
        versions = copy.deepcopy(st.get("versions", [])) + [ctx["previous"]]
        self.ramble_set("ready", plan=plan, plan_text=ctx["text"], transcript=ctx["text"],
                        answers={}, refine_note="", qa=qa, unticked=ctx["edits"]["unticked"], versions=versions,
                        diff=diff, change_summary=summary, rows=ramble.preview_rows(plan, diff),
                        update_error="", error="", rev=st.get("rev", 0) + 1)
        self._ramble_persist()
        if self._ramble_dlg:
            self._ramble_dlg.note.setText(summary)

    def ramble_update_failed(self, msg):
        """Keep the current version and everything typed; just show the problem."""
        st = self.ramble_state
        if st.get("status") == "updating":
            self.ramble_set("ready", update_error=msg[:200])
            self._ramble_persist()

    def ramble_undo_update(self):
        """Go back one version (any number of times). Already-created tasks are not affected."""
        st = self.ramble_state
        versions = st.get("versions", [])
        if st.get("status") == "updating":
            raise ValueError("Wait for Hermes to finish updating")
        if not versions:
            return False
        previous = copy.deepcopy(versions[-1])
        text = previous.pop("plan_text", st.get("plan_text", ""))
        self.ramble_set("ready", **previous, versions=copy.deepcopy(versions[:-1]),
                        plan_text=text, transcript=text, update_error="", error="", rev=st.get("rev", 0) + 1)
        self._ramble_persist()
        if self._ramble_dlg:
            self._ramble_dlg.note.setText("Update undone.")
        return True

    def generate_project_tasks(self, project_id):
        """AI suggest: Hermes proposes tasks for the project, sorted into groups."""
        project = fg.find_project(self.data, project_id)
        if not project:
            self.statusBar().showMessage("Choose a project first", 3000)
            return
        from hermes_client import project_tasks_prompt
        prompt = project_tasks_prompt(project.get("title", ""), project.get("description", ""),
                                      [g["title"] for g in project.get("groups", [])])
        self.statusBar().showMessage("Asking Hermes for tasks…", 4000)
        # through the job queue, so the thread is kept alive and runs after other Hermes work
        self.enqueue("project_tasks", prompt, project_id)

    def apply_project_suggestions(self, data, project_id):
        project = fg.find_project(self.data, project_id)
        groups = fg.ai_groups(data)
        if not project or not groups:
            self.statusBar().showMessage("Hermes couldn't suggest any tasks", 5000)
            return
        have = {t["title"].casefold() for t in self.data["tasks"] if t.get("project_id") == project_id}
        added, large = 0, []
        for g in groups:
            group = None
            if g["title"]:
                group = fg.find_group_by_title(project, g["title"]) or fg.add_group(project, g["title"])
            for item in g["tasks"]:
                if item["title"].casefold() in have:
                    continue
                t = new_task(item["title"], item["minutes"])
                t.update(project_id=project_id, group_id=group["id"] if group else "")
                self.data["tasks"].append(t)
                have.add(item["title"].casefold())
                added += 1
            if group and len(fg.open_tasks_in_group(self.data, project_id, group["id"])) > 8:
                large.append(group["title"])
        self.save_data()
        self.render_tasks()
        self.projects_page.refresh()
        msg = f"Added {added} suggested task(s) in {len(groups)} group(s)"
        if large:
            msg += f". Large group — split it? ({', '.join(large)})"
        self.statusBar().showMessage(msg, 8000)

    def create_backup(self):
        """Write a timestamped copy of all data next to app_data.json (keeps the last 10)."""
        return backup_now(self.data, DATA_FILE)

    # ---------- project deletion (shared by the desktop and web actions) ----------
    def delete_project(self, project_id, keep_tasks=True):
        """Delete through the shared rule, retaining one in-memory Undo snapshot."""
        project = fg.find_project(self.data, project_id)
        if not project:
            raise ValueError("That project no longer exists")
        self.create_backup()
        affected_ids = {t["id"] for t in self.data.get("tasks", [])
                        if t.get("project_id") == project_id}
        selected_task = self.current_task_id()
        runtime = {
            "task_id": selected_task,
            "timer_active": self.pomo_timer.isActive(),
            "remaining": self.remaining,
            "replan": copy.deepcopy(getattr(self, "_replan_plan", None)),
            "offer": getattr(self, "_offer", False),
            "offer_text": getattr(self, "_offer_text", ""),
            "offer_actions": getattr(self, "_offer_actions", []),
        }
        original_tasks = copy.deepcopy(self.data.get("tasks", []))
        original_projects = copy.deepcopy(self.data.get("projects", []))
        # Establish a baseline so saving a deletion does not stamp unrelated legacy rows.
        if not hasattr(self, "_snap"):
            self._snap = {}
        project_snapshot = self._snap.setdefault("__projects__", {})
        for task in original_tasks:
            self._snap.setdefault(task["id"], {k: copy.deepcopy(v) for k, v in task.items()
                                               if k not in ("updated", "pending")})
        for item in original_projects:
            project_snapshot.setdefault(item["id"], {k: copy.deepcopy(v) for k, v in item.items()
                                                      if k != "updated"})
        undo = fg.delete_project(self.data, project_id, delete_tasks=not keep_tasks)
        undo["runtime"] = runtime
        undo["original_records"] = {
            "tasks": [(t["id"], {k: copy.deepcopy(v) for k, v in t.items() if k not in ("updated", "pending")},
                       "updated" in t, t.get("updated")) for t in original_tasks],
            "projects": [(p["id"], {k: copy.deepcopy(v) for k, v in p.items() if k != "updated"},
                          "updated" in p, p.get("updated")) for p in original_projects],
        }
        self._deleted_project_undo = undo

        if selected_task in affected_ids:
            self.pomo_timer.stop()
            self.tasks_list.setCurrentRow(-1)
        plan = getattr(self, "_replan_plan", None)
        if isinstance(plan, dict):
            for key in ("keep", "defer"):
                if isinstance(plan.get(key), list):
                    plan[key] = [task_id for task_id in plan[key] if task_id not in affected_ids]
        self._offer = False
        self._offer_actions = []
        self.save_data()
        self.projects_page.refresh()
        self.render_tasks()
        self.update_group_banner()
        what = "tasks kept" if keep_tasks else f"{len(affected_ids)} task(s) deleted"
        self._show_undo_toast(f"Deleted {project.get('title', 'project')} — {what}")
        return {"project": copy.deepcopy(project), "task_count": len(affected_ids),
                "kept_tasks": keep_tasks}

    UNDO_TOAST_MS = 15000

    def _show_undo_toast(self, text, undo=None):
        """Status-bar toast with an Undo button. The undo data lives only until it expires.

        undo: what the button does (default: undo the last project deletion)."""
        # (bound methods are new objects on each access, so compare with ==, not "is")
        if undo != self.undo_move_off_today:
            self._clear_undo = None
        if undo is None:
            undo = self.undo_delete_project
        if undo != self.undo_delete_project:
            self._deleted_project_undo = None   # only the latest action can be undone
        self._undo_action = undo
        if not hasattr(self, "_undo_toast"):
            box = QWidget()
            row = QHBoxLayout(box)
            row.setContentsMargins(0, 0, 0, 0)
            self._undo_toast_label = QLabel("")
            self._undo_toast_button = QPushButton("Undo")
            self._undo_toast_button.clicked.connect(self._undo_toast_clicked)
            row.addWidget(self._undo_toast_label)
            row.addWidget(self._undo_toast_button)
            self.statusBar().addPermanentWidget(box)
            self._undo_toast = box
            self._undo_timer = QTimer(self)
            self._undo_timer.setSingleShot(True)
            self._undo_timer.timeout.connect(self._expire_undo)
        self._undo_toast_label.setText(text)
        self._undo_toast.show()
        self._undo_timer.start(self.UNDO_TOAST_MS)

    def _undo_toast_clicked(self):
        action = getattr(self, "_undo_action", self.undo_delete_project)
        try:
            result = action()
            if isinstance(result, dict) and "project" in result:
                self.statusBar().showMessage(f"Restored {result['project'].get('title', 'project')}", 5000)
            else:
                self.statusBar().showMessage("Your Today list is back", 5000)
        except ValueError as e:
            self.statusBar().showMessage(str(e), 5000)

    def _hide_undo_toast(self):
        if hasattr(self, "_undo_toast"):
            self._undo_timer.stop()
            self._undo_toast.hide()

    def _expire_undo(self):
        """Toast expired: forget the in-memory undo data (the backup file remains)."""
        self._deleted_project_undo = None
        self._clear_undo = None
        self._hide_undo_toast()

    def undo_delete_project(self):
        """Restore the last deleted project, its references, tombstones and timer state."""
        undo = getattr(self, "_deleted_project_undo", None)
        if not undo:
            raise ValueError("There is no deleted project to undo")
        project = undo["project"]
        project_id = project["id"]
        projects = self.data.setdefault("projects", [])
        if not any(p.get("id") == project_id for p in projects):
            projects.insert(min(undo["project_index"], len(projects)), copy.deepcopy(project))

        tasks = self.data.setdefault("tasks", [])
        restored = {t["id"]: copy.deepcopy(t) for t in undo["tasks"]}
        tasks[:] = [copy.deepcopy(restored.get(t.get("id"), t)) for t in tasks]
        present = {t.get("id") for t in tasks}
        for index, task in sorted(zip(undo["task_indexes"], undo["tasks"]), key=lambda pair: pair[0]):
            if task["id"] not in present:
                tasks.insert(min(index, len(tasks)), copy.deepcopy(task))
                present.add(task["id"])

        for key, value in undo.get("references", {}).items():
            self.data[key] = copy.deepcopy(value)

        # Deletion may have stamped legacy records that were otherwise untouched.
        # Put those sync fields back only when the record itself is still unchanged.
        for kind in ("tasks", "projects"):
            for record_id, original_core, had_updated, original_updated in undo.get("original_records", {}).get(kind, []):
                for record in self.data.get(kind, []):
                    excluded = ("updated", "pending") if kind == "tasks" else ("updated",)
                    core = {k: v for k, v in record.items() if k not in excluded}
                    if record.get("id") == record_id and core == original_core:
                        if had_updated:
                            record["updated"] = original_updated
                        else:
                            record.pop("updated", None)
                        break
        sync_store.clear_tombstone(self.data, "projects", project_id)
        for task_id in undo.get("deleted_task_ids", []):
            sync_store.clear_tombstone(self.data, "tasks", task_id)

        runtime = undo.get("runtime", {})
        self._replan_plan = copy.deepcopy(runtime.get("replan"))
        self._offer = runtime.get("offer", False)
        self._offer_text = runtime.get("offer_text", "")
        self._offer_actions = runtime.get("offer_actions", [])
        self.remaining = runtime.get("remaining", self.remaining)
        self.pomo_timer.stop()
        self._deleted_project_undo = None
        if hasattr(self, "_undo_toast"):
            self._undo_timer.stop()
            self._undo_toast.hide()
        self.save_data(stamp=False)
        self.projects_page.refresh()
        self.render_tasks()
        self.tasks_list.setCurrentRow(-1)
        task_id = runtime.get("task_id")
        if task_id:
            for row in range(self.tasks_list.count()):
                if self.tasks_list.item(row).data(Qt.ItemDataRole.UserRole) == task_id:
                    self.tasks_list.setCurrentRow(row)
                    break
        if runtime.get("timer_active"):
            self.pomo_timer.start(1000)
        self.update_group_banner()
        return {"project": copy.deepcopy(project)}

    # ---------- work on group ----------
    def active_group(self):
        """data["active_group"] if it still points at a real group, else None (and clears it)."""
        ag = self.data.get("active_group")
        if not ag:
            return None
        if not fg.resolve_group(fg.find_project(self.data, ag.get("project_id")), ag.get("group_id")):
            self.data["active_group"] = None
            return None
        return ag

    def fill_group_picker(self, menu):
        menu.clear()
        groups = fg.group_summaries(self.data)
        if not groups:
            none = menu.addAction("No project groups with open tasks")
            none.setEnabled(False)
        for s in groups:
            menu.addAction(fg.summary_text(s), lambda p=s["project_id"], g=s["group_id"]: self.start_group(p, g))
        if self.active_group():
            menu.addSeparator()
            menu.addAction("Exit group", self.exit_group)

    def start_group(self, project_id, group_id):
        group_id = group_id or ""
        project = fg.find_project(self.data, project_id)
        group = fg.resolve_group(project, group_id)
        if not group:
            self.statusBar().showMessage("That group no longer exists", 4000)
            return
        if not fg.open_tasks_in_group(self.data, project_id, group_id):
            self.statusBar().showMessage(f"{group['title']} has no open tasks", 4000)
            return
        self.data.pop("today_aside", None)  # working on a group brings set-aside tasks back
        for t in fg.open_tasks_in_group(self.data, project_id, group_id):
            t.pop("off_today", None)        # ...and that group's cleared tasks
        now =datetime.now().replace(microsecond=0).isoformat()
        self.data["active_group"] = {"project_id": project_id, "group_id": group_id, "started": now}
        self.data["group_last_worked"][fg.group_key(project_id, group_id)] = now
        self._offer = False
        self.save_data()
        if not self.isVisible():
            self.show_from_tray()
        self.show_page("today")
        self.render_tasks()
        self.select_next_in_group(start_timer=True)

    def exit_group(self):
        self.data["active_group"] = None
        self._offer = False
        self.save_data()
        self.render_tasks()

    # ---------- Clear Today: set the list aside for one-off work (nothing is deleted) ----------
    def aside_ids(self):
        """Ids of tasks set aside today (an old or missing entry means none)."""
        a = self.data.get("today_aside")
        if not isinstance(a, dict) or a.get("day") != date.today().isoformat():
            return set()
        return set(a.get("ids") or [])

    def clear_today(self):
        """Hide every task now on Today, leave any group, and start from an empty list.
        The tasks stay in their projects and groups; bring_back_today() shows them again."""
        ids = [t["id"] for t in self.data["tasks"] if self.on_today(t)]
        if not ids:
            self.statusBar().showMessage("Today is already empty", 3000)
            return
        self.data["today_aside"] = {"day": date.today().isoformat(), "ids": ids}
        self.data["active_group"] = None
        self._offer = False
        self.tasks_list.setCurrentRow(-1)
        self.save_data()
        self.render_tasks()
        self.statusBar().showMessage(f"Set {len(ids)} task{'s' if len(ids) != 1 else ''} aside. "
                                     "Add what you're working on, or press Bring back.", 6000)

    def bring_back_today(self):
        if self.data.pop("today_aside", None) is not None:
            self.save_data()
            self.render_tasks()
            self.statusBar().showMessage("Your tasks are back", 3000)

    # ---------- Clear Today for good: move tasks off Today (they stay in projects / Cleared tasks) ----------
    @staticmethod
    def on_today(task):
        return not task.get("off_today")

    def cleared_tasks(self):
        """Tasks moved off Today (open first). Projectless ones live only here."""
        return sorted((t for t in self.data["tasks"] if t.get("off_today")), key=lambda t: bool(t.get("done")))

    def move_off_today(self):
        """Move every task now on Today (set-aside ones included) off Today, until put back.
        Nothing is deleted; an Undo toast restores the list exactly."""
        ids = [t["id"] for t in self.data["tasks"] if self.on_today(t)]
        if not ids:
            self.statusBar().showMessage("Today is already empty", 3000)
            return 0
        self._clear_undo = {"ids": ids, "today_aside": copy.deepcopy(self.data.get("today_aside")),
                            "active_group": copy.deepcopy(self.data.get("active_group"))}
        for t in self.data["tasks"]:
            if t["id"] in ids:
                t["off_today"] = True
        self.data.pop("today_aside", None)
        self.data["active_group"] = None
        self._offer = False
        self.tasks_list.setCurrentRow(-1)
        self.save_data()
        self.render_tasks()
        self._show_undo_toast(f"Cleared {len(ids)} task{'s' if len(ids) != 1 else ''} off Today", self.undo_move_off_today)
        return len(ids)

    def undo_move_off_today(self):
        undo = getattr(self, "_clear_undo", None)
        if not undo:
            raise ValueError("There is nothing to undo")
        ids = set(undo["ids"])
        for t in self.data["tasks"]:
            if t["id"] in ids:
                t.pop("off_today", None)
        if undo.get("today_aside"):
            self.data["today_aside"] = undo["today_aside"]
        if undo.get("active_group"):
            self.data["active_group"] = undo["active_group"]
        self._clear_undo = None
        self._hide_undo_toast()
        self.save_data()
        self.render_tasks()
        return len(ids)

    def put_back_on_today(self, ids):
        ids = set(ids or [])
        n = 0
        for t in self.data["tasks"]:
            if t["id"] in ids and t.get("off_today"):
                t.pop("off_today")
                n += 1
        if n:
            self.save_data()
            self.render_tasks()
            if hasattr(self, "projects_page"):
                self.projects_page.refresh()
        return n

    def put_titles_back_on_today(self, titles):
        """Hermes Chat names tasks the user already has; show the open ones that are off Today
        (cleared or set aside) on Today again. Matches titles loosely (case, small wording
        differences). Returns the tasks moved; the caller saves."""
        from difflib import SequenceMatcher
        hidden = self.aside_ids()
        waiting = [t for t in self.data["tasks"]
                   if not t["done"] and (not self.on_today(t) or t["id"] in hidden)]
        moved = []
        for title in titles:
            key = str(title).strip().lower()
            if not key or not waiting:
                continue
            best = max(waiting, key=lambda t: SequenceMatcher(None, key, t["title"].lower()).ratio())
            if SequenceMatcher(None, key, best["title"].lower()).ratio() < 0.85:
                continue
            best.pop("off_today", None)
            if best["id"] in hidden:
                ids = [i for i in self.data["today_aside"].get("ids", []) if i != best["id"]]
                self.data["today_aside"]["ids"] = ids
                hidden.discard(best["id"])
            waiting.remove(best)
            moved.append(best)
        return moved

    def cleared_tasks_dialog(self):
        """Tick tasks to put back on Today; this is also the home of cleared projectless tasks."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Cleared tasks")
        dlg.setMinimumSize(440, 360)
        lay = QVBoxLayout(dlg)
        tasks = self.cleared_tasks()
        lay.addWidget(QLabel("Tick the tasks to put back on Today." if tasks else "Nothing has been cleared off Today."))
        lst = QListWidget()
        for t in tasks:
            where = fg.group_label(self.data, t.get("project_id", ""), t.get("group_id", "")) \
                if t.get("project_id") and fg.find_project(self.data, t.get("project_id")) else "No project"
            it = QListWidgetItem(f"{'✓ ' if t.get('done') else ''}{t['title']}   —   {where}")
            it.setData(Qt.ItemDataRole.UserRole, t["id"])
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked)
            lst.addItem(it)
        lay.addWidget(lst, 1)
        buttons = QDialogButtonBox()
        back = buttons.addButton("Put back on Today", QDialogButtonBox.ButtonRole.AcceptRole)
        back.setObjectName("primary")
        buttons.addButton(QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        dlg.list = lst
        self._cleared_dlg = dlg
        if dlg.exec() == QDialog.DialogCode.Accepted:
            ids = [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())
                   if lst.item(i).checkState() == Qt.CheckState.Checked]
            n = self.put_back_on_today(ids)
            self.statusBar().showMessage(f"Put {n} task{'s' if n != 1 else ''} back on Today", 4000)

    def clear_menu(self):
        """The Today page's Clear button: set aside for now, clear for good, or see cleared tasks."""
        if self.hidden_count():
            self.bring_back_today()
            return
        menu = QMenu(self)
        menu.addAction("Set aside for now (comes back tomorrow)", self.clear_today)
        menu.addAction("Clear Today (move tasks off until you put them back)", self.move_off_today)
        n = len(self.cleared_tasks())
        menu.addSeparator()
        menu.addAction(f"Cleared tasks… ({n})", self.cleared_tasks_dialog).setEnabled(bool(n))
        menu.exec(self.clear_btn.mapToGlobal(self.clear_btn.rect().bottomLeft()))

    def select_next_in_group(self, start_timer=True):
        """Select the group's next task (earliest due, then priority, then order) and start a session."""
        ag = self.active_group()
        if not ag:
            return
        nxt = fg.next_task_in_group(fg.open_tasks_in_group(self.data, ag["project_id"], ag["group_id"]))
        if nxt is None:
            self.group_finished(ag)
            return
        for i in range(self.tasks_list.count()):
            if self.tasks_list.item(i).data(Qt.ItemDataRole.UserRole) == nxt["id"]:
                self.tasks_list.setCurrentRow(i)
                break
        if start_timer and not self.pomo_timer.isActive():
            if self.pomodoro_mode != "work":
                self.toggle_pomodoro_mode()
            self.toggle_timer()
        self.update_group_banner()

    def group_finished(self, ag):
        label = fg.resolve_group(fg.find_project(self.data, ag["project_id"]), ag["group_id"])["title"]
        self.data["active_group"] = None
        self.save_data()
        self.render_tasks()
        self.pet.set_state("celebrate", f"{label} is done.")
        self.pet.set_context(group_done=True)  # the night sky twinkles along its chain
        self.notify("Group done", f"{label}: every task is ticked off.", "hermes-group")
        nxt = next((s for s in fg.group_summaries(self.data) if s["due_soon"]), None)
        if nxt:
            self.show_offer(f"{label} is done. Next due soon: {nxt['project']} → {nxt['title']} "
                            f"({nxt['open']} open · {nxt['minutes']} min).",
                            [("Start", lambda s=nxt: self.start_group(s["project_id"], s["group_id"]), True),
                             ("Not now", self.dismiss_offer, False)])
        else:
            self.statusBar().showMessage(f"{label} is done. Nice.", 6000)

    def _set_banner(self, text, actions):
        self.banner_text.setText(text)
        for i, b in enumerate(self.banner_buttons):
            try:
                b.clicked.disconnect()
            except TypeError:
                pass
            if i < len(actions):
                label, fn, primary = actions[i]
                b.setText(label)
                b.setObjectName("primary" if primary else "")
                b.style().unpolish(b)
                b.style().polish(b)
                b.clicked.connect(lambda _c=False, f=fn: f())
                b.show()
            else:
                b.hide()
        self.banner.show()

    def show_offer(self, text, actions):
        """A one-off suggestion in the banner (afternoon check, overload, next group)."""
        self._offer = True
        self._offer_actions = actions  # the web page shows and presses the same buttons
        self._offer_text = text
        self._set_banner(text, actions)

    def press_offer(self, index):
        actions = getattr(self, "_offer_actions", []) if self._offer else []
        if not 0 <= index < len(actions):
            raise ValueError("That suggestion is gone")
        actions[index][1]()

    def banner_state(self):
        """What the Today banner shows, for the web page."""
        if self._offer:
            return {"kind": "offer", "text": self._offer_text,
                    "actions": [{"label": a[0], "primary": a[2]} for a in self._offer_actions]}
        ag = self.active_group()
        if ag:
            left = fg.open_tasks_in_group(self.data, ag["project_id"], ag["group_id"])
            return {"kind": "group", "text": f"Working on: {fg.group_label(self.data, ag['project_id'], ag['group_id'])}",
                    "left": len(left), "minutes": sum(int(t.get("minutes") or 25) for t in left)}
        n = self.hidden_count()
        if n:
            return {"kind": "aside", "text": self.aside_text(n)}
        return None

    def hidden_count(self):
        hidden = self.aside_ids()
        return sum(1 for t in self.data["tasks"] if t["id"] in hidden and self.on_today(t))

    @staticmethod
    def aside_text(n):
        return f"{n} task{'s' if n != 1 else ''} set aside for now"

    def dismiss_offer(self):
        self._offer = False
        self.update_group_banner()

    def update_group_banner(self):
        if not hasattr(self, "banner") or self._offer:
            return
        ag = self.active_group()
        if not ag:
            n = self.hidden_count()
            if n:
                self._set_banner(self.aside_text(n), [("Bring back", self.bring_back_today, False)])
            else:
                self.banner.hide()
            return
        left = fg.open_tasks_in_group(self.data, ag["project_id"], ag["group_id"])
        mins = sum(int(t.get("minutes") or 25) for t in left)
        self._set_banner(f"Working on: {fg.group_label(self.data, ag['project_id'], ag['group_id'])}"
                         f"  ·  {len(left)} left · {mins} min", [("Exit", self.exit_group, False)])

    # ---------- afternoon check, overload check, replan ----------
    def _checkin(self, now):
        c = self.data.setdefault("checkin", {})
        if c.get("day") != now.date().isoformat():
            c.update(day=now.date().isoformat(), nudges=0)
        return c

    def checkin_state(self, now):
        c = self._checkin(now)
        try:
            idle = activity_watch.idle_seconds()
        except Exception:  # noqa: not available on this system
            idle = 0
        return {
            "settings": fg.settings(self.data),
            "timer_running": self.pomo_timer.isActive(),
            "timer_paused": not self.pomo_timer.isActive() and self.remaining < self.mode_seconds(),
            "last_focus_end": c.get("last_focus_end"), "last_task_done": c.get("last_task_done"),
            "idle_seconds": idle,
            "in_meeting": fg.in_meeting(getattr(self, "calendar_events", []), now),
            "last_nudge": c.get("last_nudge"), "nudges_today": c.get("nudges", 0),
        }

    def run_background_checks(self, now=None):
        """Every 5 minutes, independent of the timer and the off-task watcher."""
        now = now or datetime.now()
        self.check_overload(now)
        self.check_afternoon(now)
        self.check_deadlines(now)

    def check_afternoon(self, now):
        if not fg.should_nudge(self.checkin_state(now), now):
            return False
        s = fg.pick_group(self.data, now)
        open_today = self.today_open_tasks(now)
        if not s and not open_today:
            return False
        c = self._checkin(now)
        c["last_nudge"] = now.replace(microsecond=0).isoformat()
        c["nudges"] = c.get("nudges", 0) + 1
        self.write_local()
        msg = fg.nudge_message(s) if s else \
            f"Nothing started in a while. {len(open_today)} task(s) still open today."
        actions = []
        if s:
            actions.append(("Start", lambda: self.start_group(s["project_id"], s["group_id"]), True))
        actions += [("Replan rest of day", self.replan_rest_of_day, not s), ("Not now", self.dismiss_offer, False)]
        self.show_offer(msg, actions)
        self.pet.set_state("alert", msg)
        self.notify("Hermes check-in", msg, "hermes-checkin")
        return True

    def today_open_tasks(self, now=None):
        """Open tasks that belong to today: no due date, or due today or earlier."""
        end = datetime.combine((now or datetime.now()).date(), datetime.max.time())
        out = []
        for t in self.data["tasks"]:
            if t.get("done"):
                continue
            try:
                due = datetime.fromisoformat(t["due"]) if t.get("due") else None
            except ValueError:
                due = None
            if due is None or due <= end:
                out.append(t)
        return out

    def calibrated(self, task):
        return calibrated_minutes(task, self.data.get("focus_log", []))["minutes"]

    def check_overload(self, now):
        cfg = fg.settings(self.data)
        c = self._checkin(now)
        if now.hour < cfg["overload_check_hour"] or now.hour >= cfg["work_end_hour"] \
                or c.get("overload_day") == now.date().isoformat():
            return False
        c["overload_day"] = now.date().isoformat()
        self.write_local()
        need = fg.remaining_estimate(self.today_open_tasks(now), self.calibrated)
        free = fg.free_minutes_left(getattr(self, "calendar_events", []), now, cfg["work_end_hour"])
        if need <= free:
            return False
        self.pet.set_context(overloaded=True)  # the tardigrade squashes flat until a replan
        msg = f"~{need - free} min over what's left today — replan?"
        self.show_offer(msg, [("Replan rest of day", self.replan_rest_of_day, True),
                              ("Not now", self.dismiss_offer, False)])
        self.notify("Too much for today", msg, "hermes-overload")
        return True

    def replan_rest_of_day(self):
        from hermes_client import replan_prompt
        self._offer = False
        self.update_group_banner()
        now = datetime.now()
        tasks = self.today_open_tasks(now)
        if not tasks:
            self.statusBar().showMessage("Nothing open for today — nothing to replan", 4000)
            return
        if any(k == "replan" for k, _, _ in self.queue) or \
                (self.current_job is not None and self.current_job.kind == "replan"):
            return
        cfg = fg.settings(self.data)
        events = getattr(self, "calendar_events", [])
        items = []
        for t in tasks:
            group = fg.find_group(fg.find_project(self.data, t.get("project_id")), t.get("group_id", ""))
            items.append({"id": t["id"], "title": t["title"], "minutes": self.calibrated(t),
                          "due": t.get("due", ""), "priority": t.get("priority", "normal"),
                          "group": group["title"] if group else ""})
        today_events = []
        for e in events:
            b = fg._event_bounds(e)
            if b and b[1] > now and b[0].date() == now.date():
                today_events.append(f"{b[0]:%H:%M}-{b[1]:%H:%M} {e.get('title') or e.get('summary', '')}")
        free = fg.free_minutes_left(events, now, cfg["work_end_hour"])
        self.statusBar().showMessage("Asking Hermes to replan the rest of today…", 5000)
        self.enqueue("replan", replan_prompt(now, free, cfg["work_end_hour"], items, today_events))

    def confirm_replan(self, data):
        """Show Hermes's plan; nothing changes unless you confirm."""
        plan = fg.clean_replan(data, self.today_open_tasks())
        note = plan["note"] or "Here's a plan for the rest of today."
        if not plan["defer"]:
            self.statusBar().showMessage(f"Hermes: {note} Nothing needs to move.", 8000)
            return
        titles = [self.find_task(i)["title"] for i in plan["defer"]]
        box = QMessageBox(QMessageBox.Icon.Question, "Replan rest of day",
                          f"{note}\n\nMove to tomorrow 9:00:\n" + "\n".join(f"• {t}" for t in titles)
                          + f"\n\nKeep today: {len(plan['keep'])} task(s).", parent=self)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.button(QMessageBox.StandardButton.Yes).setText("Move them")
        box.button(QMessageBox.StandardButton.No).setText("Keep everything")
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        def answered(button, p=plan, bx=box):
            self._replan_plan = None  # answered here, so the web page stops offering it
            if bx.standardButton(button) == QMessageBox.StandardButton.Yes:
                self.apply_replan(p)
        box.buttonClicked.connect(answered)
        self._replan_box = box
        self._replan_plan = plan  # the web page can confirm it too
        self.notify("Replan ready", f"Move {len(plan['defer'])} task(s) to tomorrow? {note}", "hermes-replan")
        box.open()  # not exec(): the app keeps running while you decide

    def apply_replan(self, plan):
        moved = fg.apply_replan(self.data["tasks"], plan)
        self.pet.set_context(overloaded=False)
        self.save_data()
        self.render_tasks()
        self.projects_page.refresh()
        self.statusBar().showMessage(f"Moved {len(moved)} task(s) to tomorrow", 6000)
        return moved

    def add_template_tasks(self, template_name, project_id=""):
        tasks = apply_template(template_name, project_id)
        self.data["tasks"].extend(tasks)
        self.save_data()
        self.render_tasks()
        if hasattr(self, "projects_page"):
            self.projects_page.refresh()
        return tasks

    def use_template_dialog(self):
        name, accepted = QInputDialog.getItem(
            self, "Add research tasks", "Template:", list(TEMPLATES), 0, False
        )
        if accepted:
            self.add_template_tasks(name, self.data.get("selected_project_id", ""))

    # ---------- layout ----------
    def init_ui(self):
        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self.create_sidebar())

        self.pages = QStackedWidget()
        self.pages.addWidget(self.create_today_page())
        self.projects_page = ProjectsPage(self)
        self.pages.addWidget(self.projects_page)
        self.pages.addWidget(self.create_calendar_page())
        self.pages.addWidget(self.create_chat_page())
        self.review_page = ReviewPage(self)
        self.pages.addWidget(self.review_page)
        self.weekly_page = WeeklyReviewPage(self)
        self.pages.addWidget(self.weekly_page)
        h.addWidget(self.pages, 1)
        self.setCentralWidget(root)

        self.toast = Toast(self)
        self.toast_log = [(0, "")]
        self.setStatusBar(_StatusShim(self.toast, self.toast_log))
        self.statusBar().hide()

        # gentle evening reminder to do the daily review
        self.review_timer = QTimer(self)
        self.review_timer.timeout.connect(self.check_review_time)
        self.review_timer.timeout.connect(self.check_task_reminders)
        self.review_timer.start(60 * 1000)
        # afternoon check + 4pm overload check; separate from the Pomodoro and the off-task watcher
        self.checkin_timer = QTimer(self)
        self.checkin_timer.timeout.connect(lambda: self.run_background_checks())
        self.checkin_timer.start(5 * 60 * 1000)

        for i, key in enumerate(PAGES):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda k=key: self.show_page(k))
        QShortcut(QKeySequence("Ctrl+N"), self, activated=lambda: (self.show_page("today"), self.task_input.setFocus()))
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.toggle_timer)
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self.open_ramble)
        self.show_page("today")
        self.refresh_icons()

    def create_sidebar(self):
        side = QWidget()
        side.setObjectName("sidebar")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        side.setFixedWidth(224)
        v = QVBoxLayout(side)
        v.setContentsMargins(12, 22, 12, 16)
        v.setSpacing(2)
        name = QLabel("Hermes")
        name.setObjectName("appName")
        name.setContentsMargins(10, 0, 0, 12)
        v.addWidget(name)

        self.nav = {}
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for key, text, ic in (("today", "Today", "today"), ("projects", "Projects", "review"),
                              ("calendar", "Calendar", "calendar"),
                              ("chat", "Hermes Chat", "chat"), ("review", "Daily Review", "review"),
                              ("weekly", "Weekly Review", "calendar")):
            b = QPushButton()
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumHeight(34)
            row = QHBoxLayout(b)
            row.setContentsMargins(10, 0, 10, 0)
            row.setSpacing(10)
            icon_lbl, lbl, cnt = QLabel(), QLabel(text), QLabel("")
            cnt.setObjectName("navCount")
            for w in (icon_lbl, lbl, cnt):
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            row.addWidget(icon_lbl)
            row.addWidget(lbl, 1)
            row.addWidget(cnt)
            b.clicked.connect(lambda _=False, k=key: self.show_page(k))
            b.toggled.connect(lambda _=False: self.refresh_icons())
            self.nav_group.addButton(b)
            self.nav[key] = (b, icon_lbl, ic, cnt)
            v.addWidget(b)
        v.addStretch(1)

        # Hermes activity
        status_row = QHBoxLayout()
        status_row.setContentsMargins(10, 0, 4, 0)
        self.hermes_status = QLabel("")
        self.hermes_status.setObjectName("status")
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("stop")
        self.stop_btn.setToolTip("Stop Hermes and cancel anything waiting")
        self.stop_btn.setEnabled(False)
        self.stop_btn.hide()
        self.stop_btn.clicked.connect(self.stop_hermes)
        status_row.addWidget(self.hermes_status, 1)
        status_row.addWidget(self.stop_btn)
        v.addLayout(status_row)

        line = QFrame()
        line.setObjectName("hline")
        v.addSpacing(6)
        v.addWidget(line)
        v.addSpacing(8)

        self.weather = WeatherWidget(self.data["city"])
        self.weather.city_changed.connect(self.on_city_changed)
        v.addWidget(self.weather)
        v.addSpacing(4)

        self.sync_btn = QPushButton()
        self.sync_btn.setObjectName("plain")
        self.sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sync_btn.setStyleSheet("text-align: left; padding-left: 10px;")
        menu = QMenu(self.sync_btn)
        menu.addAction("Choose sync folder…", self.set_sync_folder)
        menu.addAction("Sync now", self.save_data)
        menu.addAction("Turn sync off", self.stop_sync)
        self.sync_btn.setMenu(menu)
        self.update_sync_button()
        v.addWidget(self.sync_btn)

        self.web = None
        self.web_btn = QPushButton()
        self.web_btn.setObjectName("plain")
        self.web_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.web_btn.setStyleSheet("text-align: left; padding-left: 10px;")
        self.web_menu = QMenu(self.web_btn)
        self.web_menu.aboutToShow.connect(self.build_web_menu)
        self.web_btn.setMenu(self.web_menu)
        self.update_web_button()
        v.addWidget(self.web_btn)

        self.look_btn = QPushButton()
        self.look_btn.setObjectName("plain")
        self.look_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.look_btn.setStyleSheet("text-align: left; padding-left: 10px;")
        self.look_menu = QMenu(self.look_btn)
        self.look_menu.aboutToShow.connect(self.build_look_menu)
        self.look_btn.setMenu(self.look_menu)
        self.update_look_button()
        v.addWidget(self.look_btn)
        return side

    # ---------- appearance: colour theme, light/dark, custom accent ----------
    def appearance(self):
        a = self.data.setdefault("appearance", {})
        a.setdefault("theme", "classic")
        a.setdefault("mode", "system")
        a.setdefault("accent", "")
        return a

    def apply_appearance(self, save=True):
        a = self.appearance()
        theme.configure(a["theme"], a["mode"], a["accent"])
        app = QApplication.instance()
        if app is not None:
            theme.apply(app)
        if hasattr(self, "look_btn"):
            self.update_look_button()
        if save:
            self.save_data()

    def set_theme(self, key, apply=True):
        a = self.appearance()
        a["theme"], a["accent"] = key, ""  # a preset replaces a custom accent
        orb = theme.THEMES[key].get("orb")
        if orb and hasattr(self, "pet"):
            self.pet.set_pet(orb)
            self.data["pet_color"] = self.pet.color_name
        if apply:
            self.apply_appearance()
        self.statusBar().showMessage(f"Theme: {theme.THEMES[key]['label']}", 3000)

    def set_pet_color(self, name):
        """A colour picked by hand (desktop menu or web). It stays until a theme is chosen again."""
        from pet_widget import PET_COLORS
        if name not in PET_COLORS:
            raise ValueError("Unknown orb colour")
        self.pet.set_pet(name)
        self.data["pet_color"] = self.pet.color_name
        self.save_data()

    def set_pet_character(self, key):
        """The companion picked by hand (desktop menus or web): the orb or one of the pets."""
        from pet_widget import CHARACTER_KEYS
        if key not in CHARACTER_KEYS:
            raise ValueError("Unknown pet")
        self.pet.set_character(key)
        self.data["pet_character"] = key
        self.save_data()

    def update_pet_context(self):
        """Hand the pets the day's numbers (finished tasks and sessions, what's still open)."""
        rec = self.day_record()
        open_today = sum(1 for t in self.data["tasks"] if not t["done"] and self.on_today(t)
                         and t["id"] not in self.aside_ids())
        self.pet.set_context(sessions=rec.get("sessions", self.data.get("sessions", 0)),
                             tasks_done=len(rec["done"]), open_tasks=open_today)

    def set_appearance_mode(self, mode):
        self.appearance()["mode"] = mode
        self.apply_appearance()

    def pick_custom_accent(self):
        from PyQt6.QtWidgets import QColorDialog
        cur = QColor(theme.C["accent"])
        col = QColorDialog.getColor(cur, self, "Pick an accent colour")
        if col.isValid():
            self.appearance()["accent"] = col.name().upper()
            self.apply_appearance()
            if theme.C["accent"].upper() != col.name().upper():
                self.statusBar().showMessage("Darkened a little so white text on buttons stays readable", 5000)

    def update_look_button(self):
        a = self.appearance()
        label = theme.THEMES.get(a["theme"], theme.THEMES["classic"])["label"] + (" + custom" if a["accent"] else "")
        self.look_btn.setText(f"  Theme: {label}")
        self.look_btn.setToolTip("Colour theme, light/dark and accent colour")

    def build_look_menu(self):
        from PyQt6.QtGui import QActionGroup, QIcon, QPixmap
        m = self.look_menu
        m.clear()
        a = self.appearance()
        grp = QActionGroup(m)
        for key, spec in theme.THEMES.items():
            pal = theme.palette(key, theme.IS_DARK)
            pm = QPixmap(28, 14)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(QColor(0, 0, 0, 40), 1))
            for i, k in enumerate(("window", "accent", "indigo")):
                p.setBrush(QColor(pal[k]))
                p.drawEllipse(QRectF(1 + i * 9, 2, 10, 10))
            p.end()
            act = m.addAction(QIcon(pm), spec["label"])
            act.setCheckable(True)
            act.setChecked(key == a["theme"] and not a["accent"])
            act.setActionGroup(grp)
            act.triggered.connect(lambda _=False, k=key: self.set_theme(k))
        m.addSeparator()
        self.pet.add_character_menu(m, "Pet")
        m.addSeparator()
        acc = m.addAction("Custom accent colour…", self.pick_custom_accent)
        acc.setCheckable(True)
        acc.setChecked(bool(a["accent"]))
        if a["accent"]:
            m.addAction("Remove custom accent", lambda: (a.__setitem__("accent", ""), self.apply_appearance()))
        m.addSeparator()
        mg = QActionGroup(m)
        for mode, text in (("system", "Match system"), ("light", "Always light"), ("dark", "Always dark")):
            act = m.addAction(text)
            act.setCheckable(True)
            act.setChecked(a["mode"] == mode)
            act.setActionGroup(mg)
            act.triggered.connect(lambda _=False, md=mode: self.set_appearance_mode(md))

    # ---------- web access (MacBook over Tailscale) + tray ----------
    def enable_web(self, on=True):
        if on and self.web is None:
            from web_server import WebServer
            self.web = WebServer(self, CONFIG_DIR, int(self.data.get("web_port", 8787)))
            self.web.status_changed.connect(lambda *_: self.update_web_button())
            self.web.start()
        elif not on and self.web is not None:
            self.web.stop()
            self.web = None
        if self.data.get("web_enabled") != on:
            self.data["web_enabled"] = on
            self.save_data()
        self.update_web_button()

    def update_web_button(self):
        status = self.web.status_text() if self.web else "Off"
        self.web_btn.setText(f"  Mac access: {status}")
        urls = self.web.urls() if self.web else []
        self.web_btn.setToolTip("Open " + " or ".join(urls) + " on your Mac" if urls else
                                "Use this app from your Mac's browser over Tailscale")

    def build_web_menu(self):
        import autostart
        m = self.web_menu
        m.clear()
        if self.web:
            urls = self.web.urls()
            if urls:
                for u in urls:
                    a = m.addAction(u)
                    a.setEnabled(False)
                m.addAction("Copy link for your Mac", lambda: self.copy_web_link(False))
                m.addAction("Copy sign-in link (includes key)", lambda: self.copy_web_link(True))
            else:
                a = m.addAction("Waiting for Tailscale to connect…")
                a.setEnabled(False)
            m.addAction("Show access key…", lambda: QMessageBox.information(
                self, "Access key", "Enter this on your Mac the first time you open the page:\n\n" + self.web.key))
            m.addSeparator()
            m.addAction("Turn off Mac access", lambda: self.enable_web(False))
        else:
            m.addAction("Turn on Mac access", lambda: self.enable_web(True))
        if autostart.supported():
            m.addSeparator()
            a = m.addAction("Start Hermes when I log in")
            a.setCheckable(True)
            a.setChecked(autostart.is_enabled())
            a.toggled.connect(self.set_autostart)

    def copy_web_link(self, with_key):
        urls = self.web.urls() if self.web else []
        if not urls:
            return
        link = urls[0] + (f"/?key={self.web.key}" if with_key else "")
        QApplication.clipboard().setText(link)
        self.statusBar().showMessage("Link copied" + (" — it contains your key, paste it only on your Mac"
                                                      if with_key else ""), 5000)

    def set_autostart(self, on):
        import autostart
        try:
            autostart.enable() if on else autostart.disable()
            self.statusBar().showMessage("Hermes will start when you log in" if on else
                                         "Hermes won't start at login", 4000)
        except Exception as e:  # noqa
            self.statusBar().showMessage(f"Couldn't change start at login: {e}", 8000)

    def setup_tray(self):
        from PyQt6.QtGui import QIcon, QPixmap
        from PyQt6.QtWidgets import QSystemTrayIcon
        from pet_widget import render_icon
        icon = QIcon(QPixmap.fromImage(render_icon(256, self.data.get("pet_color", "Blue"))))
        self.setWindowIcon(icon)
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Hermes")
        menu = QMenu()
        menu.addAction("Open Hermes", self.show_from_tray)
        groups = menu.addMenu("Work on group")
        groups.aboutToShow.connect(lambda m=groups: self.fill_group_picker(m))
        menu.addAction("Replan rest of day", self.replan_rest_of_day)
        menu.addAction("Ramble → project…", lambda: (self.show_from_tray(), self.open_ramble()))
        menu.addAction("Copy link for your Mac", lambda: self.copy_web_link(False))
        menu.addSeparator()
        menu.addAction("Quit Hermes", self.quit_app)
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
                                    and self.show_from_tray())
        self.tray.messageClicked.connect(self.show_from_tray)  # a toast opens Hermes (Start/Replan are on Today)
        self.tray.show()

    def show_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        self._quitting = True
        self.close()
        self.wait_for_workers(3000)
        QApplication.quit()

    def show_page(self, key):
        self.pages.setCurrentIndex(PAGES.index(key))
        self.nav[key][0].setChecked(True)
        if key == "chat":
            self.chat_input.setFocus()
        if key == "projects":
            self.projects_page.refresh()
        if key == "review":
            self.nav["review"][3].setText("")
            self.review_page.show_day(date.today())
        if key == "weekly":
            self.weekly_page.show_week(rs.week_start())

    def check_review_time(self):
        """Once a day, after review_hour, the companion suggests the daily review."""
        today = date.today().isoformat()
        if (datetime.now().hour < self.data.get("review_hour", 18) or self.data.get("review_nudged") == today
                or self.day_record().get("review") or self.pages.currentIndex() == PAGES.index("review")):
            return
        self.data["review_nudged"] = today
        self.write_local()
        self.nav["review"][3].setText("●")
        msg = "Ready for your daily review? It takes a minute — open Daily Review in the sidebar."
        self.notify("Daily review", "Ready to look back on today? It takes a minute.", "hermes-review", "/#review")
        if self.pet.state == "idle":
            self.pet.set_state("idle", msg)
        else:
            self.pet.say(msg, 10)
        self.statusBar().showMessage("Time for your daily review", 8000)

    def add_review_tasks(self, items):
        have = {t["title"].lower() for t in self.data["tasks"]}
        added = [new_task(t["title"], t.get("minutes")) for t in items if t["title"].lower() not in have]
        self.data["tasks"].extend(added)
        self.save_data()
        self.render_tasks()
        self.statusBar().showMessage(f"Added {len(added)} task(s) to your list", 4000)

    def drop_tasks(self, titles):
        titles = set(titles)
        before = len(self.data["tasks"])
        self.data["tasks"] = [t for t in self.data["tasks"] if t["done"] or t["title"] not in titles]
        self.save_data()
        self.render_tasks()
        self.statusBar().showMessage(f"Removed {before - len(self.data['tasks'])} task(s)", 4000)

    def refresh_icons(self):
        for key, (b, lbl, ic, cnt) in getattr(self, "nav", {}).items():
            on = b.isChecked()
            lbl.setPixmap(theme.icon(ic, theme.C["accent"]).pixmap(18, 18))
            text = b.findChildren(QLabel)[1]
            text.setStyleSheet(f"color: {theme.C['text']}; font-weight: {600 if on else 500};")
            cnt.setStyleSheet(f"color: {theme.C['accent'] if on else theme.C['secondary']};")
        if hasattr(self, "plan_btn"):
            self.plan_btn.setIcon(theme.icon("sparkle", theme.C["accent"], 14))
            self.sync_btn.setIcon(theme.icon("sync", theme.C["accent"], 14))
            self.web_btn.setIcon(theme.icon("laptop", theme.C["accent"], 14))
            self.look_btn.setIcon(theme.icon("palette", theme.C["accent"], 14))
            self.send_btn.setIcon(theme.icon("send", theme.C["accent"], 28))
            self.more_btn.setIcon(theme.icon("more", theme.C["accent"], 18))
            self.add_icon.setPixmap(theme.icon("plus", theme.C["accent"], 18).pixmap(18, 18))
        if hasattr(self, "projects_page"):
            self.projects_page.ramble_button.setIcon(theme.icon("mic", theme.C["accent"], 16))

    def on_theme_changed(self):
        self.refresh_icons()
        if self.isVisible():  # before the first show, showEvent sets the title bar
            self.apply_titlebar()

    def apply_titlebar(self):
        """Dark title bar on Windows when the system is in dark mode."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            dwm = ctypes.windll.dwmapi
            val = ctypes.c_int(1 if theme.IS_DARK else 0)
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
            if theme.GLASS:
                class MARGINS(ctypes.Structure):
                    _fields_ = [(n, ctypes.c_int) for n in ("l", "r", "t", "b")]
                dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(MARGINS(-1, -1, -1, -1)))
                backdrop = ctypes.c_int(3)  # DWMSBT_TRANSIENTWINDOW = acrylic
                dwm.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop))
        except Exception:  # noqa
            pass

    def page(self):
        w = QWidget()
        w.setObjectName("page")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        v = QVBoxLayout(w)
        v.setContentsMargins(32, 26, 32, 24)
        v.setSpacing(18)
        return w, v

    def create_today_page(self):
        w, v = self.page()
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        hour = datetime.now().hour
        greet = "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
        heading = QLabel(greet)
        heading.setObjectName("largeTitle")
        sub = QLabel(datetime.now().strftime("%A, %B %d").replace(" 0", " "))
        sub.setObjectName("subtitle")
        titles.addWidget(heading)
        titles.addWidget(sub)
        head.addLayout(titles)
        head.addStretch()
        v.addLayout(head)

        cols = QHBoxLayout()
        cols.setSpacing(18)
        cols.addWidget(self.create_tasks_panel(), 1)
        right = self.create_pomodoro_panel()
        right.setFixedWidth(360)
        cols.addWidget(right)
        v.addLayout(cols, 1)
        return w

    def create_calendar_page(self):
        w, v = self.page()
        frame, lay = card()
        lay.addWidget(self.create_calendar_panel(), 1)
        v.addWidget(frame, 1)
        return w

    def create_chat_page(self):
        w, v = self.page()
        v.addWidget(self.create_chat_panel(), 1)
        return w

    def on_city_changed(self, city):
        if city != self.data.get("city"):
            self.data["city"] = city
            self.save_data()

    # ---------- Hermes job queue ----------
    def enqueue(self, kind, prompt, context=None):
        self.queue.append((kind, prompt, context))
        self.run_next_job()

    def run_next_job(self):
        if self.current_job is not None or not self.queue:
            return
        kind, prompt, ctx = self.queue.popleft()
        job = HermesJob(kind, prompt, ctx, self)
        job.done.connect(self.on_job_done)
        job.failed.connect(self.on_job_failed)
        job.finished.connect(self.on_job_finished)
        self.current_job = job
        self.update_hermes_status()
        job.start()

    def on_job_finished(self):
        self.current_job = None
        self.update_hermes_status()
        self.run_next_job()
        if self.pages.currentWidget() is self.review_page:
            self.review_page.refresh()
        if self.pages.currentWidget() is self.weekly_page:
            self.weekly_page.refresh()
        if self.pages.currentWidget() is self.projects_page:
            self.projects_page.runs.refresh()  # the "Hermes is drafting…" button

    def stop_hermes(self):
        self.queue.clear()
        if self.current_job is not None:
            self.current_job.cancel()
        self.statusBar().showMessage("Stopped", 3000)

    def update_hermes_status(self):
        busy = self.current_job is not None
        waiting = busy or bool(self.queue)
        self.stop_btn.setEnabled(waiting)
        self.stop_btn.setVisible(waiting)
        n = len(self.queue) + (1 if busy else 0)
        self.hermes_status.setText(("Hermes is thinking…" + (f" ({n})" if n > 1 else "")) if busy else "")
        self.plan_btn.setEnabled(not busy)
        self.pet.set_thinking(busy)

    def on_job_failed(self, kind, msg, ctx):
        if kind == "breakdown" and ctx:
            for t in self.data["tasks"]:
                if t["id"] == ctx:
                    t["pending"] = False
            self.save_data()
            self.render_tasks()
        self.statusBar().showMessage(f"Hermes problem: {msg}", 10000)
        if kind == "chat":
            self.chat_add("Hermes", "Stopped." if msg == "Stopped" else "Sorry, I couldn't answer that: " + msg[:120])
        if kind == "after":
            self.hermes_says.setText("I couldn't reach Hermes this time. Your list is unchanged.")
        if kind == "review":
            self.review_page.review_failed(msg)
        if kind == "ramble":
            ramble.save_draft(self.data, (ctx or {}).get("text", ""), (ctx or {}).get("project_id", ""))
            self.write_local()
            self.ramble_set("failed", error=msg[:200])
        if kind == "ramble_update":
            self.ramble_update_failed(msg)
        if kind in RESEARCH_KINDS:
            self.research_job_failed(kind, msg, ctx)

    def on_job_done(self, kind, data, ctx):
        try:
            if kind == "plan":
                self.apply_plan(data)
            elif kind == "breakdown":
                self.apply_breakdown(data, ctx)
            elif kind == "after":
                self.apply_after_session(data)
            elif kind == "chat":
                self.apply_chat(data, ctx)
            elif kind == "categorize":
                self.apply_categories(data, ctx)
            elif kind == "review":
                self.review_page.apply_review(data, ctx)
            elif kind == "project_tasks":
                self.apply_project_suggestions(data, ctx)
            elif kind == "replan":
                self.confirm_replan(data)
            elif kind == "ramble":
                self.ramble_ready(data, ctx)
            elif kind == "ramble_update":
                self.ramble_update_ready(data, ctx)
            elif kind in RESEARCH_KINDS:
                self.research_job_done(kind, data, ctx)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            self.on_job_failed(kind, f"Unexpected answer from Hermes ({e})", ctx)

    @staticmethod
    def clean_items(data):
        """Turn Hermes's answer into [(title, minutes)]."""
        items = data.get("tasks", []) if isinstance(data, dict) else data
        out = []
        for it in items:
            if isinstance(it, str):
                it = {"title": it}
            title = str(it.get("title", "")).strip()
            if not title:
                continue
            m = it.get("minutes")
            out.append((title[:120], int(m) if isinstance(m, (int, float)) and 0 < m < 600 else None))
        return out

    # ---------- tasks ----------
    def create_tasks_panel(self):
        frame, lay = card()
        lay.setSpacing(6)

        top = QHBoxLayout()
        title = QLabel("Tasks")
        title.setObjectName("title2")
        self.progress = QLabel("")
        self.progress.setObjectName("caption")
        self.plan_btn = QPushButton(" Plan my day")
        self.plan_btn.setObjectName("plain")
        self.plan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.plan_btn.setToolTip("Ask Hermes to suggest today's tasks")
        self.plan_btn.clicked.connect(self.plan_my_day)
        self.more_btn = QPushButton()
        self.more_btn.setObjectName("icon")
        self.more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_btn.setToolTip("More")
        more = QMenu(self.more_btn)
        more.addAction("Break down selected task", self.break_down_selected)
        more.addAction("Delete selected task", self.delete_task)
        more.addSeparator()
        more.addAction("Clear completed", self.clear_done)
        self.clear_today_act = more.addAction("Clear Today (set tasks aside)", self.clear_today)
        self.bring_back_act = more.addAction("Bring back set-aside tasks", self.bring_back_today)
        more.aboutToShow.connect(lambda: self.bring_back_act.setEnabled(bool(self.hidden_count())))
        more.addSeparator()
        more.addAction("Export Backup...", self.export_backup_dialog)
        more.addAction("Import Backup...", self.import_backup_dialog)
        self.more_btn.setMenu(more)
        top.addWidget(title)
        top.addSpacing(8)
        top.addWidget(self.progress, 0, Qt.AlignmentFlag.AlignBottom)
        self.group_btn = QPushButton("Work on group")
        self.group_btn.setObjectName("plain")
        self.group_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.group_btn.setToolTip("Pick a project group and work through it task by task")
        group_menu = QMenu(self.group_btn)
        group_menu.aboutToShow.connect(lambda m=group_menu: self.fill_group_picker(m))
        self.group_btn.setMenu(group_menu)
        top.addStretch()
        top.addWidget(self.group_btn)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setObjectName("plain")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setToolTip("Set today's tasks aside for now, or clear them off Today until you put them back "
                                  "(nothing is deleted)")
        self.clear_btn.clicked.connect(self.clear_menu)
        top.addWidget(self.clear_btn)
        top.addWidget(self.plan_btn)
        top.addWidget(self.more_btn)
        lay.addLayout(top)
        lay.addSpacing(4)

        # banner: "Working on: Project → Group", and the afternoon check / replan offers
        self.banner = QFrame()
        self.banner.setObjectName("banner")  # styled in theme.py
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(12, 8, 8, 8)
        bl.setSpacing(8)
        self.banner_text = QLabel("")
        self.banner_text.setWordWrap(True)
        self.banner_text.setStyleSheet("font-weight: 600;")
        bl.addWidget(self.banner_text, 1)
        self.banner_buttons = []
        for _ in range(3):
            b = QPushButton()
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.hide()
            bl.addWidget(b)
            self.banner_buttons.append(b)
        self.banner.hide()
        self._offer = False
        lay.addWidget(self.banner)

        # "New task" row, like Reminders
        row = QHBoxLayout()
        row.setContentsMargins(14, 0, 4, 0)
        row.setSpacing(12)
        self.add_icon = QLabel()
        self.task_input = QLineEdit()
        self.task_input.setObjectName("newTask")
        self.task_input.setPlaceholderText("New task")
        self.task_input.returnPressed.connect(self.add_task)
        row.addWidget(self.add_icon)
        row.addWidget(self.task_input, 1)
        lay.addLayout(row)
        sep = QFrame()
        sep.setObjectName("hline")
        lay.addWidget(sep)

        self.tasks_list = QListWidget()
        self.tasks_list.setItemDelegate(TaskDelegate(self.tasks_list))
        self.tasks_list.setMouseTracking(True)
        self.tasks_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.tasks_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tasks_list.customContextMenuRequested.connect(self.task_menu)
        self.tasks_list.itemDoubleClicked.connect(lambda _i: self.rename_task())
        self.tasks_list.itemChanged.connect(self.on_task_changed)
        self.tasks_list.currentItemChanged.connect(self.on_task_selection_changed)
        lay.addWidget(self.tasks_list, 1)

        self.empty_hint = QLabel("No tasks yet.\nType one above, or let Hermes plan your day.")
        self.empty_hint.setObjectName("muted")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.empty_hint, 1)

        foot = QHBoxLayout()
        self.auto_split = Switch("Let Hermes split big tasks into steps")
        self.auto_split.setChecked(True)
        foot.addWidget(self.auto_split)
        foot.addStretch()
        lay.addLayout(foot)
        return frame

    def task_menu(self, pos):
        item = self.tasks_list.itemAt(pos)
        if not item:
            return
        self.tasks_list.setCurrentItem(item)
        m = QMenu(self)
        m.addAction("Rename…", self.rename_task)
        m.addAction("Break down with Hermes", self.break_down_selected)
        m.addSeparator()
        m.addAction("Delete", self.delete_task)
        m.exec(self.tasks_list.viewport().mapToGlobal(pos))

    def rename_task(self):
        t = self.find_task(self.current_task_id())
        if not t:
            return
        text, ok = QInputDialog.getText(self, "Rename task", "Task:", QLineEdit.EchoMode.Normal, t["title"])
        if ok and text.strip():
            t["title"] = text.strip()[:120]
            self.save_data()
            self.render_tasks()

    def render_tasks(self):
        selected = self.current_task_id()
        self.tasks_list.blockSignals(True)
        self.tasks_list.clear()
        ag = self.active_group()
        in_group = (lambda t: not t["done"] and t.get("project_id") == ag["project_id"]
                    and t.get("group_id", "") == ag["group_id"]) if ag else (lambda t: False)
        # while working on a group, its open tasks come first (in the order they'll be picked)
        ordered = self.data["tasks"]
        if ag:
            first = []
            rest = [t for t in self.data["tasks"] if not in_group(t)]
            pool = [t for t in self.data["tasks"] if in_group(t)]
            while pool:
                nxt = fg.next_task_in_group(pool)
                first.append(nxt)
                pool.remove(nxt)
            ordered = first + rest
        hidden = self.aside_ids()  # Clear Today: these stay in their projects, just not on Today
        ordered = [t for t in ordered if t["id"] not in hidden and self.on_today(t)]
        cleared = sum(1 for t in self.data["tasks"] if not self.on_today(t))
        for t in ordered:
            item = QListWidgetItem(t["title"])
            item.setData(Qt.ItemDataRole.UserRole, t["id"])
            item.setData(MINUTES_ROLE, t.get("minutes"))
            item.setData(PENDING_ROLE, bool(t.get("pending")))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if t["done"] else Qt.CheckState.Unchecked)
            self.tasks_list.addItem(item)
            if t["id"] == selected:
                self.tasks_list.setCurrentItem(item)
        self.tasks_list.blockSignals(False)
        empty = not ordered
        aside = len(self.data["tasks"]) - len(ordered) - cleared
        self.empty_hint.setText(f"A clean slate. {aside} task{'s' if aside != 1 else ''} set aside.\n"
                                "Type what you're working on above." if aside else
                                f"Today is clear. {cleared} task{'s' if cleared != 1 else ''} in Clear → Cleared tasks.\n"
                                "Type what you're working on above." if cleared else
                                "No tasks yet.\nType one above, or let Hermes plan your day.")
        if hasattr(self, "clear_btn"):
            self.clear_btn.setText("Bring back" if aside else "Clear")
        self.empty_hint.setVisible(empty)
        self.tasks_list.setVisible(not empty)
        total = len(ordered)
        done = sum(1 for t in ordered if t["done"])
        s = self.data["sessions"]
        sess = f"{s} focus session{'s' if s != 1 else ''}"
        self.progress.setText(f"{done} of {total} done  ·  {sess}" if total else sess)
        self.nav["today"][3].setText(str(total - done) if total - done else "")
        self.pet.set_mood(done, total, s)
        self.update_pet_context()
        self.update_group_banner()
        if hasattr(self, "review_page") and self.pages.currentWidget() is self.review_page:
            self.review_page.refresh()

    @staticmethod
    def _style_item(item, done):
        pass  # the delegate draws completed tasks

    def current_task_id(self):
        item = self.tasks_list.currentItem() if hasattr(self, "tasks_list") else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def find_task(self, tid):
        return next((t for t in self.data["tasks"] if t["id"] == tid), None)

    def on_task_selection_changed(self, current, previous):
        if self.pomo_timer.isActive() and self.pomodoro_mode == "work":
            self.sync_focus_pet()

    def sync_focus_pet(self):
        t = self.find_task(self.current_task_id())
        self.focus_label.setText("")  # the orb's caption names the task
        message = f"Focus: {t['title']}" if t else None
        self.pet.set_state("focus", message)

    def add_task(self):
        text = self.task_input.text().strip()
        if not text:
            return
        meta = parse_quick_add(text)
        title = meta["title"]
        if not title:
            return
        self.task_input.clear()
        split = self.auto_split.isChecked()
        t = new_task(title, meta.get("minutes") or 25, pending=split)
        selected_id = self.data.get("selected_project_id", "")
        group_id = ""
        if meta.get("project_name"):  # "#project" or "#project/group"
            project = fg.find_project_by_title(self.data, meta["project_name"])
            selected_id = project["id"] if project else ""
            if project and meta.get("group_name"):
                group = (fg.find_group_by_title(project, meta["group_name"])
                         or fg.add_group(project, meta["group_name"].replace("_", " ").replace("-", " ")))
                group_id = group["id"]
        t["project_id"] = selected_id
        t["group_id"] = group_id
        t["priority"] = meta["priority"]
        t["repeat"] = meta["repeat"]
        if meta.get("due"):
            t["due"] = meta["due"]
        self.data["tasks"].append(t)
        self.save_data()
        self.render_tasks()
        self.projects_page.refresh()
        self.pet.set_state("celebrate", f"Added: {title}")
        if split:
            self.enqueue("breakdown", breakdown_prompt(title), t["id"])

    def break_down_selected(self):
        t = self.find_task(self.current_task_id())
        if not t:
            self.statusBar().showMessage("Select a task first", 3000)
            return
        t["pending"] = True
        self.render_tasks()
        self.enqueue("breakdown", breakdown_prompt(t["title"]), t["id"])

    def apply_breakdown(self, data, tid):
        idx = next((i for i, t in enumerate(self.data["tasks"]) if t["id"] == tid), None)
        if idx is None:
            return  # task was deleted while Hermes was thinking
        items = self.clean_items(data)
        if not items:
            self.data["tasks"][idx]["pending"] = False
        elif len(items) == 1:
            t = self.data["tasks"][idx]
            t["pending"] = False
            t["minutes"] = items[0][1]
        else:
            self.data["tasks"][idx:idx + 1] = [new_task(ti, m) for ti, m in items]
            self.statusBar().showMessage(f"Hermes split it into {len(items)} steps", 6000)
        self.save_data()
        self.render_tasks()

    def plan_my_day(self):
        if self.current_job is not None or any(k == "plan" for k, _, _ in self.queue):
            return
        carried = [t["title"] for t in self.data["tasks"] if not t["done"]]
        self.statusBar().showMessage("Asking Hermes to plan your day…", 5000)

        def go(events):
            self.enqueue("plan", plan_day_prompt(datetime.now().strftime("%A %d %B %Y"), carried,
                                                 events_for_prompt(events)))
        self.sync_google_calendar(then=go)

    def apply_plan(self, data):
        have = {t["title"].lower() for t in self.data["tasks"]}
        added = 0
        for title, m in self.clean_items(data):
            if title.lower() not in have:
                self.data["tasks"].append(new_task(title, m))
                have.add(title.lower())
                added += 1
        self.data["planned_day"] = date.today().isoformat()
        self.save_data()
        self.render_tasks()
        self.statusBar().showMessage(f"Hermes added {added} task(s) for today", 6000)
        self.notify("Your day is planned", f"Hermes added {added} task(s) for today.", "hermes-plan")

    def notify(self, title, body, tag="hermes", url="/"):
        """A desktop toast when the window isn't in front, plus web push for browsers that turned it on."""
        tray = getattr(self, "tray", None)
        if tray is not None and not (self.isVisible() and self.isActiveWindow()):
            tray.showMessage(title, body)
        web = getattr(self, "web", None)
        if web is not None:
            web.push.send(title, body, tag, url)

    def check_task_reminders(self, now=None):
        now = now or datetime.now()
        changed = False
        for task in self.data["tasks"]:
            if reminder_due(task, now):
                task["reminded_at"] = now.isoformat(timespec="minutes")
                changed = True
                message = f"Due soon: {task['title']}"
                self.statusBar().showMessage(message, 10000)
                # a toast, not a modal box: a blocking dialog froze the app (and the tests) until clicked
                self.notify("Task due soon", task["title"], f"hermes-task-{task['id']}")
        if changed:
            self.save_data()

    def on_task_changed(self, item):
        t = self.find_task(item.data(Qt.ItemDataRole.UserRole))
        if t:
            t["done"] = item.checkState() == Qt.CheckState.Checked
            if t["done"]:
                # Estimate vs actual. Log the running session's seconds first, or a task ticked off
                # mid-session would show "took 0m".
                self.flush_focus(t["id"])
                estimate = t.get("minutes") or 25
                secs = int(t.get("actual_seconds") or 0) or int(t.get("actual_minutes") or 0) * 60
                if secs:
                    actual = max(1, round(secs / 60))
                    delta = actual - estimate
                    self.data.setdefault("planning_stats", []).append({
                        "task_id": t["id"], "title": t["title"], "estimate": estimate,
                        "actual": actual, "delta": delta, "date": date.today().isoformat()})
                    took = "under 1m" if secs < 60 else f"{actual}m"
                    msg = f"Task done! Estimated {estimate}m, took {took} ({'+' if delta > 0 else ''}{delta}m)"
                else:  # never timed: don't claim it took 0 minutes (or log a 0 that skews estimates)
                    msg = f"Task done! (No focus time was timed for it; estimate was {estimate}m.)"
                self.save_data()
                self.statusBar().showMessage(msg, 5000)

            if t["done"] and t.get("repeat") and t.get("due") and not t.get("recurrence_spawned"):
                following = dict(t)
                following.update({
                    "id": uuid.uuid4().hex[:8], "done": False,
                    "due": next_due(t["due"], t["repeat"]),
                    "actual_seconds": 0, "actual_minutes": 0, "pending": False,
                })
                following.pop("reminded_at", None)
                following.pop("off_today", None)  # the next occurrence shows on Today again
                following.pop("recurrence_spawned", None)
                t["recurrence_spawned"] = True
                self.data["tasks"].append(following)
            self.note_task_done(t["title"], t["done"])
            # finished tasks are dropped overnight; this log keeps them for the weekly review
            (rs.record_completion if t["done"] else rs.undo_completion)(self.data, t)
            if t["done"]:
                self.data.setdefault("checkin", {})["last_task_done"] = datetime.now().replace(microsecond=0).isoformat()
            self.save_data()
            self.render_tasks()
            self.projects_page.refresh()
            if t["done"]:
                self.pet.set_state("celebrate", f"Done: {t['title']}.")
                ag = self.active_group()
                if ag and t.get("project_id") == ag["project_id"] and t.get("group_id", "") == ag["group_id"]:
                    QTimer.singleShot(0, lambda: self.select_next_in_group(start_timer=False))

    def delete_task(self):
        t = self.find_task(self.current_task_id())
        if not t:
            self.statusBar().showMessage("Select a task first", 3000)
            return
        self.data["tasks"].remove(t)
        self.save_data()
        self.render_tasks()

    def clear_done(self):
        self.data["tasks"] = [t for t in self.data["tasks"] if not t["done"]]
        self.save_data()
        self.render_tasks()

    # ---------- chat ----------
    def create_chat_panel(self):
        import hermes_client as hc
        frame = QWidget()
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        self.chat_history = []

        top = QHBoxLayout()
        title = QLabel("Hermes")
        title.setObjectName("largeTitle")
        top.addWidget(title)
        top.addStretch()
        self.model_box = QComboBox()
        self.model_box.setToolTip("Pick where Hermes thinks: your default, a local model, or a cloud API")
        self.model_box.setMinimumContentsLength(24)
        self.populate_models()
        saved_m, saved_p = self.data.get("model", ""), self.data.get("provider", "")
        idx = next((i for i in range(self.model_box.count())
                    if self.model_box.itemData(i) == (saved_p, saved_m)), -1)
        if idx < 0 and saved_m:
            self.model_box.insertItem(1, f"{saved_m} (saved)", (saved_p, saved_m))
            idx = 1
        self.model_box.setCurrentIndex(max(idx, 0))
        hc.CURRENT_MODEL, hc.CURRENT_PROVIDER = saved_m, saved_p
        self.model_box.currentIndexChanged.connect(self.on_model_changed)
        top.addWidget(self.model_box)
        usage_btn = QPushButton("Usage")
        usage_btn.setToolTip("Ollama token usage and budget")
        usage_btn.clicked.connect(self.open_ollama_usage)
        top.addWidget(usage_btn)
        lay.addLayout(top)

        frame_card, cl = card()
        cl.setContentsMargins(14, 10, 14, 14)
        self.chat_view = ChatView()
        cl.addWidget(self.chat_view, 1)

        composer = QFrame()
        composer.setObjectName("composer")
        row = QHBoxLayout(composer)
        row.setContentsMargins(14, 3, 5, 3)
        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("Message Hermes")
        self.chat_input.returnPressed.connect(self.send_chat)
        self.send_btn = QPushButton()
        self.send_btn.setObjectName("icon")
        self.send_btn.setIconSize(QSize(28, 28))
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setToolTip("Send")
        self.send_btn.clicked.connect(self.send_chat)
        row.addWidget(self.chat_input, 1)
        row.addWidget(self.send_btn)
        cl.addWidget(composer)
        lay.addWidget(frame_card, 1)
        return frame

    def populate_models(self):
        """Fill the model drop-down: default, local Ollama models, then cloud API models."""
        import json, os, urllib.request
        box = self.model_box
        box.blockSignals(True)
        box.clear()

        def header(text):
            box.addItem(text)
            it = box.model().item(box.count() - 1)
            it.setEnabled(False)

        box.addItem("Hermes default", ("", ""))
        header("── Local (Ollama, free, on this PC) ──")
        local = []
        try:
            with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as r:
                local = [x["name"] for x in json.load(r)["models"]]
        except Exception:
            pass
        for name in local:
            box.addItem(name, ("ollama-launch", name))
        if not local:
            header("   (Ollama not running)")
        header("── Ollama Cloud (your Ollama key) ──")
        try:
            import ollama_dashboard as od
            cloud = od.cloud_models()
        except Exception:
            cloud = []
        for name in cloud:
            box.addItem(name, ("ollama-cloud", name))
        if not cloud:
            header("   (couldn't load list - check OLLAMA_API_KEY / internet)")
        env_file = Path.home() / "AppData/Local/hermes/.env"
        env_text = env_file.read_text(errors="ignore") if env_file.exists() else ""

        def has_key(var):
            return bool(os.environ.get(var)) or re.search(rf"^{var}=\S", env_text, re.M) is not None

        header("── Cloud APIs (uses your API credit) ──")
        for label, provider, var, models in (
            ("Anthropic", "anthropic", "ANTHROPIC_API_KEY", ["claude-haiku-5-5", "claude-sonnet-5-5"]),
        ):
            ok = has_key(var)
            for m in models:
                box.addItem(f"{label}: {m}" + ("" if ok else "  (no key in .env)"), (provider, m))
        for label, provider, var in (("OpenRouter", "openrouter", "OPENROUTER_API_KEY"),
                                      ("OpenAI", "openai", "OPENAI_API_KEY")):
            box.addItem(f"{label}: type a model…" + ("" if has_key(var) else "  (no key in .env)"), ("?", provider))
        header("── Other ──")
        box.addItem("Custom (type provider and model)…", ("?", ""))
        box.blockSignals(False)

    def on_model_changed(self, index):
        import hermes_client as hc
        provider, model = self.model_box.itemData(index) or ("", "")
        if provider == "?":  # needs typing
            if not model:
                provider, ok = QInputDialog.getText(self, "Custom model", "Provider (e.g. openrouter, anthropic, ollama-launch):")
                if not ok or not provider.strip():
                    return self.reset_model_box()
                provider = provider.strip()
            else:
                provider = model
            model, ok = QInputDialog.getText(self, "Model name", f"Model name for {provider}:")
            if not ok or not model.strip():
                return self.reset_model_box()
            return self.set_model_choice(provider, model.strip())
        self._apply_model(provider, model)

    def set_model_choice(self, provider, model):
        """Select provider/model in the drop-down (adding it if it's typed in) and use it."""
        provider, model = (provider or "").strip(), (model or "").strip()
        box = self.model_box
        idx = next((i for i in range(box.count()) if box.itemData(i) == (provider, model)), -1)
        box.blockSignals(True)
        if idx < 0:
            box.insertItem(1, f"{provider}: {model}" if provider else model, (provider, model))
            idx = 1
        box.setCurrentIndex(idx)
        box.blockSignals(False)
        self._apply_model(provider, model)

    def refresh_models(self):
        """Reload the model list (e.g. after starting Ollama) and keep the current choice."""
        current = self.model_box.currentData() or ("", "")
        self.populate_models()
        self.set_model_choice(*current)

    def _apply_model(self, provider, model):
        import hermes_client as hc
        hc.CURRENT_MODEL, hc.CURRENT_PROVIDER = model, provider
        self.data["model"], self.data["provider"] = model, provider
        self.save_data()
        self.statusBar().showMessage(f"Hermes will use: {model or 'its default model'}" + (f" ({provider})" if provider else ""), 4000)

    def open_ollama_usage(self):
        from ollama_dashboard import OllamaDashboard
        OllamaDashboard(self.data, self.save_data, self).exec()

    def reset_model_box(self):
        self.model_box.blockSignals(True)
        self.model_box.setCurrentIndex(0)
        self.model_box.blockSignals(False)

    def chat_add(self, who, text):
        self.chat_view.add(who, text)
        self.chat_history.append((who, text))

    def send_chat(self):
        text = self.chat_input.text().strip()
        if not text:
            return
        self.chat_input.clear()
        from hermes_client import chat_prompt
        hidden = self.aside_ids()
        open_tasks = [t for t in self.data["tasks"] if not t["done"]]
        todos = [t["title"] for t in open_tasks if self.on_today(t) and t["id"] not in hidden]
        # The list of tasks off Today is only sent when the message is about the user's tasks:
        # sending it with every message made the prompt so long that small local models took minutes.
        existing = bool(CHAT_ABOUT_TASKS.search(text))
        waiting = [t["title"] for t in open_tasks
                   if not self.on_today(t) or t["id"] in hidden] if existing else []
        evs = []
        for e in sorted(self.calendar_events, key=lambda x: x.get("start", ""))[:40]:
            evs.append(f"{e.get('summary','')} | {e.get('start','')[:16].replace('T',' ')} to {e.get('end','')[:16].replace('T',' ')}")
        prompt = chat_prompt(self.chat_history, todos, text, events=evs, waiting=waiting)
        self.chat_add("You", text)
        self.chat_view.set_typing(True)
        self.enqueue("chat", prompt, {"existing": existing})

    def apply_chat(self, data, ctx=None):
        reply = str(data.get("reply", "")).strip() if isinstance(data, dict) else ""
        items = self.clean_items(data.get("tasks", [])) if isinstance(data, dict) else []
        wanted = data.get("today", []) if isinstance(data, dict) else []
        wanted = [str(x.get("title", "") if isinstance(x, dict) else x) for x in
                  (wanted if isinstance(wanted, list) else [])]
        if isinstance(ctx, dict) and not ctx.get("existing"):
            wanted = []  # Hermes wasn't shown the tasks off Today, so it can't name them
        # A "new" task that is really one already waiting off Today goes back instead of being copied,
        # and one that is already open (on Today or just put back) is not added twice.
        from difflib import SequenceMatcher
        added, back = 0, self.put_titles_back_on_today(wanted + [ti for ti, _ in items])
        open_titles = [t["title"].lower() for t in self.data["tasks"] if not t["done"]]
        for ti, mi in items:
            if any(SequenceMatcher(None, ti.lower(), o).ratio() >= 0.85 for o in open_titles):
                continue
            open_titles.append(ti.lower())
            self.data["tasks"].append(new_task(ti, mi))
            added += 1
        notes = []
        if added:
            notes.append(f"Added {added} to Today.")
        if back:
            notes.append(f"Put {len(back)} back on Today.")
        if added or back:
            self.save_data()
            self.render_tasks()
            if hasattr(self, "projects_page"):
                self.projects_page.refresh()
        elif re.search(r"\b(add|added|adding|created?|creating|put|listed|on your list)\b", reply, re.I):
            notes.append("Nothing was added to your list this time. Try asking again, "
                         "or type the tasks on Today.")
        if notes:
            reply = (reply + " " if reply else "") + "(" + " ".join(notes) + ")"
        self.chat_add("Hermes", reply or "Done.")
        self.notify("Hermes replied", reply or "Done.", "hermes-chat", "/#chat")
        self.add_chat_events(data.get("events", []) if isinstance(data, dict) else [])

    def add_chat_events(self, raw):
        from calendar_view import CATEGORIES
        items = []
        for it in raw if isinstance(raw, list) else []:
            try:
                when = datetime.fromisoformat(str(it["start"]).replace("T", " ")[:16])
                mins = int(it.get("minutes") or 60)
                cat = str(it.get("category", "")).lower()
                items.append((str(it["title"]).strip()[:120], when, max(5, min(mins, 600)),
                              cat if cat in CATEGORIES else ""))
                if cat in CATEGORIES:
                    import calendar_view as cv
                    self.data.setdefault("event_cats", {})[str(it["title"]).strip().lower()] = cat
                    cv.SAVED_CATS[str(it["title"]).strip().lower()] = cat
                    self.save_data()
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
        if not items:
            return
        job = BatchEventsJob(items)
        self._batch_job = self._keep(job)
        self.statusBar().showMessage(f"Hermes is adding {len(items)} event(s) to your calendar…")

        def finished(n, errs):
            self.chat_add("Hermes", f"Added {n} event(s) to your calendar."
                          + (" Problems: " + "; ".join(errs) if errs else ""))
            self.statusBar().showMessage("Calendar updated", 4000)
            self.load_calendar_range(*self.cal_view.visible_range())
        job.done.connect(finished)
        job.start()

    # ---------- calendar ----------
    def create_calendar_panel(self):
        self.calendar_events = []
        self.cal_view = CalendarView()
        self.cal_view.range_changed.connect(self.load_calendar_range)
        self.cal_view.add_requested.connect(self.add_calendar_event)
        self.cal_view.event_clicked.connect(self.event_options)
        QTimer.singleShot(200, lambda: not getattr(self, "_closed", False)
                          and self.load_calendar_range(*self.cal_view.visible_range()))
        self.cal_refresh = QTimer(self)
        self.cal_refresh.timeout.connect(lambda: self.load_calendar_range(*self.cal_view.visible_range()))
        self.cal_refresh.start(5 * 60 * 1000)
        return self.cal_view

    def _keep(self, job):
        """Hold a reference to a running QThread until it has fully stopped.

        Dropping the last reference to a running QThread makes Qt abort the whole app."""
        self._jobs = _RUNNING_JOBS  # module level, so a job never dies with a window
        _RUNNING_JOBS.add(job)
        job.finished.connect(lambda j=job: (j.wait(), _RUNNING_JOBS.discard(j)))
        return job

    def wait_for_workers(self, ms=5000):
        """Let background threads finish (used on quit and by tests)."""
        threads = list(getattr(self, "_jobs", ()))
        for t in (getattr(self.weather, "_thread", None), self.current_job):
            if t is not None:
                threads.append(t)
        for t in threads:
            try:
                if t.isRunning():
                    t.wait(ms)
            except RuntimeError:  # already deleted
                pass

    def load_calendar_range(self, start, end):
        job = RangeJob(start, end)
        self._range_job = self._keep(job)
        self.cal_view.note.setText("Loading…")

        def loaded(ev, job=job):
            if job is not self._range_job:  # a newer range was asked for meanwhile
                return
            self.calendar_events = ev
            self.cal_view.set_events(ev, "")
            self.categorize_new_events(ev)
        job.done.connect(loaded)
        job.failed.connect(lambda msg: self.cal_view.set_events(
            self.cal_view.events, "Calendar unavailable: " + msg[:100]))
        job.start()

    def categorize_new_events(self, events):
        """Ask Hermes to pick a category for event titles it hasn't seen; the answer is saved."""
        import calendar_view as cv
        saved = self.data.setdefault("event_cats", {})
        cv.SAVED_CATS.update(saved)
        if not hasattr(self, "_cat_pending"):
            self._cat_pending = set()
        todo = []
        for e in events:
            t = (e.get("summary", "") or "").strip()
            if not t or t.lower() in saved or t.lower() in self._cat_pending or cv.CAT_RE.search(e.get("description", "") or ""):
                continue
            if t.lower() not in [x.lower() for x in todo]:
                todo.append(t)
        todo = todo[:25]
        if not todo:
            return
        self._cat_pending.update(t.lower() for t in todo)
        from hermes_client import categorize_prompt
        self.enqueue("categorize", categorize_prompt(todo), todo)

    def apply_categories(self, data, titles):
        import calendar_view as cv
        cats = data.get("categories", {}) if isinstance(data, dict) else {}
        lower = {str(k).strip().lower(): str(v).strip().lower() for k, v in cats.items()}
        saved = self.data.setdefault("event_cats", {})
        for t in titles or []:
            c = lower.get(t.lower())
            if c in cv.CATEGORIES:
                saved[t.lower()] = c
            self._cat_pending.discard(t.lower())
        cv.SAVED_CATS.update(saved)
        self.save_data()
        self.cal_view.set_events(self.cal_view.events, "")

    def event_options(self, e):
        """Click an event: show its details with a Delete option."""
        eid = e.get("id")
        title = e.get("summary", "(no title)")
        box = QMessageBox(QMessageBox.Icon.NoIcon, "Calendar event", title, parent=self)
        try:
            from calendar_view import parse, fmt
            sd, ed, allday = parse(e)
            box.setInformativeText(sd.strftime("%a %b %d") + ("  (all day)" if allday else "  " + fmt(sd) + " – " + fmt(ed)))
        except Exception:
            pass
        delete = box.addButton("Delete event", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not delete or not eid:
            return
        if QMessageBox.question(self, "Delete event", f"Delete \"{title}\" from Google Calendar? This can't be undone.",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        job = DeleteEventJob(eid)
        self._del_job = self._keep(job)
        self.statusBar().showMessage("Deleting event…")
        job.done.connect(lambda: (self.statusBar().showMessage("Event deleted", 4000),
                                  self.load_calendar_range(*self.cal_view.visible_range())))
        job.failed.connect(lambda m: self.statusBar().showMessage("Could not delete event: " + m[:90], 8000))
        job.start()

    def add_calendar_event(self, default=None):
        dlg = QDialog(self)
        dlg.setWindowTitle("New Event")
        form = QFormLayout(dlg)
        form.setContentsMargins(22, 20, 22, 18)
        form.setSpacing(10)
        title = QLineEdit()
        title.setPlaceholderText("Title")
        day = QDateEdit(QDate(default.year, default.month, default.day) if default else QDate.currentDate())
        day.setCalendarPopup(True)
        start = QTimeEdit(QTime(default.hour, 0) if default else QTime(QTime.currentTime().hour() + 1 if QTime.currentTime().hour() < 23 else 23, 0))
        mins = QSpinBox()
        mins.setRange(5, 600)
        mins.setSingleStep(15)
        mins.setValue(60)
        mins.setSuffix(" min")
        form.addRow("Title", title)
        form.addRow("Date", day)
        form.addRow("Starts", start)
        form.addRow("Duration", mins)
        from calendar_view import CATEGORIES, category_of
        cat = QComboBox()
        cat.addItem("Automatic (Hermes decides)", "")
        for c in CATEGORIES:
            cat.addItem(c.capitalize(), c)
        form.addRow("Category", cat)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Add")
        bb.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() != QDialog.DialogCode.Accepted or not title.text().strip():
            return
        d, t = day.date(), start.time()
        when = datetime(d.year(), d.month(), d.day(), t.hour(), t.minute())
        chosen = cat.currentData()
        if chosen:
            self.data.setdefault("event_cats", {})[title.text().strip().lower()] = chosen
            import calendar_view as cv
            cv.SAVED_CATS[title.text().strip().lower()] = chosen
            self.save_data()
        job = CreateEventJob(title.text().strip(), when, mins.value(), chosen)
        self._event_job = self._keep(job)
        self.statusBar().showMessage("Adding event…")
        job.done.connect(lambda: (self.statusBar().showMessage("Event added to Google Calendar", 4000),
                                  self.load_calendar_range(*self.cal_view.visible_range())))
        job.failed.connect(lambda m: self.statusBar().showMessage("Could not add event: " + m[:90], 8000))
        job.start()

    def sync_google_calendar(self, *args, then=None):
        """Refresh the calendar view; if then is given, call it with today's events."""
        self.load_calendar_range(*self.cal_view.visible_range())
        if not then:
            return
        job = CalendarJob()
        self._cal_job = self._keep(job)
        job.done.connect(then)
        job.failed.connect(lambda msg: (self.statusBar().showMessage("Calendar: " + msg[:80], 6000), then([])))
        job.start()

    # ---------- focus timer + companion orb ----------
    def create_pomodoro_panel(self):
        frame, lay = card()
        lay.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel("Focus")
        title.setObjectName("title2")
        seg, self.mode_buttons, _g = segmented(("Focus", "Break"))
        self.mode_buttons["Focus"].setChecked(True)
        self.mode_buttons["Focus"].clicked.connect(lambda: self.pomodoro_mode != "work" and self.toggle_pomodoro_mode())
        self.mode_buttons["Break"].clicked.connect(lambda: self.pomodoro_mode != "break" and self.toggle_pomodoro_mode())
        self.mode_btn = self.mode_buttons["Break"]
        top.addWidget(title)
        top.addStretch()
        top.addWidget(seg)
        lay.addLayout(top)

        # the companion orb
        self.pet = PetWidget(pet_id=self.data.get("pet_color", "Blue"),
                             character=self.data.get("pet_character", "orb"))
        self.pet.character_changed.connect(self.set_pet_character)
        self.pet.setMinimumHeight(250)
        self.pet.color_changed.connect(self.set_pet_color)
        lay.addWidget(self.pet, 1)

        self.mode_label = QLabel(f"{POMODORO_WORK_DURATION_MINUTES}-minute focus session")
        self.mode_label.setObjectName("caption")
        self.mode_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.timer_label = QLabel(self.fmt(self.remaining))
        self.timer_label.setObjectName("timer")
        self.timer_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.timer_progress = ProgressLine()
        self.timer_progress.hide()  # the ring around the orb shows progress now
        self.focus_label = QLabel("")
        self.focus_label.setObjectName("focusLabel")
        self.focus_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.focus_label.setWordWrap(True)
        lay.addWidget(self.timer_label)
        lay.addWidget(self.timer_progress)
        lay.addWidget(self.mode_label)
        lay.addWidget(self.focus_label)

        row = QHBoxLayout()
        row.setSpacing(10)
        reset = QPushButton("Reset")
        reset.setObjectName("round")
        reset.setFixedHeight(44)
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self.reset_timer)
        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("roundPrimary")
        self.start_btn.setFixedHeight(44)
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.setToolTip("Start / pause (Ctrl+Enter)")
        self.start_btn.clicked.connect(self.toggle_timer)
        row.addWidget(reset, 1)
        row.addWidget(self.start_btn, 2)
        lay.addLayout(row)

        sep = QFrame()
        sep.setObjectName("hline")
        lay.addWidget(sep)
        self.watch_box = Switch("Nudge me if I drift off-task")
        self.watch_box.setChecked(bool(self.data.get("watch_enabled", False)))
        self.watch_box.toggled.connect(self.on_watch_toggled)
        lay.addWidget(self.watch_box)
        report_btn = QPushButton("Today's app usage")
        report_btn.setObjectName("plain")
        report_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        report_btn.setStyleSheet("text-align: left; padding-left: 0;")
        report_btn.clicked.connect(self.show_usage_report)
        lay.addWidget(report_btn)

        self.hermes_says = QLabel("After each session Hermes will ask what you got done.")
        self.hermes_says.setObjectName("caption")
        self.hermes_says.setWordWrap(True)
        lay.addWidget(self.hermes_says)

        self.pet.start_media_watching()
        return frame

    @staticmethod
    def fmt(seconds):
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def mode_seconds(self):
        mins = POMODORO_WORK_DURATION_MINUTES if self.pomodoro_mode == "work" else POMODORO_BREAK_DURATION_MINUTES
        return mins * 60

    def update_timer_display(self):
        self.timer_label.setText(self.fmt(max(self.remaining, 0)))
        total = self.mode_seconds()
        frac = 1 - self.remaining / total if total else 0
        self.timer_progress.set_progress(frac, "accent" if self.pomodoro_mode == "work" else "teal")
        started = self.pomo_timer.isActive() or self.remaining < total
        self.pet.set_progress(frac if started else None)  # ring around the orb

    def toggle_timer(self):
        if self.pomo_timer.isActive():
            self.pomo_timer.stop()
            self.start_btn.setText("Resume")
            self.break_focus_streak()
            self.pet._focus_active = False
            self.pet._break_active = False
            self.pet.set_state("paused")
        else:
            self.pomo_timer.start(1000)
            self.update_timer_display()
            self.start_btn.setText("Pause")
            if self.pomodoro_mode == "work":
                self.pet._focus_active = True
                self.pet._break_active = False
                self.sync_focus_pet()
            else:
                self.pet._focus_active = False
                self.pet._break_active = True
                self.pet.set_state("break")

    def break_focus_streak(self):
        self._unbroken_secs = 0
        self.pet.set_context(focus_minutes=0)

    def reset_timer(self):
        if 0 < self.remaining < self.mode_seconds() and self.pomodoro_mode == "work":
            self.break_focus_streak()  # reset by hand mid-session (not the natural end of one)
        self.pomo_timer.stop()
        self._session_total = 0
        if self._session_secs:  # time already worked counts even if the session is reset
            self.flush_focus()
            self.save_data()
        self.remaining = self.mode_seconds()
        self.update_timer_display()
        self.start_btn.setText("Start")
        self.pet._focus_active = False
        self.pet._break_active = False
        self.pet.set_state("idle" if self.pomodoro_mode == "work" else "break")

    def play_chime(self, mode="work"):
        """Play a short chime when a timer ends (rising = work done, falling = break over)."""
        notes = [(660, 180), (880, 180), (1175, 380)] if mode == "work" else [(1175, 180), (880, 180), (660, 380)]
        def run():
            try:
                import winsound
                for f, ms in notes * 2:
                    winsound.Beep(f, ms)
            except Exception:
                QApplication.beep()
        import threading
        threading.Thread(target=run, daemon=True).start()

    def record_focus_time(self, task_id, seconds):
        task = self.find_task(task_id)
        if not task or seconds <= 0:
            return
        task.setdefault("actual_seconds", int(task.get("actual_minutes", 0)) * 60)
        end = datetime.now().replace(microsecond=0)
        start = end.timestamp() - seconds
        # the focus log is what calibrated estimates (Replan) learn from
        log = self.data.setdefault("focus_log", [])
        record_focus(task, log, seconds, datetime.fromtimestamp(start).isoformat(), end.isoformat())
        del log[:-500]
        task["actual_minutes"] = round(task["actual_seconds"] / 60)
        self.projects_page.refresh()

    def flush_focus(self, task_id=None):
        """Log the focus seconds counted so far this session (for one task, or all of them)."""
        ids = [task_id] if task_id else list(self._session_secs)
        for tid in ids:
            secs = self._session_secs.pop(tid, 0)
            if secs:
                self.record_focus_time(tid, secs)

    def tick(self):
        if self.pomodoro_mode == "work":
            # Credit each second to the task being worked on now, so a task finished or switched
            # mid-session keeps its time (it used to be logged only when the full 25 minutes ended).
            tid = self.current_task_id()
            if tid:
                self._session_secs[tid] = self._session_secs.get(tid, 0) + 1
            self._session_total += 1
            self._unbroken_secs += 1
            if self._unbroken_secs % 15 == 0:
                self.pet.set_context(focus_minutes=self._unbroken_secs / 60)
        self.remaining -= 1
        self.update_timer_display()
        if self.remaining <= 0:
            self.pomo_timer.stop()
            if self.pomodoro_mode == "work":
                # a finished session always counts in full: top up the task on screen if seconds went uncounted
                short = POMODORO_WORK_DURATION_MINUTES * 60 - self._session_total
                tid = self.current_task_id()
                if short > 0 and tid:
                    self._session_secs[tid] = self._session_secs.get(tid, 0) + short
            self.play_chime(self.pomodoro_mode)
            finished = self.pomodoro_mode
            self.toggle_pomodoro_mode()
            if finished == "work":
                self.data["sessions"] += 1
                rec = self.day_record()
                rec["sessions"] = self.data["sessions"]
                rec["focus_minutes"] += POMODORO_WORK_DURATION_MINUTES
                self.flush_focus()  # usually already done by reset_timer; harmless twice
                now =datetime.now().replace(microsecond=0).isoformat()
                self.data.setdefault("checkin", {})["last_focus_end"] = now
                ag = self.active_group()
                if ag:  # focus time per group, for the Daily Review
                    label = fg.group_label(self.data, ag["project_id"], ag["group_id"])
                    per = rec.setdefault("group_minutes", {})
                    per[label] = per.get(label, 0) + POMODORO_WORK_DURATION_MINUTES
                    self.data["group_last_worked"][fg.group_key(ag["project_id"], ag["group_id"])] = now
                self.save_data()
                self.render_tasks()
                self.statusBar().showMessage("Session done — time for a break!", 8000)
                self.notify("Focus session done 🎉", "Time for a break. What did you get done?", "hermes-timer")
                QTimer.singleShot(0, self.ask_what_was_done)
            else:
                self.statusBar().showMessage("Break over — back to work!", 8000)
                self.notify("Break's over", "Ready for the next focus session?", "hermes-timer")
                self.pet.set_state("alert", "Break over. Back to work when you're ready.")

    def on_watch_toggled(self, on):
        self.watcher.set_enabled(on)
        self.save_data()

    def show_nudge(self, msg):
        self.pet.set_state("alert", f"Back to work! {msg}")
        self.break_focus_streak()
        self.pet.set_context(nudge=True)  # the lamp moth flickers and dims
        QApplication.beep()
        box = QMessageBox(QMessageBox.Icon.Information, "Hermes: back to it", msg, parent=self)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        box.setModal(False)
        box.show()
        self.hermes_says.setText(msg)

    def show_usage_report(self):
        usage = self.data.get("activity", {}).get(date.today().isoformat(), {})
        if not usage:
            QMessageBox.information(self, "Today's app usage", "Nothing logged yet. Turn on the nudge option first.")
            return
        lines = [f"{app}: {secs // 3600}h {secs % 3600 // 60}m" if secs >= 3600 else f"{app}: {secs // 60}m"
                 for app, secs in sorted(usage.items(), key=lambda kv: -kv[1])[:12] if secs >= 60]
        QMessageBox.information(self, "Today's app usage", "\n".join(lines) or "Under a minute so far.")

    def ask_what_was_done(self):
        """Ask (without blocking) what got done. The Mac web page can answer it too."""
        if getattr(self, "_answer_dialog", None):
            return
        dlg = QInputDialog(self)
        dlg.setWindowTitle("Session complete")
        dlg.setLabelText("Nice work! What did you get done in that session?")
        dlg.setOption(QInputDialog.InputDialogOption.UsePlainTextEditForTextInput, True)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.accepted.connect(lambda: self.answer_session(dlg.textValue()))
        dlg.finished.connect(lambda _r: setattr(self, "_answer_dialog", None))
        self._answer_dialog = dlg
        dlg.open()

    def answer_session(self, text):
        dlg = getattr(self, "_answer_dialog", None)
        self._answer_dialog = None
        if dlg is not None and dlg.isVisible():
            dlg.done(0)
        text = (text or "").strip()
        if not text:
            return
        self.hermes_says.setText("Hermes is thinking about what's next…")
        self.enqueue("after", after_session_prompt(text, self.data["tasks"]))

    def apply_after_session(self, data):
        tasks = self.data["tasks"]
        for ref in data.get("completed", []):
            t = self.find_task(str(ref))
            if t:
                t["done"] = True
                self.note_task_done(t["title"])
        have = {t["title"].lower() for t in tasks}
        for title, m in self.clean_items({"tasks": data.get("new_tasks", [])}):
            if title.lower() not in have:
                tasks.append(new_task(title, m))
                have.add(title.lower())
        nxt = str(data.get("next", "")).strip()
        target = self.find_task(nxt) or next(
            (t for t in tasks if t["title"].lower() == nxt.lower() and not t["done"]), None)
        if target and not target["done"]:
            self.focus_label.setText(f"Up next: {target['title']}")
        self.save_data()
        self.render_tasks()
        if target and not target["done"]:
            for i in range(self.tasks_list.count()):
                if self.tasks_list.item(i).data(Qt.ItemDataRole.UserRole) == target["id"]:
                    self.tasks_list.setCurrentRow(i)
        self.hermes_says.setText(str(data.get("message", "")).strip() or "List updated.")

    def toggle_pomodoro_mode(self):
        """Switch between work and break; stops the clock and loads the new length."""
        self.pomodoro_mode = "break" if self.pomodoro_mode == "work" else "work"
        work = self.pomodoro_mode == "work"
        self.mode_buttons["Focus" if work else "Break"].setChecked(True)
        self.mode_label.setText(f"{POMODORO_WORK_DURATION_MINUTES}-minute focus session" if work
                                else f"{POMODORO_BREAK_DURATION_MINUTES}-minute break")
        self.reset_timer()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast.reposition()

    def showEvent(self, e):
        super().showEvent(e)
        self.apply_titlebar()

    def closeEvent(self, e):
        if getattr(self, "tray", None) is not None and not getattr(self, "_quitting", False):
            # keep running in the tray so the Mac can still connect
            e.ignore()
            self.hide()
            if not self.data.get("tray_hint_shown"):
                self.data["tray_hint_shown"] = True
                self.write_local()
                self.tray.showMessage("Hermes is still running",
                                      "It stays in the tray so your Mac can connect. Right-click the icon to quit.")
            return
        if self.web is not None:
            self.web.stop()
        self._closed = True  # really closing (not hiding to the tray): stop every repeating check
        if self._session_secs:  # keep the minutes worked in a session that is cut short by quitting
            self.flush_focus()
            self.save_data()
        for name in ("pomo_timer", "sync_timer", "review_timer", "checkin_timer", "cal_refresh"):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.stop()
        self.pet.stop_media_watching()
        self.queue.clear()
        if self.current_job is not None:
            self.current_job.cancel()
            self.current_job.wait(2000)  # a stuck Hermes call is abandoned after 2s
        self.weather.close()
        super().closeEvent(e)


class HermeProductivityApp:
    """Main application entry point."""

    def __init__(self):
        self.app = QApplication(sys.argv)
        self.app.setStyle("Fusion")
        self.app.setApplicationName("Hermes")
        theme.apply(self.app)
        try:  # follow the system light/dark setting live
            self.app.styleHints().colorSchemeChanged.connect(lambda *_: theme.apply(self.app))
        except AttributeError:
            pass
        w = self.main_window = ProductivityMainWindow()
        w.setup_tray()
        if w.tray is not None:
            self.app.setQuitOnLastWindowClosed(False)  # closing the window keeps it in the tray
        if w.data.get("web_enabled", True):
            w.enable_web(True)
        if "--minimized" not in sys.argv or w.tray is None:
            w.show()

    def run(self):
        sys.exit(self.app.exec())


if __name__ == "__main__":
    HermeProductivityApp().run()
