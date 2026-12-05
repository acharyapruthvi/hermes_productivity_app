"""Ramble -> project dialog: talk (or type) about a project, Hermes turns it into groups and tasks.

Non-modal. The state lives in the main window (window.ramble_state) so the web page sees the same thing
and a result that arrives after the dialog was closed can reopen it. Recording uses QtMultimedia at
16 kHz mono int16; faster-whisper runs in a QThread (see ramble.transcribe).
"""
from __future__ import annotations

import time

from PyQt6.QtCore import QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QComboBox, QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                             QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QStackedWidget,
                             QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import ramble
import theme

GROUP_ROLE = Qt.ItemDataRole.UserRole + 10


class TranscribeJob(QThread):
    """Runs faster-whisper on recorded audio off the GUI thread."""
    done = pyqtSignal(str)
    failed = pyqtSignal(str)
    status = pyqtSignal(str)

    def __init__(self, audio, model_name, parent=None):
        super().__init__(parent)
        self.audio, self.model_name = audio, model_name

    def run(self):
        try:
            if not ramble.model_downloaded(self.model_name):
                self.status.emit("Downloading the speech model (~500 MB, one time)…")
            ramble.get_model(self.model_name)
            self.status.emit("Transcribing…")
            self.done.emit(ramble.transcribe(self.audio, self.model_name))
        except Exception as e:  # noqa
            self.failed.emit(str(e)[:200] or "Couldn't transcribe that")


def _to_16k_mono(raw: bytes, fmt) -> "object":
    """Convert what the microphone gave us to 16 kHz mono float32 (when 16 kHz int16 mono wasn't supported)."""
    import numpy as np
    from PyQt6.QtMultimedia import QAudioFormat
    sf = fmt.sampleFormat()
    if sf == QAudioFormat.SampleFormat.Int16:
        a = np.frombuffer(raw[: len(raw) // 2 * 2], np.int16).astype(np.float32) / 32768
    elif sf == QAudioFormat.SampleFormat.Int32:
        a = np.frombuffer(raw[: len(raw) // 4 * 4], np.int32).astype(np.float32) / 2147483648
    elif sf == QAudioFormat.SampleFormat.Float:
        a = np.frombuffer(raw[: len(raw) // 4 * 4], np.float32).copy()
    else:  # UInt8
        a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    ch = max(1, fmt.channelCount())
    if ch > 1:
        a = a[: len(a) // ch * ch].reshape(-1, ch).mean(axis=1)
    rate = fmt.sampleRate() or ramble.SAMPLE_RATE
    if rate != ramble.SAMPLE_RATE and len(a):
        n = int(len(a) * ramble.SAMPLE_RATE / rate)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
    return a


class LevelMeter(QWidget):
    def __init__(self):
        super().__init__()
        self.level = 0.0
        self.setFixedSize(120, 8)

    def set_level(self, v):
        self.level = max(0.0, min(1.0, v))
        self.update()

    def paintEvent(self, _e):
        from PyQt6.QtGui import QPainter
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qc("fill"))
        p.drawRoundedRect(self.rect(), 4, 4)
        if self.level > 0:
            r = self.rect().adjusted(0, 0, -int(self.width() * (1 - self.level)), 0)
            p.setBrush(theme.qc("accent"))
            p.drawRoundedRect(r, 4, 4)


class RambleDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Ramble → project")
        self.setModal(False)
        self.resize(640, 560)
        self._source = None
        self._io = None
        self._buf = bytearray()
        self._fmt = None
        self._started = 0.0
        self._plan = None
        self._save_timer = QTimer(self, singleShot=True, interval=600, timeout=self._save_draft)
        self._tick = QTimer(self, interval=200, timeout=self._update_elapsed)
        self._answers_timer = QTimer(self, singleShot=True, interval=600, timeout=self._save_answers)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 16)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        # ---- page 1: talk / type
        p1 = QWidget()
        v = QVBoxLayout(p1)
        v.setContentsMargins(0, 0, 0, 0)
        head = QLabel("Talk about the project")
        head.setObjectName("title2")
        sub = QLabel("Ramble about what you want to do: the goal, what's done, what's left. "
                     "Hermes turns it into groups and tasks you can check before anything is saved.")
        sub.setWordWrap(True)
        sub.setObjectName("muted")
        v.addWidget(head)
        v.addWidget(sub)
        row = QHBoxLayout()
        row.addWidget(QLabel("Add to"))
        self.target = QComboBox()
        row.addWidget(self.target, 1)
        v.addLayout(row)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Type here, or press Record and talk…")
        self.text.textChanged.connect(lambda: self._save_timer.start())
        v.addWidget(self.text, 1)
        rec = QHBoxLayout()
        self.rec_btn = QPushButton("Record")
        self.rec_btn.setIcon(theme.icon("mic", theme.C["accent"], 16))
        self.rec_btn.clicked.connect(self.toggle_record)
        self.elapsed = QLabel("")
        self.elapsed.setObjectName("caption")
        self.meter = LevelMeter()
        rec.addWidget(self.rec_btn)
        rec.addWidget(self.meter)
        rec.addWidget(self.elapsed)
        rec.addStretch()
        v.addLayout(rec)
        self.note = QLabel("")
        self.note.setObjectName("caption")
        self.note.setWordWrap(True)
        v.addWidget(self.note)
        bottom = QHBoxLayout()
        self.spinner = QProgressBar()
        self.spinner.setRange(0, 0)
        self.spinner.setFixedSize(90, 6)
        self.spinner.setTextVisible(False)
        self.spinner.hide()
        self.busy_label = QLabel("")
        self.busy_label.setObjectName("caption")
        self.make_btn = QPushButton("Make it a project")
        self.make_btn.setObjectName("primary")
        self.make_btn.clicked.connect(self.make_project)
        close1 = QPushButton("Close")
        close1.clicked.connect(self.close)
        bottom.addWidget(self.spinner)
        bottom.addWidget(self.busy_label)
        bottom.addStretch()
        bottom.addWidget(close1)
        bottom.addWidget(self.make_btn)
        v.addLayout(bottom)
        self.stack.addWidget(p1)

        # ---- page 2: preview
        p2 = QWidget()
        v2 = QVBoxLayout(p2)
        v2.setContentsMargins(0, 0, 0, 0)
        self.preview_head = QLabel("Check the plan")
        self.preview_head.setObjectName("title2")
        v2.addWidget(self.preview_head)
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Project title")
        v2.addWidget(self.title_edit)
        self.desc_label = QLabel("")
        self.desc_label.setWordWrap(True)
        self.desc_label.setObjectName("muted")
        v2.addWidget(self.desc_label)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Task", "Minutes", "Priority", ""])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemChanged.connect(self._item_changed)
        v2.addWidget(self.tree, 1)
        self.questions = QLabel("")
        self.questions.setWordWrap(True)
        self.questions.setTextFormat(Qt.TextFormat.PlainText)
        qframe = QFrame()
        qframe.setObjectName("banner")
        ql = QVBoxLayout(qframe)
        ql.setContentsMargins(12, 8, 12, 8)
        ql.addWidget(self.questions)
        self.answers_layout = QVBoxLayout()
        ql.addLayout(self.answers_layout)
        self.answer_edits = []
        self.qframe = qframe
        v2.addWidget(qframe)

        refine = QFrame()
        refine.setObjectName("card")
        rv = QVBoxLayout(refine)
        rv.setContentsMargins(12, 10, 12, 10)
        rv.addWidget(QLabel("Anything else Hermes should know? (optional)"))
        self.edits_edit = QLineEdit()
        self.edits_edit.setPlaceholderText("For example: the deadline is Friday; merge the two plotting tasks")
        self.edits_edit.textChanged.connect(self._typed)
        rv.addWidget(self.edits_edit)
        rr = QHBoxLayout()
        self.update_btn = QPushButton("Update tasks")
        self.update_btn.setToolTip("Send your answers, note and edits to Hermes for a new version of the plan")
        self.update_btn.clicked.connect(self.update_plan)
        rr.addWidget(self.update_btn)
        self.undo_update_btn = QPushButton("Undo update")
        self.undo_update_btn.clicked.connect(self.undo_update)
        rr.addWidget(self.undo_update_btn)
        rr.addStretch(1)
        rv.addLayout(rr)
        self.preview_status = QLabel()
        self.preview_status.setWordWrap(True)
        self.preview_status.setObjectName("caption")
        rv.addWidget(self.preview_status)
        v2.addWidget(refine)

        b2 = QHBoxLayout()
        back = QPushButton("Back")
        back.clicked.connect(self.back)
        self.count_label = QLabel("")
        self.count_label.setObjectName("caption")
        self.create_btn = QPushButton("Create")
        self.create_btn.setObjectName("primary")
        self.create_btn.clicked.connect(self.create)
        b2.addWidget(back)
        b2.addWidget(self.count_label)
        b2.addStretch()
        b2.addWidget(self.create_btn)
        v2.addLayout(b2)
        self.stack.addWidget(p2)

        self.fill_targets()
        self.target.currentIndexChanged.connect(lambda *_: self._save_timer.start())
        st = window.ramble_state
        self._rev = st.get("rev", 0)
        self._set_text(st.get("transcript", ""), st.get("project_id", ""))
        if not ramble.whisper_available():
            self.rec_btn.setEnabled(False)
            self.note.setText(ramble.NO_WHISPER + " (typing works without it).")
        self.sync()

    # ---- targets
    def fill_targets(self):
        cur = self.target_id() if self.target.count() else ""
        self.target.blockSignals(True)
        self.target.clear()
        self.target.addItem("New project", "")
        for p in self.window.data.get("projects", []):
            self.target.addItem(p.get("title", "Project"), p["id"])
        self.target.blockSignals(False)
        self.set_target(cur)

    def target_id(self):
        return self.target.currentData() or ""

    def set_target(self, pid):
        i = self.target.findData(pid or "")
        self.target.setCurrentIndex(max(0, i))

    # ---- draft
    def _set_text(self, text, project_id):
        self.text.blockSignals(True)
        self.text.setPlainText(text or "")
        self.text.moveCursor(self.text.textCursor().MoveOperation.End)
        self.text.blockSignals(False)
        self.target.blockSignals(True)
        self.set_target(project_id)
        self.target.blockSignals(False)

    def _save_draft(self):
        self.window.ramble_text_changed(self.text.toPlainText(), self.target_id())

    # ---- recording
    def recording(self):
        return self._source is not None

    def toggle_record(self):
        if self.recording():
            self.stop_record()
        else:
            self.start_record()

    def start_record(self):
        from PyQt6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        dev = QMediaDevices.defaultAudioInput()
        if dev.isNull():
            self.note.setText("No microphone found. You can type instead.")
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(ramble.SAMPLE_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not dev.isFormatSupported(fmt):
            fmt = dev.preferredFormat()
        self._fmt = fmt
        self._buf = bytearray()
        self._source = QAudioSource(dev, fmt, self)
        self._io = self._source.start()
        if self._io is None:
            self._source = None
            self.note.setText("Couldn't open the microphone.")
            return
        self._io.readyRead.connect(self._read_audio)
        self._started = time.monotonic()
        self._tick.start()
        self.rec_btn.setText("Stop")
        self.make_btn.setEnabled(False)
        self.window.ramble_set("listening")

    def _read_audio(self):
        if self._io is None:
            return
        chunk = bytes(self._io.readAll())
        self._buf.extend(chunk)
        try:
            import numpy as np
            if self._fmt.sampleFormat().name == "Int16" and chunk:
                a = np.frombuffer(chunk[: len(chunk) // 2 * 2], np.int16).astype(np.float32) / 32768
                self.meter.set_level(min(1.0, float(np.sqrt(np.mean(a * a))) * 6))
        except Exception:  # noqa
            pass
        if time.monotonic() - self._started > ramble.MAX_SECONDS:
            self.stop_record()

    def _update_elapsed(self):
        s = int(time.monotonic() - self._started)
        self.elapsed.setText(f"{s // 60}:{s % 60:02d}")

    def stop_record(self, transcribe=True):
        if self._source is None:
            return
        self._read_audio()
        self._source.stop()
        self._source.deleteLater()
        self._source, self._io = None, None
        self._tick.stop()
        self.meter.set_level(0)
        self.rec_btn.setText("Record")
        raw, fmt = bytes(self._buf), self._fmt
        self._buf = bytearray()
        if not transcribe:
            self.window.ramble_set("idle")
            return
        audio = _to_16k_mono(raw, fmt)
        if len(audio) < ramble.SAMPLE_RATE // 2:
            self.note.setText("That was too short to transcribe.")
            self.window.ramble_set("idle")
            self.sync()
            return
        self._save_timer.stop()
        self._save_draft()  # typed text first, so the transcription is appended after it
        self.window.ramble_transcribe(audio)

    # ---- Hermes
    def make_project(self):
        text = self.text.toPlainText().strip()
        if not text:
            self.note.setText("Say or type something about the project first.")
            return
        self.window.ramble_plan(text, self.target_id())

    def back(self):
        self.window.ramble_back()

    # ---- preview
    MARKS = {"added": "new", "removed": "removed — tick to keep"}

    def show_plan(self, plan):
        """Show the preview from the shared state: rows with change marks, questions with
        answer boxes and the note. Everything typed comes back from the state (and the draft)."""
        st = self.window.ramble_state
        self._plan = plan
        self._rows = st.get("rows") or ramble.preview_rows(plan, st.get("diff"))
        self._shown = (id(plan), id(st.get("rows")))
        self.tree.blockSignals(True)
        self.tree.clear()
        pid = st.get("project_id")
        existing = None
        if pid:
            import focus_groups as fg
            existing = fg.find_project(self.window.data, pid)
        self.title_edit.setText(existing["title"] if existing else plan.get("title") or "New project")
        self.title_edit.setEnabled(existing is None)
        self.preview_head.setText(f"Add to {existing['title']}" if existing else "Check the new project")
        self.desc_label.setText(plan.get("description", ""))
        groups = {}
        grey = QColor(theme.C.get("secondary", "#8E8E93")) if hasattr(theme, "C") else QColor("#8E8E93")
        for row in self._rows:
            gitem = groups.get(row["group"])
            if gitem is None:
                gitem = QTreeWidgetItem([row["group"]])
                gitem.setFlags(gitem.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
                f = gitem.font(0)
                f.setBold(True)
                gitem.setFont(0, f)
                self.tree.addTopLevelItem(gitem)
                groups[row["group"]] = gitem
            mark = row.get("mark") or ""
            label = self.MARKS.get(mark, "changed: " + ", ".join(row.get("fields") or []) if mark == "changed" else "")
            it = QTreeWidgetItem([row["title"], "", "", label])
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEditable)
            it.setCheckState(0, Qt.CheckState.Checked if row.get("ticked", True) else Qt.CheckState.Unchecked)
            it.setData(0, GROUP_ROLE, tuple(row["src"]) if row.get("src") else None)
            it.setData(3, GROUP_ROLE, mark)
            if mark == "removed":
                for c in (0, 3):
                    it.setForeground(c, grey)
                f = it.font(0)
                f.setStrikeOut(True)
                it.setFont(0, f)
            elif mark:
                it.setForeground(3, QColor(theme.C.get("accent", "#007AFF")))
            gitem.addChild(it)
            spin = QSpinBox()
            spin.setRange(ramble.MIN_MINUTES, ramble.MAX_MINUTES)
            spin.setSingleStep(5)
            spin.setValue(int(row.get("minutes", 30)))
            spin.setSuffix(" min")
            self.tree.setItemWidget(it, 1, spin)
            pr = QComboBox()
            pr.addItems(list(ramble.PRIORITIES))
            pr.setCurrentText(row.get("priority", "normal"))
            self.tree.setItemWidget(it, 2, pr)
        for gitem in groups.values():
            gitem.setExpanded(True)
        self.tree.blockSignals(False)
        qs = plan.get("questions") or []
        self.questions.setText("Hermes's questions — answer any you can, leave the rest blank:")
        while self.answers_layout.count():
            item = self.answers_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.answer_edits = []
        answers = st.get("answers") or {}
        if not isinstance(answers, dict):
            answers = ramble.answer_map(qs, answers)
        for q in qs:
            label = QLabel(q)
            label.setWordWrap(True)
            self.answers_layout.addWidget(label)
            answer = QLineEdit(answers.get(q, ""))
            answer.setPlaceholderText("Your answer (blank = skip)")
            answer.setProperty("question", q)
            answer.textChanged.connect(self._typed)
            self.answers_layout.addWidget(answer)
            self.answer_edits.append(answer)
        self.qframe.setVisible(bool(qs))
        self.edits_edit.blockSignals(True)
        self.edits_edit.setText(st.get("refine_note", ""))
        self.edits_edit.blockSignals(False)
        self._update_count()
        self._sync_preview_controls()
        self.stack.setCurrentIndex(1)

    def answers(self):
        return {e.property("question"): e.text().strip() for e in self.answer_edits if e.text().strip()}

    def _typed(self, *_):
        self._sync_preview_controls()
        self._answers_timer.start()

    def _save_answers(self):
        if self.window.ramble_state.get("status") == "ready":
            self.window.ramble_save_answers(self.answers(), self.edits_edit.text())

    def _sync_preview_controls(self):
        st = self.window.ramble_state
        updating = st.get("status") == "updating"
        has_input = bool(self.answers()) or bool(self.edits_edit.text().strip())
        self.update_btn.setEnabled(not updating and has_input)
        self.undo_update_btn.setEnabled(not updating and bool(st.get("versions")))
        for e in self.answer_edits + [self.edits_edit]:
            e.setReadOnly(updating)
        self.create_btn.setEnabled(not updating and self._ticked_count() > 0)
        if updating:
            self.preview_status.setText("Hermes is updating the tasks…")
        elif st.get("update_error"):
            self.preview_status.setText("Update failed — this version and your answers are kept. "
                                        + st["update_error"])
        else:
            self.preview_status.setText(st.get("change_summary", ""))

    def _item_changed(self, *_):
        self._update_count()

    def _task_items(self):
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                yield g.child(j)

    def _ticked_count(self):
        return sum(1 for it in self._task_items() if it.checkState(0) == Qt.CheckState.Checked)

    def _update_count(self):
        n = self._ticked_count()
        self.count_label.setText(f"{n} task{'s' if n != 1 else ''} ticked")
        self.create_btn.setEnabled(n > 0 and self.window.ramble_state.get("status") != "updating")

    def edited_rows(self):
        """The preview rows as the user left them (ticked or not, renamed, re-estimated)."""
        rows = []
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                it = g.child(j)
                src = it.data(0, GROUP_ROLE)
                rows.append({"group": g.text(0), "title": it.text(0).strip(),
                             "minutes": self.tree.itemWidget(it, 1).value(),
                             "priority": self.tree.itemWidget(it, 2).currentText(),
                             "ticked": it.checkState(0) == Qt.CheckState.Checked,
                             "src": list(src) if src else None, "mark": it.data(3, GROUP_ROLE) or ""})
        return rows

    def edited_plan(self):
        """The plan as edited in the preview, with only the ticked tasks."""
        plan, _ = ramble.edits_from_rows(self._plan or {}, self.edited_rows())
        if self.title_edit.isEnabled() and self.title_edit.text().strip():
            plan["title"] = self.title_edit.text().strip()
        return plan

    def create(self):
        self.window.ramble_create(self.edited_plan(), self.window.ramble_state.get("project_id", ""),
                                  answers=self.answers())

    def update_plan(self):
        title = self.title_edit.text() if self.title_edit.isEnabled() else None
        try:
            self.window.ramble_update(self.answers(), self.edits_edit.text(), self.edited_rows(), title=title)
        except ValueError as e:
            self.preview_status.setText(str(e))

    def undo_update(self):
        self.window.ramble_undo_update()

    # ---- follow the shared state
    def sync(self):
        st = self.window.ramble_state
        if st.get("rev", 0) != self._rev:  # text changed elsewhere (transcription, the web page, Create)
            self._rev = st.get("rev", 0)
            self._save_timer.stop()
            self._set_text(st.get("transcript", ""), st.get("project_id", ""))
        status = st["status"]
        busy = status in ("transcribing", "thinking")
        self.spinner.setVisible(busy)
        self.busy_label.setText({"transcribing": st.get("note") or "Transcribing…",
                                 "thinking": "Hermes is turning it into a plan…"}.get(status, ""))
        self.make_btn.setEnabled(not busy and not self.recording())
        self.rec_btn.setEnabled(ramble.whisper_available() and status != "transcribing" and status != "thinking"
                                or self.recording())
        if status == "failed" and st.get("error"):
            self.note.setText("Problem: " + st["error"] + " — your text is saved; try again.")
        if status in ("ready", "updating") and st.get("plan"):
            # the preview stays up while Hermes updates it, and after a failed update
            if self.stack.currentIndex() != 1 or getattr(self, "_shown", None) != (id(st["plan"]), id(st.get("rows"))):
                self.show_plan(st["plan"])
            else:
                self._sync_preview_controls()
        elif self.stack.currentIndex() == 1:
            self.stack.setCurrentIndex(0)

    def closeEvent(self, e):
        if self.recording():
            self.stop_record(transcribe=False)
        self._save_timer.stop()
        self._save_draft()
        if self._answers_timer.isActive():
            self._answers_timer.stop()
            self._save_answers()
        super().closeEvent(e)
