"""Month / Week / Day calendar drawn with QPainter, styled like Apple Calendar."""
import re
from datetime import date, datetime, timedelta

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                             QStackedWidget, QToolTip, QVBoxLayout, QWidget)

import theme

HOUR_H = 52
GUTTER = 56


def LINE():
    return theme.qc("grid")


def MUTED():
    return theme.qc("secondary")


def TEXT():
    return theme.qc("text")


def TODAY():
    return theme.qc("red")


def parse(e):
    """-> (start_dt, end_dt, all_day) with naive local datetimes."""
    s, en = e.get("start", ""), e.get("end", "")
    if len(s) <= 10:
        sd = datetime.fromisoformat(s)
        ed = datetime.fromisoformat(en) if en else sd + timedelta(days=1)
        return sd, ed, True
    sd = datetime.fromisoformat(s).astimezone().replace(tzinfo=None)
    try:
        ed = datetime.fromisoformat(en).astimezone().replace(tzinfo=None)
    except ValueError:
        ed = sd + timedelta(hours=1)
    return sd, max(ed, sd + timedelta(minutes=20)), False


CATEGORIES = {  # name: (colour, keywords used when no tag is present)
    "workout":  ("#FF2D55", "workout gym run running yoga lift swim cardio exercise training hike cycling"),
    "work":     ("#007AFF", "work report project deadline client email presentation office"),
    "meeting":  ("#AF52DE", "meeting call standup interview sync review catch"),
    "study":    ("#FF9500", "study class lecture homework exam revise reading course assignment"),
    "personal": ("#34C759", "birthday party friend family date shopping errand appointment doctor dentist"),
    "meal":     ("#A2845E", "lunch breakfast dinner meal brunch coffee"),
    "other":    ("#8E8E93", ""),
}
CAT_RE = re.compile(r"\[category:\s*(\w+)\]", re.I)


SAVED_CATS = {}  # event title (lower-case) -> category, filled from the app's saved data


def category_of(e):
    m = CAT_RE.search(e.get("description", "") or "")
    if m and m.group(1).lower() in CATEGORIES:
        return m.group(1).lower()
    saved = SAVED_CATS.get((e.get("summary", "") or "").strip().lower())
    if saved in CATEGORIES:
        return saved
    words = (e.get("summary", "") or "").lower().split()
    for name, (_c, kw) in CATEGORIES.items():
        if any(k in words for k in kw.split()):
            return name
    return "other"


def color_for(e):
    return QColor(CATEGORIES[category_of(e)][0])


def tint(c, alpha=None):
    """Soft fill for an event block."""
    t = QColor(c)
    t.setAlpha(alpha if alpha is not None else (70 if theme.IS_DARK else 40))
    return t


def ink(c):
    """Readable text colour for an event of colour c."""
    return QColor(c).lighter(150) if theme.IS_DARK else QColor(c).darker(160)


def events_on(events, day):
    out = []
    for e in events:
        try:
            sd, ed, allday = parse(e)
        except ValueError:
            continue
        d0 = datetime.combine(day, datetime.min.time())
        if sd < d0 + timedelta(days=1) and ed > d0:
            out.append((sd, ed, allday, e))
    return sorted(out, key=lambda x: (not x[2], x[0]))


def fmt(dt):
    return dt.strftime("%I:%M %p").lstrip("0").replace(":00", "")


class MonthGrid(QWidget):
    day_clicked = pyqtSignal(object)
    event_clicked = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.events, self.anchor = [], date.today()
        self.setMouseTracking(True)
        self.setMinimumHeight(260)
        self.cells = []
        self.boxes = []

    def first_day(self):
        f = self.anchor.replace(day=1)
        return f - timedelta(days=(f.weekday() + 1) % 7)  # weeks start on Sunday

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        head = 26
        cw, ch = W / 7, (H - head) / 6
        start = self.first_day()
        small = QFont(self.font()); small.setPixelSize(11)
        p.setFont(small)
        for i, n in enumerate("Sun Mon Tue Wed Thu Fri Sat".split()):
            p.setPen(MUTED())
            p.drawText(QRectF(i * cw, 0, cw - 8, head), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, n)
        self.cells = []
        self.boxes = []
        today = date.today()
        for i in range(42):
            d = start + timedelta(days=i)
            r = QRectF((i % 7) * cw, head + (i // 7) * ch, cw, ch)
            self.cells.append((r, d))
            p.setPen(QPen(LINE(), 1))
            p.drawLine(r.topLeft(), r.topRight())
            if i % 7:
                p.drawLine(r.topLeft(), r.bottomLeft())
            inmonth = d.month == self.anchor.month
            num = QFont(self.font()); num.setPixelSize(13)
            p.setFont(num)
            nr = QRectF(r.right() - 32, r.top() + 4, 26, 22)
            if d == today:
                p.setBrush(TODAY()); p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(nr.center(), 11, 11)
                p.setPen(QColor("white"))
            else:
                p.setPen(TEXT() if inmonth else theme.qc("tertiary"))
            p.drawText(nr, Qt.AlignmentFlag.AlignCenter, str(d.day))
            p.setFont(small)
            evs = events_on(self.events, d)
            room = max(0, int((r.height() - 30) // 17))
            for k, (sd, ed, allday, e) in enumerate(evs[:room]):
                last = k == room - 1 and len(evs) > room
                box = QRectF(r.left() + 4, r.top() + 28 + k * 17, r.width() - 8, 15)
                if last:
                    p.setPen(MUTED())
                    p.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                               f" {len(evs) - room + 1} more")
                    break
                self.boxes.append((box, e))
                c = color_for(e)
                if allday:
                    p.setBrush(tint(c)); p.setPen(Qt.PenStyle.NoPen); p.drawRoundedRect(box, 4, 4)
                    p.setPen(ink(c))
                else:
                    p.setBrush(c); p.setPen(Qt.PenStyle.NoPen); p.drawEllipse(QPointF(box.left() + 5, box.center().y()), 3, 3)
                    p.setPen(TEXT())
                label = e.get("summary", "(no title)")
                p.drawText(box.adjusted(allday and 5 or 12, 0, -2, 0),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(box.width() - 16)))

    def mousePressEvent(self, ev):
        for box, e in self.boxes:
            if box.contains(ev.position()):
                self.event_clicked.emit(e)
                return
        for r, d in self.cells:
            if r.contains(ev.position()):
                self.day_clicked.emit(d)
                return


class TimeGrid(QWidget):
    """Hour grid for 1 or 7 days, with events as coloured blocks."""
    slot_clicked = pyqtSignal(object)
    event_clicked = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.events, self.days = [], [date.today()]
        self.blocks = []
        self.setMouseTracking(True)
        self.setFixedHeight(24 * HOUR_H + 6)

    def set_days(self, days, events):
        self.days, self.events = days, events
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W = self.width()
        cw = (W - GUTTER) / len(self.days)
        small = QFont(self.font()); small.setPixelSize(11)
        p.setFont(small)
        for h in range(24):
            y = h * HOUR_H + 3
            p.setPen(MUTED())
            if h:
                p.drawText(QRectF(0, y - 8, GUTTER - 10, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                           datetime(2000, 1, 1, h).strftime("%I %p").lstrip("0"))
            p.setPen(QPen(LINE(), 1))
            p.drawLine(GUTTER, int(y), W, int(y))
        for i in range(len(self.days) + 1):
            x = GUTTER + i * cw
            p.drawLine(int(x), 0, int(x), self.height())
        self.blocks = []
        for i, d in enumerate(self.days):
            x0 = GUTTER + i * cw
            if d == date.today() and len(self.days) > 1:
                p.fillRect(QRectF(x0, 0, cw, self.height()), theme.qc("today_fill"))
            timed = [x for x in events_on(self.events, d) if not x[2]]
            cols = []
            placed = []
            for sd, ed, _a, e in timed:
                for ci, last_end in enumerate(cols):
                    if last_end <= sd:
                        cols[ci] = ed; placed.append((ci, sd, ed, e)); break
                else:
                    cols.append(ed); placed.append((len(cols) - 1, sd, ed, e))
            n = max(1, len(cols))
            for ci, sd, ed, e in placed:
                d0 = datetime.combine(d, datetime.min.time())
                a = max(sd, d0); b = min(ed, d0 + timedelta(days=1))
                top = (a - d0).total_seconds() / 3600 * HOUR_H + 4
                hgt = max(20, (b - a).total_seconds() / 3600 * HOUR_H - 3)
                w = (cw - 6) / n
                r = QRectF(x0 + 3 + ci * w, top, w - 2, hgt)
                c = color_for(e)
                # solid behind so overlapping blocks stay readable, then a tint, then the edge bar
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.qc("card")); p.drawRoundedRect(r, 5, 5)
                p.setBrush(tint(c)); p.drawRoundedRect(r, 5, 5)
                p.save(); p.setClipRect(r)
                p.setBrush(c); p.drawRoundedRect(QRectF(r.left(), r.top(), 6, r.height()), 3, 3)
                p.restore()
                p.setPen(ink(c))
                f = QFont(self.font()); f.setPixelSize(11); f.setBold(True); p.setFont(f)
                p.drawText(r.adjusted(8, 3, -4, -2), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                           e.get("summary", "(no title)"))
                if hgt > 38:
                    f.setBold(False); p.setFont(f)
                    fm = p.fontMetrics()
                    title_h = fm.boundingRect(r.adjusted(8, 3, -4, -2).toRect(),
                                              int(Qt.TextFlag.TextWordWrap), e.get("summary", "")).height()
                    if title_h + 18 < hgt:
                        p.drawText(r.adjusted(8, 4 + title_h, -4, -2), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                                   fmt(sd) + " – " + fmt(ed))
                p.setFont(small)
                self.blocks.append((r, e, sd, ed))
        if date.today() in self.days:  # current time line
            i = self.days.index(date.today())
            now = datetime.now()
            y = (now.hour + now.minute / 60) * HOUR_H + 3
            p.setPen(QPen(TODAY(), 1.5))
            p.drawLine(QPointF(GUTTER + i * cw, y), QPointF(GUTTER + (i + 1) * cw, y))
            p.setBrush(TODAY()); p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(GUTTER + i * cw, y), 4, 4)

    def mouseMoveEvent(self, ev):
        for r, e, sd, ed in self.blocks:
            if r.contains(ev.position()):
                QToolTip.showText(ev.globalPosition().toPoint(), f"{e.get('summary', '(no title)')}\n{fmt(sd)} – {fmt(ed)}", self)
                return
        QToolTip.hideText()

    def mousePressEvent(self, ev):
        if ev.position().x() < GUTTER:
            return
        for r, e, *_ in self.blocks:
            if r.contains(ev.position()):
                self.event_clicked.emit(e)
                return
        cw = (self.width() - GUTTER) / len(self.days)
        i = min(len(self.days) - 1, int((ev.position().x() - GUTTER) // cw))
        hour = max(0, min(23, int((ev.position().y() - 3) // HOUR_H)))
        self.slot_clicked.emit(datetime.combine(self.days[i], datetime.min.time()) + timedelta(hours=hour))


class DayHeader(QWidget):
    """Day names / numbers above the time grid, plus an all-day strip."""
    event_clicked = pyqtSignal(object)

    def mousePressEvent(self, ev):
        for box, e in self.strips:
            if box.contains(ev.position()):
                self.event_clicked.emit(e)
                return

    def __init__(self):
        super().__init__()
        self.days, self.events = [date.today()], []
        self.setFixedHeight(64)
        self.strips = []

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cw = (self.width() - GUTTER) / len(self.days)
        self.strips = []
        small = QFont(self.font()); small.setPixelSize(11)
        num = QFont(self.font()); num.setPixelSize(17)
        for i, d in enumerate(self.days):
            cx = GUTTER + i * cw + cw / 2
            today = d == date.today()
            p.setFont(small)
            p.setPen(TODAY() if today else MUTED())
            p.drawText(QRectF(cx - 40, 2, 80, 16), Qt.AlignmentFlag.AlignCenter, d.strftime("%a"))
            p.setFont(num)
            if today:
                p.setBrush(TODAY()); p.setPen(Qt.PenStyle.NoPen); p.drawEllipse(QPointF(cx, 31), 13, 13)
                p.setPen(QColor("white"))
            else:
                p.setPen(TEXT())
            p.drawText(QRectF(cx - 20, 19, 40, 24), Qt.AlignmentFlag.AlignCenter, str(d.day))
            p.setFont(small)
            ad = [x for x in events_on(self.events, d) if x[2]]
            if ad:
                box = QRectF(GUTTER + i * cw + 3, 46, cw - 6, 15)
                self.strips.append((box, ad[0][3]))
                c = color_for(ad[0][3])
                p.setBrush(tint(c)); p.setPen(Qt.PenStyle.NoPen); p.drawRoundedRect(box, 4, 4)
                p.setPen(ink(c))
                t = ad[0][3].get("summary", "") + (f" +{len(ad) - 1}" if len(ad) > 1 else "")
                p.drawText(box.adjusted(5, 0, -2, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(t, Qt.TextElideMode.ElideRight, int(box.width() - 8)))
            p.setPen(QPen(LINE(), 1)); p.drawLine(int(GUTTER + i * cw), 0, int(GUTTER + i * cw), self.height())
        p.setPen(QPen(LINE(), 1)); p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)


class CalendarView(QWidget):
    """Toolbar + Month/Week/Day. Emits range_changed(start_date, end_date) when it needs events."""
    range_changed = pyqtSignal(object, object)
    add_requested = pyqtSignal(object)  # datetime (default start)
    event_clicked = pyqtSignal(object)  # event dict

    def __init__(self):
        super().__init__()
        self.mode, self.anchor, self.events = "week", date.today(), []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.title = QLabel()
        self.title.setObjectName("title2")
        bar.addWidget(self.title)
        bar.addStretch()

        seg = QFrame(); seg.setObjectName("segmented")
        sl = QHBoxLayout(seg); sl.setContentsMargins(2, 2, 2, 2); sl.setSpacing(2)
        self.group = QButtonGroup(self)
        for name in ("Day", "Week", "Month"):
            b = QPushButton(name); b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setChecked(name.lower() == self.mode)
            b.clicked.connect(lambda _=False, n=name.lower(): self.set_mode(n))
            self.group.addButton(b); sl.addWidget(b)
        self.group.setExclusive(True)
        bar.addWidget(seg)
        bar.addSpacing(10)

        self.prev = QPushButton(); self.prev.setObjectName("icon"); self.prev.clicked.connect(lambda: self.step(-1))
        today = QPushButton("Today"); today.clicked.connect(self.go_today)
        self.next = QPushButton(); self.next.setObjectName("icon"); self.next.clicked.connect(lambda: self.step(1))
        for b in (self.prev, today, self.next):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            bar.addWidget(b)
        bar.addSpacing(10)
        self.add = QPushButton(); self.add.setObjectName("icon")
        self.add.setToolTip("New event")
        self.add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add.clicked.connect(lambda: self.add_requested.emit(None))
        bar.addWidget(self.add)
        lay.addLayout(bar)
        self.on_theme_changed()

        self.stack = QStackedWidget()
        self.month = MonthGrid(); self.month.day_clicked.connect(self.open_day)
        wk = QWidget(); wl = QVBoxLayout(wk); wl.setContentsMargins(0, 0, 0, 0); wl.setSpacing(0)
        self.header = DayHeader(); self.grid = TimeGrid()
        self.grid.slot_clicked.connect(lambda dt: self.add_requested.emit(dt))
        self.grid.event_clicked.connect(self.event_clicked)
        self.header.event_clicked.connect(self.event_clicked)
        self.month.event_clicked.connect(self.event_clicked)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setWidget(self.grid)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.viewport().setAutoFillBackground(False)
        self.grid.setAutoFillBackground(False)
        wl.addWidget(self.header); wl.addWidget(self.scroll, 1)
        self.stack.addWidget(wk); self.stack.addWidget(self.month)
        lay.addWidget(self.stack, 1)
        self.note = QLabel(""); self.note.setObjectName("caption")
        leg = QHBoxLayout(); leg.setSpacing(14)
        for name, (c, _k) in CATEGORIES.items():
            dot = QLabel(f'<span style="color:{c}">●</span> {name.capitalize()}')
            dot.setObjectName("caption"); leg.addWidget(dot)
        leg.addStretch(); leg.addWidget(self.note)
        lay.addLayout(leg)
        self.fetch_timer = QTimer(self); self.fetch_timer.setSingleShot(True)
        self.fetch_timer.timeout.connect(lambda: self.range_changed.emit(*self.visible_range()))
        self.tick = QTimer(self); self.tick.timeout.connect(self.grid.update); self.tick.start(60000)
        self.refresh(scroll_now=True)

    def on_theme_changed(self):
        self.prev.setIcon(theme.icon("left", theme.C["text"], 18))
        self.next.setIcon(theme.icon("right", theme.C["text"], 18))
        self.add.setIcon(theme.icon("plus", theme.C["accent"], 20))

    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_scrolled", False):
            self._scrolled = True
            QTimer.singleShot(50, lambda: self.scroll.verticalScrollBar().setValue(
                int(max(0, (datetime.now().hour - 2) * HOUR_H))))

    # ----- navigation -----
    def days_shown(self):
        if self.mode == "day":
            return [self.anchor]
        s = self.anchor - timedelta(days=(self.anchor.weekday() + 1) % 7)
        return [s + timedelta(days=i) for i in range(7)]

    def visible_range(self):
        if self.mode == "month":
            s = self.month.first_day()
            return s, s + timedelta(days=42)
        d = self.days_shown()
        return d[0], d[-1] + timedelta(days=1)

    def set_mode(self, mode):
        self.mode = mode
        self.refresh(fetch=True)

    def go_today(self):
        self.anchor = date.today()
        self.refresh(fetch=True, scroll_now=True)

    def open_day(self, d):
        self.anchor = d
        for b in self.group.buttons():
            b.setChecked(b.text() == "Day")
        self.set_mode("day")

    def step(self, n):
        if self.mode == "month":
            m = self.anchor.month - 1 + n
            y = self.anchor.year + m // 12
            self.anchor = date(y, m % 12 + 1, 1)
        else:
            self.anchor += timedelta(days=n * (1 if self.mode == "day" else 7))
        self.refresh(fetch=True)

    def set_events(self, events, note=""):
        self.events = events
        self.note.setText(note)
        self.refresh(fetch=False)

    def refresh(self, fetch=True, scroll_now=False):
        if self.mode == "month":
            self.title.setText(self.anchor.strftime("%B %Y"))
            self.month.anchor, self.month.events = self.anchor, self.events
            self.stack.setCurrentIndex(1)
            self.month.update()
        else:
            days = self.days_shown()
            if self.mode == "day":
                self.title.setText(days[0].strftime("%A, %B %d").replace(" 0", " "))
            else:
                self.title.setText(days[0].strftime("%B %Y") if days[0].month == days[-1].month
                                   else f"{days[0].strftime('%b')} – {days[-1].strftime('%b %Y')}")
            self.header.days = days; self.header.events = self.events; self.header.update()
            self.grid.set_days(days, self.events)
            self.stack.setCurrentIndex(0)
            if scroll_now:
                QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(
                    int(max(0, (datetime.now().hour - 2) * HOUR_H))))
        if fetch:
            self.fetch_timer.start(250)
