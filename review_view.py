"""Daily Review page: how the day went, the week's focus, and Hermes's end-of-day review.

Reads from the host window's data:
  data["history"][YYYY-MM-DD] = {"sessions", "focus_minutes", "done": [titles], "left": [titles],
                                 "mood": 1..5, "note": str, "review": {...}}
  data["activity"][YYYY-MM-DD] = {app: seconds}   (only while the nudge option is on)
"""
from datetime import date, datetime, timedelta

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QMessageBox, QPushButton, QScrollArea, QToolTip, QVBoxLayout, QWidget)

import theme

MOODS = ["Rough", "Meh", "Okay", "Good", "Great"]


def fmt_minutes(m):
    m = int(m or 0)
    if m >= 60:
        return f"{m // 60}h {m % 60:02d}m" if m % 60 else f"{m // 60}h"
    return f"{m}m"


def day_stats(data, day):
    """Everything the page shows for one day (a date)."""
    iso = day.isoformat()
    rec = data.get("history", {}).get(iso, {})
    done = list(rec.get("done", []))
    if day == date.today():
        for t in data.get("tasks", []):
            if t.get("done") and t["title"] not in done:
                done.append(t["title"])
        left = [t["title"] for t in data.get("tasks", []) if not t.get("done")]
        sessions = max(rec.get("sessions", 0), data.get("sessions", 0))
    else:
        left = list(rec.get("left", []))
        sessions = rec.get("sessions", 0)
    focus = rec.get("focus_minutes") or sessions * 25
    usage = sorted(((a, s // 60) for a, s in data.get("activity", {}).get(iso, {}).items() if s >= 60),
                   key=lambda x: -x[1])
    groups = sorted(rec.get("group_minutes", {}).items(), key=lambda kv: -kv[1])
    return {"done": done, "left": left, "sessions": sessions, "focus": focus, "usage": usage,
            "mood": rec.get("mood"), "note": rec.get("note", ""), "review": rec.get("review"),
            "groups": groups}


def review_actions(data, review):
    """(new tasks Hermes suggested that aren't on the list yet, open tasks it suggested dropping)."""
    if not review:
        return [], []
    titles = {t["title"] for t in data.get("tasks", [])}
    open_now = {t["title"] for t in data.get("tasks", []) if not t.get("done")}
    new = [t for t in review.get("tomorrow", []) if t["title"] not in titles]
    drop = [t for t in review.get("drop", []) if t in open_now]
    return new, drop


def streak(data, day):
    """Days in a row (ending on `day`) with at least one focus session or finished task."""
    def active(d):
        s = day_stats(data, d)
        return s["sessions"] > 0 or bool(s["done"])
    d = day
    if d == date.today() and not active(d):
        d -= timedelta(days=1)  # today isn't over yet
    n = 0
    while active(d) and n < 400:
        n += 1
        d -= timedelta(days=1)
    return n


# ---------------------------------------------------------------------------
class StatTile(QFrame):
    def __init__(self, label):
        super().__init__()
        self.setObjectName("tile")
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(2)
        self.value = QLabel("–")
        self.value.setObjectName("title2")
        self.value.setStyleSheet("font-size: 24px;")
        self.caption = QLabel(label)
        self.caption.setObjectName("caption")
        self.sub = QLabel("")
        self.sub.setObjectName("caption")
        v.addWidget(self.caption)
        v.addWidget(self.value)
        v.addWidget(self.sub)

    def set(self, value, sub=""):
        self.value.setText(value)
        self.sub.setText(sub)


class WeekChart(QWidget):
    """Focus minutes for 7 days. One series: one hue, no legend; hover any bar for details."""
    day_clicked = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.days, self.values, self.sessions, self.selected = [], [], [], None
        self.setMinimumHeight(170)
        self.setMouseTracking(True)
        self._slots = []

    def set_data(self, days, values, sessions, selected):
        self.days, self.values, self.sessions, self.selected = days, values, sessions, selected
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.days:
            return
        left, top, bottom = 56, 22, 24
        W, H = self.width(), self.height()
        plot_h = H - top - bottom
        base_y = top + plot_h
        top_val = max(60, max(self.values or [0]))
        top_val = ((top_val + 29) // 30) * 30
        small = QFont(self.font())
        small.setPixelSize(11)
        p.setFont(small)
        # recessive grid: half and full scale
        for frac in (0.5, 1.0):
            y = base_y - plot_h * frac
            p.setPen(QPen(theme.qc("grid"), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(left, y), QPointF(W, y))
            p.setPen(theme.qc("tertiary"))
            p.drawText(QRectF(0, y - 8, left - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       fmt_minutes(top_val * frac))
        p.setPen(QPen(theme.qc("separator"), 1))
        p.drawLine(QPointF(left, base_y), QPointF(W, base_y))

        slot = (W - left) / len(self.days)
        bw = min(36.0, slot * 0.5)
        self._slots = []
        for i, (d, v) in enumerate(zip(self.days, self.values)):
            cx = left + slot * i + slot / 2
            h = plot_h * v / top_val if top_val else 0
            r = QRectF(cx - bw / 2, base_y - h, bw, h)
            self._slots.append((QRectF(left + slot * i, top, slot, plot_h + bottom), i))
            if h > 0:
                path = QPainterPath()
                rad = min(4.0, h)
                path.moveTo(r.left(), base_y)
                path.lineTo(r.left(), r.top() + rad)
                path.quadTo(r.left(), r.top(), r.left() + rad, r.top())
                path.lineTo(r.right() - rad, r.top())
                path.quadTo(r.right(), r.top(), r.right(), r.top() + rad)
                path.lineTo(r.right(), base_y)
                path.closeSubpath()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.qc("accent"))
                p.drawPath(path)
            sel = d == self.selected
            f = QFont(small)
            f.setBold(sel)
            p.setFont(f)
            p.setPen(theme.qc("text" if sel else "secondary"))
            label = "Today" if d == date.today() else d.strftime("%a")
            p.drawText(QRectF(cx - slot / 2, base_y + 4, slot, 18), Qt.AlignmentFlag.AlignCenter, label)
            if sel and v:  # one direct label: the selected day
                p.setPen(theme.qc("text"))
                p.drawText(QRectF(cx - 40, r.top() - 19, 80, 16), Qt.AlignmentFlag.AlignCenter, fmt_minutes(v))
            p.setFont(small)
        if not any(self.values):
            p.setPen(theme.qc("secondary"))
            p.drawText(QRectF(left, top, W - left, plot_h), Qt.AlignmentFlag.AlignCenter,
                       "No focus sessions this week yet")

    def _hit(self, pos):
        return next((i for r, i in self._slots if r.contains(pos)), None)

    def mouseMoveEvent(self, e):
        i = self._hit(e.position())
        if i is None:
            QToolTip.hideText()
            self.unsetCursor()
            return
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        d = self.days[i]
        n = self.sessions[i]
        QToolTip.showText(e.globalPosition().toPoint(),
                          f"{d.strftime('%a %b %d').replace(' 0', ' ')}\n{fmt_minutes(self.values[i])} focused · "
                          f"{n} session{'s' if n != 1 else ''}", self)

    def mousePressEvent(self, e):
        i = self._hit(e.position())
        if i is not None:
            self.day_clicked.emit(self.days[i])


class UsageBars(QWidget):
    """Top apps by minutes, as thin horizontal bars."""

    def __init__(self):
        super().__init__()
        self.rows = []

    def set_rows(self, rows):
        self.rows = rows[:6]
        self.setFixedHeight(max(1, len(self.rows)) * 28)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.rows:
            return
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        name_w, val_w = 130, 64
        top = max(m for _a, m in self.rows) or 1
        for i, (app, mins) in enumerate(self.rows):
            y = i * 28
            name = app[:-4] if app.lower().endswith(".exe") else app
            p.setPen(theme.qc("text"))
            p.drawText(QRectF(0, y, name_w - 8, 22), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, name_w - 10))
            track = QRectF(name_w, y + 8, self.width() - name_w - val_w, 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qc("fill"))
            p.drawRoundedRect(track, 3, 3)
            p.setBrush(theme.qc("accent"))
            p.drawRoundedRect(QRectF(track.left(), track.top(), max(6, track.width() * mins / top), 6), 3, 3)
            p.setPen(theme.qc("secondary"))
            p.drawText(QRectF(self.width() - val_w, y, val_w, 22),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, fmt_minutes(mins))


def _list_label():
    lbl = QLabel("")
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.RichText)
    return lbl


def _bullets(items, mark, color):
    from html import escape
    return "".join(f'<div style="margin:3px 0"><span style="color:{color}">{mark}</span>&nbsp;&nbsp;{escape(t)}</div>'
                   for t in items)


# ---------------------------------------------------------------------------
class ReviewPage(QScrollArea):
    """Host must provide: data, day_record(iso), save_data(), enqueue(kind, prompt, ctx),
    add_review_tasks(list), drop_tasks(titles), pet, current_job/queue."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.day = date.today()
        self._error = ""
        self._new, self._drop = [], []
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
        t = QLabel("Daily Review")
        t.setObjectName("largeTitle")
        self.date_lbl = QLabel("")
        self.date_lbl.setObjectName("subtitle")
        titles.addWidget(t)
        titles.addWidget(self.date_lbl)
        head.addLayout(titles)
        head.addStretch()
        self.prev = QPushButton()
        self.prev.setObjectName("icon")
        self.prev.clicked.connect(lambda: self.go(-1))
        self.today_btn = QPushButton("Today")
        self.today_btn.clicked.connect(lambda: self.show_day(date.today()))
        self.next = QPushButton()
        self.next.setObjectName("icon")
        self.next.clicked.connect(lambda: self.go(1))
        for b in (self.prev, self.today_btn, self.next):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            head.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(head)

        tiles = QGridLayout()
        tiles.setSpacing(12)
        self.t_focus, self.t_sessions = StatTile("Focus time"), StatTile("Sessions")
        self.t_tasks, self.t_streak = StatTile("Tasks done"), StatTile("Streak")
        for i, tile in enumerate((self.t_focus, self.t_sessions, self.t_tasks, self.t_streak)):
            tiles.addWidget(tile, 0, i)
        v.addLayout(tiles)

        chart_card, cl = self._card("Focus this week")
        self.chart = WeekChart()
        self.chart.day_clicked.connect(self.show_day)
        cl.addWidget(self.chart)
        v.addWidget(chart_card)

        cols = QHBoxLayout()
        cols.setSpacing(18)
        left = QVBoxLayout()
        left.setSpacing(18)
        tasks_card, tl = self._card("Tasks")
        self.done_hdr = QLabel("")
        self.done_hdr.setObjectName("headline")
        self.done_list = _list_label()
        self.left_hdr = QLabel("")
        self.left_hdr.setObjectName("headline")
        self.left_list = _list_label()
        self.groups_hdr = QLabel("Focus by group")
        self.groups_hdr.setObjectName("headline")
        self.groups_list = _list_label()
        for w in (self.done_hdr, self.done_list, self.left_hdr, self.left_list, self.groups_hdr, self.groups_list):
            tl.addWidget(w)
        tl.addStretch()
        left.addWidget(tasks_card)
        usage_card, ul = self._card("Where your time went")
        self.usage = UsageBars()
        self.usage_hint = QLabel("App time is tracked only while “Nudge me if I drift off-task” is on.")
        self.usage_hint.setObjectName("caption")
        self.usage_hint.setWordWrap(True)
        ul.addWidget(self.usage)
        ul.addWidget(self.usage_hint)
        left.addWidget(usage_card)
        left.addStretch()
        cols.addLayout(left, 1)

        right_card, rl = self._card("Reflection")
        q = QLabel("How did today feel?")
        q.setObjectName("muted")
        rl.addWidget(q)
        seg = QFrame()
        seg.setObjectName("segmented")
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(2, 2, 2, 2)
        sl.setSpacing(2)
        self.mood_group = QButtonGroup(self)
        self.mood_group.setExclusive(True)
        for i, m in enumerate(MOODS):
            b = QPushButton(m)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.mood_group.addButton(b, i + 1)
            sl.addWidget(b)
        self.mood_group.idClicked.connect(self.set_mood)
        rl.addWidget(seg)
        self.note = QLineEdit()
        self.note.setPlaceholderText("One line about today (optional)")
        self.note.editingFinished.connect(self.save_note)
        rl.addWidget(self.note)
        self.write_btn = QPushButton("Write my review with Hermes")
        self.write_btn.setObjectName("primary")
        self.write_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.write_btn.setMinimumHeight(36)
        self.write_btn.clicked.connect(self.request_review)
        rl.addWidget(self.write_btn)
        self.status = QLabel("")
        self.status.setObjectName("caption")
        rl.addWidget(self.status)

        self.result = QWidget()
        res = QVBoxLayout(self.result)
        res.setContentsMargins(0, 6, 0, 0)
        res.setSpacing(8)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("font-size: 14px;")
        self.wins_hdr = QLabel("Wins")
        self.wins_hdr.setObjectName("headline")
        self.wins = _list_label()
        self.tip_hdr = QLabel("For tomorrow")
        self.tip_hdr.setObjectName("headline")
        self.tip = QLabel("")
        self.tip.setWordWrap(True)
        self.tomorrow = _list_label()
        self.drop_lbl = _list_label()
        btns = QHBoxLayout()
        self.add_btn = QPushButton("")
        self.add_btn.clicked.connect(self.add_tomorrow)
        self.drop_btn = QPushButton("")
        self.drop_btn.setObjectName("danger")
        self.drop_btn.clicked.connect(self.drop_stale)
        btns.addWidget(self.add_btn)
        btns.addWidget(self.drop_btn)
        btns.addStretch()
        for w in (self.summary, self.wins_hdr, self.wins, self.tip_hdr, self.tip, self.tomorrow, self.drop_lbl):
            res.addWidget(w)
        res.addLayout(btns)
        rl.addWidget(self.result)
        rl.addStretch()
        cols.addWidget(right_card, 1)
        v.addLayout(cols)
        v.addStretch()
        self.setWidget(page)
        self.on_theme_changed()

    @staticmethod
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

    def on_theme_changed(self):
        self.prev.setIcon(theme.icon("left", theme.C["text"], 18))
        self.next.setIcon(theme.icon("right", theme.C["text"], 18))
        if hasattr(self, "chart"):
            self.refresh()

    # ---- navigation
    def go(self, n):
        self.show_day(self.day + timedelta(days=n))

    def show_day(self, d):
        self.day = min(d, date.today())
        self._error = ""
        self.refresh()

    def refresh(self):
        data, d = self.host.data, self.day
        is_today = d == date.today()
        s = day_stats(data, d)
        self.date_lbl.setText(("Today, " if is_today else "") + d.strftime("%A, %B %d").replace(" 0", " "))
        self.next.setEnabled(not is_today)
        self.today_btn.setEnabled(not is_today)

        week = [d - timedelta(days=6 - i) for i in range(7)]
        stats = [day_stats(data, x) for x in week]
        self.chart.set_data(week, [x["focus"] for x in stats], [x["sessions"] for x in stats], d)
        wk = sum(x["focus"] for x in stats)
        self.t_focus.set(fmt_minutes(s["focus"]), f"{fmt_minutes(wk)} this week")
        best = max(x["sessions"] for x in stats)
        self.t_sessions.set(str(s["sessions"]), f"Best this week: {best}" if best else "Start one from Today")
        total = len(s["done"]) + len(s["left"])
        self.t_tasks.set(f"{len(s['done'])}" + (f" of {total}" if total else ""),
                         f"{round(100 * len(s['done']) / total)}% complete" if total else "No tasks")
        n = streak(data, d)
        self.t_streak.set(f"{n} day{'s' if n != 1 else ''}", "Keep it going!" if n else "Finish a task to start one")

        green, gray = theme.C["green"], theme.C["tertiary"]
        self.done_hdr.setText(f"Done · {len(s['done'])}")
        self.done_list.setText(_bullets(s["done"], "✓", green) or
                               f'<span style="color:{theme.C["secondary"]}">Nothing ticked off yet.</span>')
        self.left_hdr.setText(f"Still open · {len(s['left'])}")
        self.left_hdr.setVisible(bool(s["left"]))
        self.left_list.setText(_bullets(s["left"], "○", gray))
        self.left_list.setVisible(bool(s["left"]))
        self.groups_hdr.setVisible(bool(s["groups"]))
        self.groups_list.setVisible(bool(s["groups"]))
        self.groups_list.setText(_bullets([f"{name} — {fmt_minutes(m)}" for name, m in s["groups"]],
                                          "●", theme.C["accent"]))

        self.usage.set_rows(s["usage"])
        self.usage.setVisible(bool(s["usage"]))
        self.usage_hint.setText("Tracked while “Nudge me if I drift off-task” was on." if s["usage"] else
                                "Nothing tracked. App time is only recorded while “Nudge me if I drift off-task” is on.")

        self.mood_group.setExclusive(False)
        for b in self.mood_group.buttons():
            b.setChecked(self.mood_group.id(b) == s["mood"])
        self.mood_group.setExclusive(True)
        self.note.setText(s["note"])
        busy = any(k == "review" for k, *_ in self.host.queue) or \
            (self.host.current_job is not None and self.host.current_job.kind == "review")
        self.write_btn.setEnabled(not busy)
        self.write_btn.setText("Hermes is writing…" if busy else
                               ("Rewrite my review" if s["review"] else "Write my review with Hermes"))
        if busy:
            self.status.setText("Hermes is reading your day…")
        elif self._error:
            self.status.setText(self._error)
        elif s["review"]:
            self.status.setText(f"Written at {s['review'].get('written', '')}")
        else:
            self.status.setText("Hermes looks at what you did, your focus time and how the day felt.")
        self.show_review(s["review"], is_today)

    # ---- reflection
    def set_mood(self, mood_id):
        self.host.day_record(self.day.isoformat())["mood"] = mood_id
        self.host.save_data()

    def save_note(self):
        rec = self.host.day_record(self.day.isoformat())
        if rec.get("note", "") != self.note.text().strip():
            rec["note"] = self.note.text().strip()
            self.host.save_data()

    # ---- Hermes
    def request_review(self):
        from hermes_client import review_prompt
        self.save_note()
        d = self.day
        s = day_stats(self.host.data, d)
        week = [d - timedelta(days=6 - i) for i in range(7)]
        wk = [(x.strftime("%a"), day_stats(self.host.data, x)["focus"]) for x in week]
        mood = MOODS[s["mood"] - 1] if s["mood"] else ""
        prompt = review_prompt(d.strftime("%A %d %B %Y"), s["done"], s["left"], s["sessions"], s["focus"],
                               s["usage"][:8], mood, s["note"], wk)
        self._error = ""
        self.host.enqueue("review", prompt, d.isoformat())
        self.refresh()

    def apply_review(self, data, iso):
        if not isinstance(data, dict):
            raise ValueError("review was not an object")
        clean = {
            "summary": str(data.get("summary", "")).strip(),
            "wins": [str(w).strip() for w in data.get("wins", []) if str(w).strip()][:6],
            "keep": [str(x).strip() for x in data.get("keep", []) if str(x).strip()],
            "drop": [str(x).strip() for x in data.get("drop", []) if str(x).strip()],
            "tomorrow": [{"title": t, "minutes": m} for t, m in self.host.clean_items(
                {"tasks": data.get("tomorrow", [])})][:3],
            "tip": str(data.get("tip", "")).strip(),
            "written": datetime.now().strftime("%H:%M"),
        }
        self.host.day_record(iso)["review"] = clean
        self.host.save_data()
        self._error = ""
        self.refresh()
        self.host.pet.set_state("celebrate", "Review saved. Good work today.")

    def review_failed(self, msg):
        self._error = "Hermes couldn't write the review: " + msg[:100]
        self.refresh()

    def show_review(self, r, is_today):
        self.result.setVisible(bool(r))
        if not r:
            return
        self.summary.setText(r.get("summary", ""))
        self.wins.setText(_bullets(r.get("wins", []), "★", theme.C["yellow"]))
        self.wins_hdr.setVisible(bool(r.get("wins")))
        self.tip.setText(r.get("tip", ""))
        new, drop = review_actions(self.host.data, r)
        self.tomorrow.setText(("<b>Suggested tasks</b>" + _bullets([t["title"] for t in new], "+", theme.C["accent"]))
                              if new else "")
        self.tomorrow.setVisible(bool(new))
        self.drop_lbl.setText(("<b>Hermes suggests letting go of</b>" + _bullets(drop, "–", theme.C["secondary"]))
                              if drop else "")
        self.drop_lbl.setVisible(bool(drop))
        self.add_btn.setText(f"Add {len(new)} to my list")
        self.add_btn.setVisible(bool(new) and is_today)
        self.drop_btn.setText(f"Remove {len(drop)} stale task{'s' if len(drop) != 1 else ''}")
        self.drop_btn.setVisible(bool(drop) and is_today)
        self._new, self._drop = new, drop

    def add_tomorrow(self):
        self.host.add_review_tasks(self._new)
        self.refresh()

    def drop_stale(self):
        names = "\n".join(f"• {t}" for t in self._drop)
        if QMessageBox.question(self, "Remove tasks", f"Remove these from your list?\n\n{names}",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.host.drop_tasks(self._drop)
        self.refresh()
