"""Desktop widgets for the research features: the deadline dialog, the Reading list and Run log tabs
on the Projects page, and the Weekly Review page. The rules live in research.py and the actions in
research_host.py, which the web page uses as well."""
from __future__ import annotations

from datetime import date, timedelta
from html import escape

from PyQt6.QtCore import QDate, Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QFont
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

import research as rs
import theme
from review_view import StatTile, fmt_minutes

STATUS_MARK = {"to_read": "○", "reading": "◐", "read": "●"}


def _qdate(iso):
    d = rs._date(iso) or date.today()
    return QDate(d.year, d.month, d.day)


def _iso(qd: QDate):
    return date(qd.year(), qd.month(), qd.day()).isoformat()


def deadline_html(st):
    """One line for the Projects page: the countdown, red when behind."""
    if not st:
        return ""
    colour = {"behind": "red", "past": "red", "done": "green"}.get(st["status"], "secondary")
    days = st["days_left"]
    count = ("today" if days == 0 else f"in {days} day{'s' if days != 1 else ''}" if days > 0
             else f"{-days} day{'s' if days != -1 else ''} ago")
    head = f'<b style="color:{theme.C[colour]}">⚑ {escape(st["headline"])}</b> · <span>{count}</span>'
    if st["status"] == "behind":
        head += f'<br><span style="color:{theme.C["red"]}">Behind: {escape("; ".join(st["reasons"]))}.</span>'
    return head


# ---------------------------------------------------------------------------- dialogs
class DeadlineDialog(QDialog):
    def __init__(self, parent, project):
        super().__init__(parent)
        self.setWindowTitle("Project deadline")
        self.setMinimumWidth(380)
        dl = project.get("deadline") or {}
        self.enabled = QCheckBox("This project has a hard deadline")
        self.enabled.setChecked(bool(dl))
        self.when = QDateEdit(_qdate(dl.get("date")) if dl else QDate.currentDate().addDays(42))
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("ddd MMM d, yyyy")
        self.label = QLineEdit(dl.get("label", ""))
        self.label.setPlaceholderText("What is due, e.g. LPSC abstract, thesis chapter 2")
        self.label.setMaxLength(80)
        hint = QLabel("Hermes plans backward from this date: how much is left, how many hours a week that "
                      "needs, and a warning when you fall behind.")
        hint.setWordWrap(True)
        hint.setObjectName("caption")
        for w in (self.when, self.label):
            w.setEnabled(self.enabled.isChecked())
            self.enabled.toggled.connect(w.setEnabled)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form = QFormLayout(self)
        form.addRow(self.enabled)
        form.addRow("Due", self.when)
        form.addRow("What", self.label)
        form.addRow(hint)
        form.addRow(buttons)

    def values(self):
        if not self.enabled.isChecked():
            return "", ""
        return _iso(self.when.date()), self.label.text().strip()


class RunDialog(QDialog):
    def __init__(self, parent, run=None):
        super().__init__(parent)
        run = run or {}
        self.setWindowTitle("Edit log entry" if run.get("id") else "Log a run")
        self.setMinimumWidth(520)
        self.day = QDateEdit(_qdate(run.get("date")))
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("ddd MMM d, yyyy")
        self.what = QLineEdit(run.get("what", ""))
        self.what.setPlaceholderText("What you ran, e.g. CRISM atmospheric correction, scene FRT0000A1B2")
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.params = QPlainTextEdit(run.get("params", ""))
        self.params.setPlaceholderText("Settings, one per line\nbinning = 2\nfilter = median 5x5\nsoftware = CAT 7.4")
        self.params.setFont(mono)
        self.params.setMinimumHeight(110)
        self.result = QPlainTextEdit(run.get("result", ""))
        self.result.setPlaceholderText("What came out, and whether it worked")
        self.result.setMaximumHeight(90)
        self.output = QLineEdit(run.get("output", ""))
        self.output.setPlaceholderText("Output folder or file")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        out_row = QHBoxLayout()
        out_row.addWidget(self.output, 1)
        out_row.addWidget(browse)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form = QFormLayout(self)
        form.addRow("Date", self.day)
        form.addRow("What", self.what)
        form.addRow("Settings", self.params)
        form.addRow("Result", self.result)
        form.addRow("Output", out_row)
        form.addRow(buttons)

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Output folder", self.output.text() or "")
        if folder:
            self.output.setText(folder)

    def accept(self):
        if self.what.text().strip():
            super().accept()

    def values(self):
        return {"date": _iso(self.day.date()), "what": self.what.text(), "params": self.params.toPlainText(),
                "result": self.result.toPlainText(), "output": self.output.text(), "draft": False}


class DraftRunsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Draft log entries with Hermes")
        self.setMinimumWidth(500)
        self.day = QDateEdit(QDate.currentDate())
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("ddd MMM d, yyyy")
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Paste or type the day's notes: what you ran, settings, what happened.\n"
                                      "Hermes also uses the focus sessions and tasks finished that day.")
        self.notes.setMinimumHeight(160)
        hint = QLabel("Hermes copies settings exactly as written. Drafts are marked until you confirm them.")
        hint.setObjectName("caption")
        hint.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Draft")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form = QFormLayout(self)
        form.addRow("Day", self.day)
        form.addRow("Notes", self.notes)
        form.addRow(hint)
        form.addRow(buttons)

    def values(self):
        return self.notes.toPlainText(), _iso(self.day.date())


# ---------------------------------------------------------------------------- reading list
class ReadingPanel(QWidget):
    """A project's papers: paste a DOI, arXiv ID or link; Hermes fills in the details and a summary."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self._paper_id = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 8, 0, 0)
        add_row = QHBoxLayout()
        self.ref = QLineEdit()
        self.ref.setPlaceholderText("Paste a DOI, arXiv ID or link (or type a title) and press Enter")
        self.ref.returnPressed.connect(self.add)
        add = QPushButton("Add paper")
        add.setObjectName("primary")
        add.clicked.connect(self.add)
        self.filter = QComboBox()
        for label, value in (("All papers", ""), ("To read", "to_read"), ("Reading", "reading"), ("Read", "read")):
            self.filter.addItem(label, value)
        self.filter.currentIndexChanged.connect(lambda _i: self.refresh())
        add_row.addWidget(self.ref, 1)
        add_row.addWidget(add)
        add_row.addWidget(self.filter)
        v.addLayout(add_row)

        # the list above the details, so the buttons get the full width in a small window
        body = QVBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumHeight(90)
        self.list.setMaximumHeight(170)
        self.list.currentItemChanged.connect(lambda cur, _prev: self._select(cur))
        body.addWidget(self.list)
        right = QVBoxLayout()
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setOpenExternalLinks(True)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.detail)
        right.addWidget(scroll, 2)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Your notes on this paper")
        self.notes.setMaximumHeight(110)
        right.addWidget(self.notes)
        buttons = QHBoxLayout()
        self.read_btn = QPushButton("Start reading")
        self.read_btn.setToolTip("Adds a timed “Read:” task on Today, so the time counts")
        self.read_btn.clicked.connect(self.start_reading)
        self.status = QComboBox()
        for s in rs.PAPER_STATUSES:
            self.status.addItem(rs.STATUS_LABELS[s], s)
        self.status.activated.connect(lambda _i: self.set_status())
        self.save_notes_btn = QPushButton("Save notes")
        self.save_notes_btn.clicked.connect(self.save_notes)
        self.summ_btn = QPushButton("Summarise again")
        self.summ_btn.clicked.connect(self.summarise)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setObjectName("danger")
        self.remove_btn.clicked.connect(self.remove)
        for b in (self.read_btn, self.status, self.save_notes_btn, self.summ_btn):
            buttons.addWidget(b)
        buttons.addStretch()
        buttons.addWidget(self.remove_btn)
        right.addLayout(buttons)
        body.addLayout(right, 1)
        v.addLayout(body, 1)

    def project(self):
        return self.window.current_project()

    def paper(self):
        return rs.find_paper(self.project(), self._paper_id)

    def refresh(self):
        project = self.project()
        papers = (project or {}).get("papers", [])
        want = self.filter.currentData()
        shown = [p for p in papers if not want or p.get("status") == want]
        self.list.blockSignals(True)
        self.list.clear()
        current = None
        for p in shown:
            busy = " …" if p.get("lookup") in ("pending", "summarising") else ""
            cite = rs.citation(p)
            item = QListWidgetItem(f"{STATUS_MARK.get(p.get('status'), '○')}  {rs.paper_label(p)}"
                                   + (f"  —  {cite}" if cite else "") + busy)
            item.setData(Qt.ItemDataRole.UserRole, p["id"])
            item.setToolTip(rs.paper_label(p))
            self.list.addItem(item)
            if p["id"] == self._paper_id:
                current = item
        if current is None and self.list.count():
            current = self.list.item(0)
        self.list.setCurrentItem(current)
        self.list.blockSignals(False)
        counts = {s: sum(1 for p in papers if p.get("status") == s) for s in rs.PAPER_STATUSES}
        self.ref.setEnabled(project is not None)
        self._select(current, counts)

    def _select(self, item, counts=None):
        self._paper_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        p = self.paper()
        for w in (self.read_btn, self.status, self.save_notes_btn, self.summ_btn, self.remove_btn, self.notes):
            w.setEnabled(p is not None)
        if not p:
            papers = (self.project() or {}).get("papers", [])
            self.detail.setText(
                f'<span style="color:{theme.C["secondary"]}">'
                + ("No papers here yet. Paste a DOI (10.1016/…), an arXiv ID (2401.01234) or a link above; Hermes "
                   "fetches the title, authors and abstract and writes a three-line summary."
                   if not papers else "Nothing with this status.") + "</span>")
            self.notes.clear()
            return
        sec = theme.C["secondary"]
        lines = [f'<div style="font-size:15px;font-weight:600">{escape(rs.paper_label(p))}</div>']
        meta = ", ".join(x for x in (", ".join(p.get("authors", [])[:6]) + (" et al." if len(p.get("authors", [])) > 6 else ""),
                                     p.get("venue", ""), p.get("year", "")) if x)
        if meta:
            lines.append(f'<div style="color:{sec}">{escape(meta)}</div>')
        if p.get("url"):
            lines.append(f'<div><a href="{escape(p["url"])}">{escape(p["url"])}</a></div>')
        state = p.get("lookup")
        if state == "pending":
            lines.append(f'<p style="color:{sec}">Looking it up…</p>')
        elif state == "summarising":
            lines.append(f'<p style="color:{sec}">Hermes is writing the summary…</p>')
        elif p.get("lookup_error"):
            lines.append(f'<p style="color:{theme.C["orange"]}">{escape(p["lookup_error"])}</p>')
        if p.get("summary"):
            lines.append("<p><b>Summary</b><br>" + "<br>".join(f"• {escape(s)}" for s in p["summary"]) + "</p>")
        if p.get("abstract"):
            lines.append(f'<p style="color:{sec}"><b>Abstract.</b> {escape(p["abstract"])}</p>')
        status_line = rs.STATUS_LABELS[p["status"]] + (f" on {p['read_on']}" if p.get("read_on") else "")
        t = self.window.find_task(p.get("task_id"))
        if t:
            status_line += f" · {t.get('actual_minutes', 0)} of {t.get('minutes') or rs.READ_MINUTES} min timed"
        lines.append(f'<p style="color:{sec}">{escape(status_line)} · added {escape(p.get("added", ""))}</p>')
        self.detail.setText("".join(lines))
        if not self.notes.hasFocus():
            self.notes.setPlainText(p.get("notes", ""))
        self.status.setCurrentIndex(max(0, self.status.findData(p.get("status"))))
        self.read_btn.setText("Keep reading" if t and not t.get("done") else "Start reading")
        self.summ_btn.setEnabled(state not in ("pending", "summarising"))

    def _guard(self, fn, *args):
        try:
            return fn(*args)
        except (KeyError, ValueError) as e:
            QMessageBox.information(self, "Reading list", str(e).strip("'\""))
            return None

    def add(self):
        project = self.project()
        text = self.ref.text().strip()
        if not project or not text:
            return
        paper = self._guard(self.window.add_paper, project["id"], text)
        if paper:
            self.ref.clear()
            self._paper_id = paper["id"]
            self.filter.setCurrentIndex(0)
            self.refresh()

    def start_reading(self):
        if self.paper() and self._guard(self.window.start_reading, self.project()["id"], self._paper_id):
            self.window.show_page("today")

    def set_status(self):
        if self.paper():
            self._guard(self.window.update_paper, self.project()["id"], self._paper_id,
                        {"status": self.status.currentData()})

    def save_notes(self):
        if self.paper():
            self._guard(self.window.update_paper, self.project()["id"], self._paper_id,
                        {"notes": self.notes.toPlainText()})
            self.window.statusBar().showMessage("Notes saved", 2500)

    def summarise(self):
        if self.paper():
            self._guard(self.window.summarise_paper, self.project()["id"], self._paper_id)

    def remove(self):
        p = self.paper()
        if p and QMessageBox.question(self, "Remove paper", f"Remove “{rs.paper_label(p)}” from the reading list?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self._guard(self.window.delete_paper, self.project()["id"], p["id"])
            self._paper_id = None
            self.refresh()


# ---------------------------------------------------------------------------- run log
class RunLogPanel(QWidget):
    """Experiment and run log: what you ran, with which settings, what came out, where it went."""

    RANGES = (("All time", None), ("Last 7 days", 7), ("Last 30 days", 30))

    def __init__(self, window):
        super().__init__()
        self.window = window
        self._run_id = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 8, 0, 0)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search what you ran, settings, results, folders")
        self.search.textChanged.connect(lambda _t: self.refresh())
        self.range = QComboBox()
        for label, days in self.RANGES:
            self.range.addItem(label, days)
        self.range.currentIndexChanged.connect(lambda _i: self.refresh())
        add = QPushButton("Log a run")
        add.setObjectName("primary")
        add.clicked.connect(self.add)
        self.draft_btn = QPushButton("✦ Draft from notes…")
        self.draft_btn.setToolTip("Hermes turns the day's notes into log entries for you to check")
        self.draft_btn.clicked.connect(self.draft)
        top.addWidget(self.search, 1)
        top.addWidget(self.range)
        top.addWidget(self.draft_btn)
        top.addWidget(add)
        v.addLayout(top)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Date", "What", "Result"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 110)
        self.tree.setColumnWidth(1, 300)
        self.tree.currentItemChanged.connect(lambda cur, _prev: self._select(cur))
        self.tree.itemDoubleClicked.connect(lambda _i, _c: self.edit())
        v.addWidget(self.tree, 3)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.detail.linkActivated.connect(self._open)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        v.addWidget(self.detail, 2)
        row = QHBoxLayout()
        self.confirm_btn = QPushButton("Confirm draft")
        self.confirm_btn.setObjectName("primary")
        self.confirm_btn.clicked.connect(self.confirm)
        self.edit_btn = QPushButton("Edit…")
        self.edit_btn.clicked.connect(self.edit)
        self.again_btn = QPushButton("Log again")
        self.again_btn.setToolTip("A new entry with the same settings and output folder")
        self.again_btn.clicked.connect(self.again)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setObjectName("danger")
        self.delete_btn.clicked.connect(self.delete)
        for b in (self.confirm_btn, self.edit_btn, self.again_btn):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(self.delete_btn)
        v.addLayout(row)

    def project(self):
        return self.window.current_project()

    def run(self):
        return rs.find_run(self.project(), self._run_id)

    def refresh(self):
        project = self.project()
        runs = rs.filter_runs((project or {}).get("runs", []), self.search.text(), self.range.currentData())
        self.tree.blockSignals(True)
        self.tree.clear()
        current = None
        for r in runs:
            item = QTreeWidgetItem([r["date"], ("Draft · " if r.get("draft") else "") + r["what"],
                                    r["result"].splitlines()[0][:120] if r["result"] else ""])
            item.setData(0, Qt.ItemDataRole.UserRole, r["id"])
            if r.get("draft"):
                for c in range(3):
                    item.setForeground(c, theme.qc("orange"))
            self.tree.addTopLevelItem(item)
            if r["id"] == self._run_id:
                current = item
        if current is None and self.tree.topLevelItemCount():
            current = self.tree.topLevelItem(0)
        self.tree.setCurrentItem(current)
        self.tree.blockSignals(False)
        busy = self.window.research_busy("run_draft", lambda c: (c or {}).get("project_id") == (project or {}).get("id"))
        self.draft_btn.setEnabled(project is not None and not busy)
        self.draft_btn.setText("Hermes is drafting…" if busy else "✦ Draft from notes…")
        self._select(current)

    def _select(self, item):
        self._run_id = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        r = self.run()
        for b in (self.edit_btn, self.again_btn, self.delete_btn):
            b.setEnabled(r is not None)
        self.confirm_btn.setVisible(bool(r and r.get("draft")))
        sec = theme.C["secondary"]
        if not r:
            total = len((self.project() or {}).get("runs", []))
            self.detail.setText(f'<span style="color:{sec}">' + (
                "No runs logged yet. Log each processing run or experiment with its settings, so you can "
                "answer “what did I do last week, and with which settings?”" if not total
                else "No runs match.") + "</span>")
            return
        out = r.get("output", "")
        parts = [f'<div style="font-weight:600">{escape(r["what"])}</div>',
                 f'<div style="color:{sec}">{escape(r["date"])}'
                 + (' · <span style="color:%s">draft from Hermes, check before confirming</span>' % theme.C["orange"]
                    if r.get("draft") else "") + "</div>"]
        if r.get("params"):
            parts.append('<p><b>Settings</b><pre style="font-family:Consolas,monospace;margin:4px 0">'
                         f'{escape(r["params"])}</pre></p>')
        if r.get("result"):
            parts.append(f"<p><b>Result</b><br>{escape(r['result']).replace(chr(10), '<br>')}</p>")
        if out:
            parts.append(f'<p><b>Output</b> <a href="open:{escape(out)}">{escape(out)}</a></p>')
        self.detail.setText("".join(parts))

    def _open(self, link):
        path = link[5:] if link.startswith("open:") else link
        url = QUrl(path) if "://" in path else QUrl.fromLocalFile(path)
        if not QDesktopServices.openUrl(url):
            self.window.statusBar().showMessage(f"Couldn't open {path}", 4000)

    def _guard(self, fn, *args):
        try:
            return fn(*args)
        except (KeyError, ValueError) as e:
            QMessageBox.information(self, "Run log", str(e).strip("'\""))
            return None

    def add(self, preset=None):
        project = self.project()
        if not project:
            return
        dlg = RunDialog(self, preset)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            run = self._guard(self.window.add_run, project["id"], dlg.values())
            if run:
                self._run_id = run["id"]
                self.refresh()

    def again(self):
        r = self.run()
        if r:
            self.add({"params": r.get("params", ""), "what": r.get("what", ""), "output": r.get("output", "")})

    def edit(self):
        r = self.run()
        if not r:
            return
        dlg = RunDialog(self, r)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._guard(self.window.update_run, self.project()["id"], r["id"], dlg.values())

    def confirm(self):
        r = self.run()
        if r:
            self._guard(self.window.update_run, self.project()["id"], r["id"], {"draft": False})

    def delete(self):
        r = self.run()
        if r and QMessageBox.question(self, "Delete log entry", f"Delete “{r['what']}” ({r['date']})?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self._guard(self.window.delete_run, self.project()["id"], r["id"])

    def draft(self):
        project = self.project()
        if not project:
            return
        dlg = DraftRunsDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            notes, day = dlg.values()
            self._guard(self.window.draft_runs, project["id"], notes, day)
            self.refresh()


# ---------------------------------------------------------------------------- weekly review
def _card(title):
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(20, 18, 20, 18)
    lay.setSpacing(10)
    t = QLabel(title)
    t.setObjectName("title2")
    t.setStyleSheet("font-size: 17px;")
    lay.addWidget(t)
    return f, lay


def _rich():
    lbl = QLabel("")
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.RichText)
    return lbl


class WeeklyReviewPage(QScrollArea):
    """Per-project progress for a week, projects that sat still, and what to push on next week."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.start = rs.week_start()
        self.error = ""
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("page")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        v = QVBoxLayout(page)
        v.setContentsMargins(32, 26, 32, 24)
        v.setSpacing(18)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        t = QLabel("Weekly Review")
        t.setObjectName("largeTitle")
        self.range_lbl = QLabel("")
        self.range_lbl.setObjectName("subtitle")
        titles.addWidget(t)
        titles.addWidget(self.range_lbl)
        head.addLayout(titles)
        head.addStretch()
        self.prev = QPushButton()
        self.prev.setObjectName("icon")
        self.prev.setToolTip("Previous week")
        self.prev.clicked.connect(lambda: self.go(-1))
        self.this_btn = QPushButton("This week")
        self.this_btn.clicked.connect(lambda: self.show_week(rs.week_start()))
        self.next = QPushButton()
        self.next.setObjectName("icon")
        self.next.setToolTip("Next week")
        self.next.clicked.connect(lambda: self.go(1))
        for b in (self.prev, self.this_btn, self.next):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            head.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(head)

        tiles = QGridLayout()
        tiles.setSpacing(12)
        self.t_focus, self.t_done = StatTile("Focus time"), StatTile("Tasks done")
        self.t_papers, self.t_runs = StatTile("Papers read"), StatTile("Runs logged")
        for i, tile in enumerate((self.t_focus, self.t_done, self.t_papers, self.t_runs)):
            tiles.addWidget(tile, 0, i)
        v.addLayout(tiles)

        cols = QHBoxLayout()
        cols.setSpacing(18)
        left = QVBoxLayout()
        left.setSpacing(18)
        proj_card, pl = _card("Projects this week")
        self.projects_lbl = _rich()
        pl.addWidget(self.projects_lbl)
        left.addWidget(proj_card)
        idle_card, il = _card("Quiet for 2+ weeks")
        self.idle_lbl = _rich()
        il.addWidget(self.idle_lbl)
        left.addWidget(idle_card)
        left.addStretch()
        cols.addLayout(left, 3)

        next_card, nl = _card("Next week")
        hint = QLabel("Hermes reads the week across your projects and picks what to push on next.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        nl.addWidget(hint)
        self.write_btn = QPushButton("Plan next week with Hermes")
        self.write_btn.setObjectName("primary")
        self.write_btn.setMinimumHeight(36)
        self.write_btn.clicked.connect(lambda: self.host.request_weekly_review(self.start))
        nl.addWidget(self.write_btn)
        self.status = QLabel("")
        self.status.setObjectName("caption")
        self.status.setWordWrap(True)
        nl.addWidget(self.status)
        self.result = _rich()
        nl.addWidget(self.result)
        self.add_btn = QPushButton("")
        self.add_btn.clicked.connect(self.add_steps)
        nl.addWidget(self.add_btn)
        nl.addStretch()
        cols.addWidget(next_card, 2)
        v.addLayout(cols)
        v.addStretch()
        self.setWidget(page)

    def go(self, weeks):
        self.show_week(self.start + timedelta(days=7 * weeks))

    def show_week(self, start):
        self.start = min(rs.week_start(start), rs.week_start())
        self.error = ""
        self.refresh()

    def refresh(self):
        s = rs.week_stats(self.host.data, self.start)
        self.prev.setIcon(theme.icon("left", theme.C["text"], 18))  # here, so a theme change recolours them
        self.next.setIcon(theme.icon("right", theme.C["text"], 18))
        self.range_lbl.setText(("This week, " if s["is_current"] else "Week of ") + s["label"])
        self.next.setEnabled(not s["is_current"])
        self.this_btn.setEnabled(not s["is_current"])
        tot = s["totals"]
        self.t_focus.set(fmt_minutes(tot["focus"]), f"across {sum(1 for r in s['projects'] if r['active'])} active project(s)")
        self.t_done.set(str(tot["tasks_done"]), "")
        self.t_papers.set(str(tot["papers_read"]), "")
        self.t_runs.set(str(tot["runs"]), "")
        sec, red, green = theme.C["secondary"], theme.C["red"], theme.C["green"]
        blocks = []
        for r in s["projects"]:
            bits = [fmt_minutes(r["focus"]) + " focus" if r["focus"] else "",
                    f"{r['tasks_done']} task{'s' if r['tasks_done'] != 1 else ''} done" if r["tasks_done"] else "",
                    f"{len(r['papers_read'])} paper{'s' if len(r['papers_read']) != 1 else ''} read" if r["papers_read"] else "",
                    f"{r['runs']} run{'s' if r['runs'] != 1 else ''} logged" if r["runs"] else ""]
            bits = [b for b in bits if b] or ["no activity this week"]
            dl = r["deadline"]
            dl_html = ""
            if dl:
                colour = red if dl["status"] in ("behind", "past") else green if dl["status"] == "done" else sec
                dl_html = f'<br><span style="color:{colour}">⚑ {escape(dl["headline"])}</span>'
            done = ", ".join(r["done"][:4])
            blocks.append(
                f'<div style="margin:6px 0 10px 0"><b>{escape(r["title"])}</b> '
                f'<span style="color:{sec}">· {" · ".join(bits)} · {r["open"]} open ({fmt_minutes(r["open_minutes"])})</span>'
                + (f'<br><span style="color:{sec}">Finished: {escape(done)}</span>' if done else "")
                + dl_html + "</div>")
        self.projects_lbl.setText("".join(blocks) or f'<span style="color:{sec}">No projects yet.</span>')
        if s["idle"]:
            self.idle_lbl.setText("".join(
                f'<div style="margin:3px 0">○ <b>{escape(r["title"])}</b> <span style="color:{sec}">— '
                + ("no activity recorded yet" if r["idle_days"] is None else f"last touched {r['idle_days']} days ago")
                + "</span></div>" for r in s["idle"])
                + f'<p style="color:{sec}">Restart them, or pause them on purpose so they stop nagging.</p>')
        else:
            self.idle_lbl.setText(f'<span style="color:{sec}">Every project moved in the last two weeks.</span>')

        busy = self.host.research_busy("weekly_review")
        review = s["review"]
        self.write_btn.setEnabled(not busy)
        self.write_btn.setText("Hermes is writing…" if busy else
                               "Rewrite the plan" if review else "Plan next week with Hermes")
        self.status.setText(self.error or ("Hermes is reading your week…" if busy else
                            f"Written {review['written']}" if review else ""))
        if review:
            parts = [f'<p style="font-size:14px">{escape(review["summary"])}</p>']
            for item in review.get("push", []):
                steps = "".join(f'<div style="margin:2px 0 2px 12px">+ {escape(x["title"])} '
                                f'<span style="color:{sec}">({x["minutes"]} min)</span></div>' for x in item["next"])
                parts.append(f'<p><b>Push on {escape(item["project"])}</b><br>'
                             f'<span style="color:{sec}">{escape(item["why"])}</span>{steps}</p>')
            if review.get("stalled"):
                parts.append(f'<p><b>Stalled</b><br>{escape(review["stalled"])}</p>')
            self.result.setText("".join(parts))
        self.result.setVisible(bool(review))
        missing = rs.missing_next_steps(self.host.data, review)
        self.add_btn.setText(f"Add {len(missing)} next step{'s' if len(missing) != 1 else ''} to the projects")
        self.add_btn.setVisible(bool(missing))

    def add_steps(self):
        self.host.add_weekly_steps(self.start)
        self.refresh()
