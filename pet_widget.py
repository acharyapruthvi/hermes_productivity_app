"""The focus companion: a living orb drawn and animated in code.

Its only features are two capsules of light for eyes: they blink, follow the cursor, narrow
while you focus, close softly on a break, widen when something needs you and glance up while
Hermes thinks. No mouth or props. Colour, light and motion show how things are going:

* Ready: calm breathing in your chosen colour, the light inside slowly drifting.
* Focusing: deeper indigo, a steady pulse, a thin ring around it tracks the session.
* Paused: dims to amber and almost stops.
* Break: soft teal and green, slow wide waves.
* Done: a warm golden flare with ripples when you finish or add something.
* Heads up: a red pulse with a ripple when a break ends or you drift off-task.
* Listening: purple and pink, pulsing to a beat while music or video plays on a break.
* Idle: fades to grey after a few quiet minutes and wakes when you move the mouse.

A rotating light traces the rim while Hermes is thinking. The light inside leans toward the
cursor; clicking sends out a ripple; running your mouse over it makes it glow a little brighter.
Right-click for colours.

``MediaWatcher`` checks window titles for Spotify or browser video.
The class keeps the name ``PetWidget`` (and its API) so the rest of the app doesn't change.
"""
from __future__ import annotations

import ctypes
import math
import random
import time
from datetime import datetime

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QConicalGradient, QCursor, QFont, QLinearGradient, QPainter,
                         QPainterPath, QPen, QRadialGradient)
from PyQt6.QtWidgets import QLabel, QMenu, QVBoxLayout, QWidget

import pet_characters as pc
import theme
from pet_characters import CHARACTERS, CHARACTER_KEYS, PET_SPECS  # noqa: F401  (re-exported)

DEFAULT_MESSAGES = {
    "idle": "Ready when you are.",
    "focus": "Focus time. I'll keep watch.",
    "paused": "Paused. I'll wait.",
    "break": "Break time. Go look at something far away.",
    "celebrate": "That's one off the list.",
    "alert": "Hey. Back to it.",
    "media": "Music on. Enjoy the break.",
    "sleepy": "Dozing. Move the mouse and I'm back.",
}
POKE_LINES = ["Yes?", "Still here.", "I'm listening.", "Pick one. I'll keep time."]
STATE_LABELS = {"idle": "Ready", "focus": "Focusing", "paused": "Paused", "break": "Break",
                "celebrate": "Done", "alert": "Heads up", "media": "Listening", "sleepy": "Idle"}
STATE_DOT = {"idle": "green", "focus": "indigo", "paused": "orange", "break": "teal",
             "celebrate": "yellow", "alert": "red", "media": "purple", "sleepy": "gray"}
TRANSIENT_MS = {"celebrate": 3500, "alert": 9000}
SLEEP_AFTER_S = 240  # idle + no mouse movement this long -> the orb dims to "Idle"

# Colour choices for the resting orb (three tones each: highlight, core, depth).
PET_COLORS = {
    "Blue": ("#64D2FF", "#0A84FF", "#5E5CE6"),
    "Mint": ("#7AF0CF", "#30D158", "#30B0C7"),
    "Peach": ("#FFC2A1", "#FF7A59", "#FF375F"),
    "Lavender": ("#D4C6FF", "#8D76FF", "#BF5AF2"),
    "Lemon": ("#FFE680", "#FFB800", "#FF9F0A"),
    "Ocean": ("#8FE3F5", "#1098AD", "#3B82F6"),
    "Ember": ("#FFB48A", "#D9622B", "#B4532A"),
    "Graphite": ("#D6D6DC", "#8E8E96", "#56565E"),
}
STATE_COLORS = {
    "focus": ("#9C9AFF", "#5E5CE6", "#0A84FF"),
    "paused": ("#FFD98A", "#E0902A", "#8A6A40"),
    "break": ("#8CF0E0", "#30C9A8", "#4AA8E8"),
    "celebrate": ("#FFF0A0", "#FFB800", "#FF5E6E"),
    "alert": ("#FFA08A", "#FF453A", "#FF9F0A"),
    "media": ("#F0A8FF", "#BF5AF2", "#FF375F"),
    "sleepy": ("#A8A8B4", "#6E6E7A", "#4A4A58"),
}
# breath period (s), breath amount, swirl speed, glow strength
MOTION = {
    "idle": (4.6, 0.032, 0.30, 0.55),
    "focus": (2.8, 0.020, 0.55, 0.70),
    "paused": (6.0, 0.012, 0.08, 0.30),
    "break": (6.5, 0.045, 0.18, 0.50),
    "celebrate": (1.3, 0.050, 1.40, 1.00),
    "alert": (0.9, 0.040, 0.90, 0.90),
    "media": (0.5, 0.000, 0.65, 0.80),  # media pulses to a beat instead of breathing
    "sleepy": (8.0, 0.018, 0.05, 0.15),
}

# Browser video keywords (lowercased title match)
_VIDEO_KEYWORDS = ("youtube", "netflix", "twitch", "vimeo", "disney+", "hulu",
                   "prime video", "hbo max", "crunchyroll")


# ---------------------------------------------------------------------------
# Media detection (Windows window titles, stdlib only; harmless elsewhere)
# ---------------------------------------------------------------------------
class MediaWatcher:
    """Detect Spotify music or browser video playback via window titles."""

    def __init__(self, interval_ms: int = 4000):
        self.timer = QTimer()
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self._poll)
        self._current: tuple[str, str] | None = None
        self.on_change = None  # callback(kind, title)

    def start(self):
        self.timer.start()

    def stop(self):
        self.timer.stop()

    @property
    def current(self):
        return self._current

    def _poll(self):
        media = self._detect()
        if media != self._current:
            self._current = media
            if self.on_change:
                self.on_change(media[0] if media else None, media[1] if media else "")

    @staticmethod
    def _detect():
        try:
            titles = _enum_window_titles()
        except Exception:
            return None
        for t in titles:
            tl = t.lower()
            if "spotify" in tl and t.strip() and tl.strip() != "spotify":
                song = t.rsplit(" - Spotify", 1)[0].rsplit(" - spotify", 1)[0]
                return ("music", song.strip())
            if any(k in tl for k in _VIDEO_KEYWORDS):
                return ("video", t)
        return None


def _enum_window_titles() -> list[str]:
    titles: list[str] = []
    user32 = ctypes.windll.user32
    proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                titles.append(buf.value)
        return True

    user32.EnumWindows(proc_type(_cb), 0)
    return titles


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------
def _mix(a: QColor, b: QColor, k: float) -> QColor:
    k = max(0.0, min(1.0, k))
    return QColor(int(a.red() + (b.red() - a.red()) * k), int(a.green() + (b.green() - a.green()) * k),
                  int(a.blue() + (b.blue() - a.blue()) * k), int(a.alpha() + (b.alpha() - a.alpha()) * k))


def _alpha(c: QColor, a: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(max(0.0, min(1.0, a)))
    return c


def paint_orb(p: QPainter, cx: float, cy: float, R: float, cols, t: float, *, swirl=0.3, glow=0.55,
              lean=QPointF(0, 0), sx=1.0, sy=1.0, dark=True):
    """Draw the orb: glow, light moving inside a glassy sphere, highlight and rim."""
    c1, c2, c3 = cols
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    # soft outer glow
    g = QRadialGradient(QPointF(cx, cy), R * 2.1)
    g.setColorAt(0.0, _alpha(c2, 0.70 * glow))
    g.setColorAt(0.45, _alpha(c2, 0.38 * glow))
    g.setColorAt(0.72, _alpha(c3, 0.12 * glow))
    g.setColorAt(1.0, _alpha(c3, 0.0))
    p.setBrush(g)
    p.drawEllipse(QPointF(cx, cy), R * 2.1, R * 2.1)

    rx, ry = R * sx, R * sy
    sphere = QPainterPath()
    sphere.addEllipse(QPointF(cx, cy), rx, ry)
    p.setClipPath(sphere)
    # base body: deep at the rim, brighter in the middle
    base = QRadialGradient(QPointF(cx, cy - ry * 0.15), R * 1.15)
    base.setColorAt(0.0, _mix(c2, c1, 0.2))
    base.setColorAt(0.6, _mix(c2, c3, 0.3))
    base.setColorAt(1.0, _mix(c3, QColor("#000000"), 0.45))
    p.setBrush(base)
    p.drawEllipse(QPointF(cx, cy), rx, ry)
    # three lights drifting inside the sphere
    for i, (col, rad, dist, speed) in enumerate(((c1, 0.85, 0.42, 1.0), (c3, 0.95, 0.50, -0.7),
                                                 (_mix(c1, c2, 0.5), 0.70, 0.30, 1.6))):
        a = t * swirl * speed + i * 2.1
        wob = 1 + 0.18 * math.sin(t * 0.9 + i * 1.7)
        px = cx + math.cos(a) * R * dist * wob + lean.x()
        py = cy + math.sin(a) * R * dist * 0.8 * wob + lean.y()
        lg = QRadialGradient(QPointF(px, py), R * rad)
        lg.setColorAt(0.0, _alpha(col, 0.95))
        lg.setColorAt(0.45, _alpha(col, 0.45))
        lg.setColorAt(1.0, _alpha(col, 0.0))
        p.setBrush(lg)
        p.drawEllipse(QPointF(px, py), R * rad, R * rad)
    # volume: light from the top left, shade at the bottom right
    vol = QRadialGradient(QPointF(cx - rx * 0.35, cy - ry * 0.45), R * 1.7)
    vol.setColorAt(0.0, QColor(255, 255, 255, 46))
    vol.setColorAt(0.5, QColor(255, 255, 255, 0))
    vol.setColorAt(1.0, QColor(0, 0, 0, 90 if dark else 60))
    p.setBrush(vol)
    p.drawEllipse(QPointF(cx, cy), rx, ry)
    # soft glassy highlight, and light bouncing back up from the bottom edge
    hl = QRadialGradient(QPointF(cx - rx * 0.28, cy - ry * 0.55), R * 0.55)
    hl.setColorAt(0.0, QColor(255, 255, 255, 80))
    hl.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setBrush(hl)
    p.drawEllipse(QPointF(cx - rx * 0.28, cy - ry * 0.55), R * 0.55, R * 0.34)
    bounce = QRadialGradient(QPointF(cx, cy + ry * 1.05), R * 0.75)
    bounce.setColorAt(0.0, _alpha(c1, 0.35))
    bounce.setColorAt(1.0, _alpha(c1, 0.0))
    p.setBrush(bounce)
    p.drawEllipse(QPointF(cx, cy + ry * 1.05), R * 0.9, R * 0.5)
    p.setClipping(False)
    # thin rim
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 55), max(1.0, R * 0.012)))
    p.drawEllipse(QPointF(cx, cy), rx, ry)
    p.restore()


def draw_eyes(p: QPainter, eyes: "pc.Eyes", kind: str, hk: float, blink: float = 1.0, look=QPointF(0, 0),
              sx: float = 1.0, sy: float = 1.0, jitter: float = 0.0):
    """The face every character shares: two capsules (or soft arcs when closed/content/happy).

    ``eyes`` says where and how big (for the orb: its centre and radius) and in which colours.
    Light eyes get a glow around them; dark eyes on a light body are drawn solid."""
    R = eyes.r
    w, h = R * 0.13, R * 0.27
    gap = R * 0.21
    ey = eyes.y + look.y() + jitter
    col, glow = eyes.color, eyes.glow
    p.save()
    for side in (-1, 1):
        ex = eyes.x + side * gap * sx + look.x()
        if kind in ("closed", "content", "happy"):
            # soft arcs: ‿ resting/sleeping, ︶ contented, ︵ pleased
            up = {"closed": 0.0, "content": 0.35, "happy": -0.55}[kind]
            path = QPainterPath(QPointF(ex - w * 0.9, ey))
            path.quadTo(QPointF(ex, ey + h * up), QPointF(ex + w * 0.9, ey))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if glow is not None:
                p.setPen(QPen(glow, w * 0.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPath(path)
            p.setPen(QPen(col, w * (0.45 if glow is not None else 0.6), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(path)
            continue
        eh = h * hk * blink * sy
        if kind == "squint":
            eh = h * hk
        rect = QRectF(ex - w / 2, ey - eh / 2, w, max(w * 0.35, eh))
        p.setPen(Qt.PenStyle.NoPen)
        if glow is not None:
            p.setBrush(glow)
            p.drawRoundedRect(rect.adjusted(-w * 0.35, -w * 0.35, w * 0.35, w * 0.35), w * 0.85, w * 0.85)
        p.setBrush(col)
        if kind == "lidded":  # flat top, like a heavy lid
            clip = QPainterPath()
            clip.addRect(QRectF(rect.left() - 2, rect.top() + rect.height() * 0.28, w + 4, rect.height()))
            p.setClipPath(clip)
        p.drawRoundedRect(rect, w / 2, min(w / 2, rect.height() / 2))
        p.setClipping(False)
    p.restore()


def orb_eyes(cx, cy, R, cols) -> "pc.Eyes":
    """The orb's eyes: white capsules glowing in its light colour, just above the centre."""
    return pc.Eyes(cx, cy - R * 0.06, R, _mix(QColor("white"), cols[0], 0.18), _alpha(cols[0], 0.55))


def character_colors(character: str, state: str, orb_color: str = "Blue"):
    """Resting colours (highlight, core, depth) of a character in a state, before easing."""
    rest = PET_COLORS.get(orb_color, PET_COLORS["Blue"]) if character == "orb" else \
        tuple(pc.PET_SPECS[character]["accent"])
    if state == "sleepy":
        return [_mix(QColor(c), QColor(STATE_COLORS["sleepy"][i]), 0.45) for i, c in enumerate(rest)]
    if state in STATE_COLORS:
        return [QColor(c) for c in STATE_COLORS[state]]
    return [QColor(c) for c in rest]


def eye_shape(state: str, late: bool = False):
    """(kind, height factor) of the eyes for a state (the widget adds the 5-poke squint)."""
    if state == "sleepy":
        return "closed", 0
    if state in ("break", "media"):
        return "content", 0  # relaxed, eyes closed in a soft arc
    if state == "celebrate":
        return "happy", 0
    if state == "alert":
        return "open", 1.25
    if state == "focus":
        return "lidded", 0.9  # heavy-lidded: concentrating
    if state == "paused":
        return "open", 0.8
    if late:
        return "lidded", 0.7
    return "open", 1.0


def paint_character(p: QPainter, character: str, cx, cy, R, scene: "pc.Scene", *, glow=0.55, lean=QPointF(0, 0)):
    """Draw a character's body; returns (Eyes, body rect). The orb is drawn exactly as before."""
    if character == "orb" or character not in pc.PAINTERS:
        paint_orb(p, cx, cy, R, scene.cols, scene.mem.get("swirl_t", scene.t), swirl=1.0, glow=glow, lean=lean,
                  sx=scene.sx, sy=scene.sy, dark=scene.dark)
        return orb_eyes(cx, cy, R, scene.cols), QRectF(cx - R, cy - R, 2 * R, 2 * R)
    return pc.PAINTERS[character](p, cx, cy, R, scene)


def render_character(character="orb", size=96, state="idle", dark=True, ctx=None, t=1.2, orb_color="Blue",
                     background=None):
    """A still picture of a character (picker thumbnails, the contact sheet). QImage, any thread."""
    from PyQt6.QtGui import QImage
    character = pc.normalize(character)
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(QColor(background) if background else Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    cols = character_colors(character, state, orb_color)
    context = pc.default_context()
    context.update(ctx or {})
    scene = pc.Scene(t=t, dt=0.0, state=state, cols=cols, tint_k=pc.TINT.get(state, 0.0), dark=dark,
                     width=float(size), running=state in ("focus", "break", "media"), ctx=context,
                     mem={"swirl_t": t * MOTION[state][2]})
    R = size * 0.3 if character != "rover" else size * 0.27
    eyes, _ = paint_character(p, character, size / 2, size / 2 + (0 if character != "dust" else size * 0.03), R,
                              scene, glow=MOTION[state][3])
    kind, hk = eye_shape(state)
    draw_eyes(p, eyes, kind, hk)
    p.end()
    return img


def render_icon(size=256, color="Blue"):
    """App icon: the orb on a dark rounded square (QImage, safe on any thread)."""
    from PyQt6.QtGui import QImage
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = float(size)
    bg = QLinearGradient(0, 0, 0, s)
    bg.setColorAt(0, QColor("#2A2A35"))
    bg.setColorAt(1, QColor("#101016"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    tile = QPainterPath()
    tile.addRoundedRect(QRectF(s * 0.04, s * 0.04, s * 0.92, s * 0.92), s * 0.22, s * 0.22)
    p.setClipPath(tile)
    p.drawPath(tile)
    cols = [QColor(c) for c in PET_COLORS.get(color, PET_COLORS["Blue"])]
    R = s * 0.24
    paint_orb(p, s / 2, s / 2, R, cols, 1.2, glow=0.9)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 235))
    for side in (-1, 1):
        ew, eh = R * 0.15, R * 0.3
        p.drawRoundedRect(QRectF(s / 2 + side * R * 0.22 - ew / 2, s / 2 - R * 0.06 - eh / 2, ew, eh), ew / 2, ew / 2)
    p.end()
    return img


def render_icon_png(size=256, color="Blue") -> bytes:
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    render_icon(size, color).save(buf, "PNG")
    return bytes(ba)


# ---------------------------------------------------------------------------
# The orb widget
# ---------------------------------------------------------------------------
class PetWidget(QWidget):
    color_changed = pyqtSignal(str)
    character_changed = pyqtSignal(str)

    FRAME_MS = 33

    def __init__(self, parent=None, pet_id: str | None = None, character: str = pc.DEFAULT_CHARACTER):
        super().__init__(parent)
        self.setObjectName("productivityPet")
        self.setMouseTracking(True)

        self.state = "idle"
        self.message = DEFAULT_MESSAGES["idle"]
        self._base_state, self._base_message = "idle", None
        self.phase = 0  # frame counter
        self._start = time.monotonic()
        self._t = 0.0
        self._last_frame = self._t

        self._break_active = False
        self._focus_active = False
        self._music = False
        self._thinking = False
        self.progress: float | None = None  # 0..1 while a session runs

        self.happiness = 0.45  # 0 (meh) .. 1 (great): brightens the glow
        self._mood = (0, 0, 0)

        self.color_name = "Blue"
        self.character = pc.normalize(character)
        self.context = pc.default_context()  # what the pets react to; see set_context
        self._mem: dict = {}  # a character's own animation (rover position, wing phase...)
        self._tint_k = 0.0
        self._t = 0.0
        if pet_id:
            self.set_pet(pet_id)

        # animated values ease toward their targets
        self._cols = character_colors(self.character, "idle", self.color_name)
        self._motion = list(MOTION["idle"])
        self._lean = QPointF(0, 0)
        self._swirl_t = 0.0  # integrated swirl angle, so speed changes stay smooth

        # interaction
        self._hover = False
        self._body = QRectF()
        self._cursor_last = QCursor.pos()
        self._last_move = self._t
        self._pet_accum = 0.0
        self._clicks: list[float] = []
        self._poke_t = -10.0
        self._spin_until = -10.0
        self._alert_t = -10.0
        self._ripples: list[tuple[float, QColor, float]] = []  # (start, colour, strength)
        self._next_beat = 0.0
        self._reaction = ""
        self._reaction_until = -1.0
        self._late = False
        self._late_checked = -10.0
        # eyes
        self._look = QPointF(0, 0)
        self._wander = QPointF(0, 0)
        self._next_wander = 0.0
        self._next_blink = 2.0
        self._blink_t = -10.0

        self.speech = QLabel(self.message)
        self.speech.setObjectName("petSpeech")
        self.speech.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.speech.setWordWrap(True)
        self.speech.setMinimumHeight(40)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addStretch(1)
        lay.addWidget(self.speech)

        self.animation_timer = QTimer(self)
        self.animation_timer.timeout.connect(self._advance_frame)
        self.animation_timer.start(self.FRAME_MS)

        self._revert = QTimer(self)
        self._revert.setSingleShot(True)
        self._revert.timeout.connect(lambda: self.set_state(self._base_state, self._base_message))

        self.media_watcher = MediaWatcher()
        self.media_watcher.on_change = self._on_media_change

    # ------------------------------------------------------------------ API
    def set_state(self, state: str, message: str | None = None):
        if state not in DEFAULT_MESSAGES:
            raise ValueError(f"Unknown pet state: {state}")
        prev = self.state
        self.state = state
        msg = (message or "").strip()
        if not msg and state == "idle":
            msg = self.mood_line()
        self.message = msg or DEFAULT_MESSAGES[state]
        if state in TRANSIENT_MS:
            self._revert.start(TRANSIENT_MS[state])
        else:
            self._revert.stop()
            self._base_state, self._base_message = state, (message or None)
        if state != "sleepy":
            self._last_move = self._t
        if state == "celebrate":
            for k in range(3):
                self._ripple(self._colors_for("celebrate")[0], 1.0, delay=k * 0.28)
        if state == "alert" and prev != "alert":
            self._alert_t = self._t
            for k in range(2):
                self._ripple(QColor(STATE_COLORS["alert"][1]), 0.9, delay=k * 0.35)
        self._reaction_until = -1
        self.speech.setText(self.message)
        self.update()

    def set_thinking(self, on: bool):
        self._thinking = bool(on)

    def set_progress(self, fraction: float | None):
        """Show a thin ring around the orb for the running session (None hides it)."""
        self.progress = None if fraction is None else max(0.0, min(1.0, float(fraction)))

    def set_mood(self, done: int, total: int, sessions: int = 0):
        """The glow grows a little brighter with finished tasks and focus sessions."""
        self._mood = (done, total, sessions)
        ratio = done / total if total else 0
        self.happiness = max(0.2, min(1.0, 0.35 + ratio * 0.4 + min(done, 6) * 0.03 + min(sessions, 6) * 0.04))
        if self.state == "idle" and not self._base_message:
            self.message = self.mood_line()
            self.speech.setText(self.message)

    def mood_line(self) -> str:
        done, total, sessions = self._mood
        if self._late_night():
            return "It's late. Consider wrapping up for today."
        if total and done == total:
            return "Everything's done for today."
        if done:
            return f"{done} of {total} done. Keep the momentum."
        if total:
            return f"{total} task{'s' if total != 1 else ''} today. Pick one and press Start."
        return DEFAULT_MESSAGES["idle"]

    def set_pet(self, pet_id: str):
        """Pick the orb's resting colour by name (unknown names are ignored)."""
        name = next((n for n in PET_COLORS if n.lower() == str(pet_id).lower()), None)
        if name:
            self.color_name = name
            self.wake(force=True)  # picking a colour should show it straight away
            self.update()

    def set_character(self, key: str):
        """Pick the companion: the orb or one of the pets (unknown keys fall back to the orb)."""
        key = pc.normalize(key)
        if key != self.character:
            self.character = key
            self._mem = {}
            self._cols = self._colors_for(self.state)
        self.wake(force=True)
        self.update()
        return key

    def set_context(self, *, sessions=None, tasks_done=None, open_tasks=None, focus_minutes=None,
                    overloaded=None, nudge=False, group_done=False):
        """The numbers the pets react to. Only the values given change; nudge and group_done are
        one-off events (the moth flickers, the night sky twinkles)."""
        c = self.context
        for key, val in (("sessions", sessions), ("tasks_done", tasks_done), ("open_tasks", open_tasks)):
            if val is not None:
                c[key] = max(0, int(val))
        if focus_minutes is not None:
            c["focus_minutes"] = max(0.0, float(focus_minutes))
        if overloaded is not None:
            c["overloaded"] = bool(overloaded)
        if nudge:
            c["nudge_t"] = self._t
        if group_done:
            c["group_done_t"] = self._t

    def wake(self, force: bool = False):
        """Activity elsewhere (the web page, a colour pick) counts as the user being back.

        Only the automatic doze is undone unless force is set; a manual "Rest" stays."""
        self._last_move = self._t
        if self.state == "sleepy" and (force or self._base_message is None):
            self.set_state("idle", "Welcome back.")

    def say(self, text: str, seconds: float = 3.0):
        """Show a short line without changing the state's message."""
        self._reaction = text
        self._reaction_until = self._t + seconds
        self.speech.setText(text)

    def start_media_watching(self):
        self.media_watcher.start()

    def stop_media_watching(self):
        self.media_watcher.stop()

    # ------------------------------------------------------------ overrides
    def sizeHint(self):
        return QSize(280, 280)

    def minimumSizeHint(self):
        return QSize(200, 210)

    def showEvent(self, event):
        self.animation_timer.start(self.FRAME_MS)
        super().showEvent(event)

    def hideEvent(self, event):
        self.animation_timer.stop()
        super().hideEvent(event)

    def enterEvent(self, e):
        self._hover = True
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.unsetCursor()
        super().leaveEvent(e)

    def mouseMoveEvent(self, e):
        pos = e.position()
        on_body = self._body.contains(pos)
        self.setCursor(Qt.CursorShape.PointingHandCursor if on_body else Qt.CursorShape.ArrowCursor)
        if on_body and hasattr(self, "_prev_pos"):
            d = pos - self._prev_pos
            self._pet_accum = min(900.0, self._pet_accum + math.hypot(d.x(), d.y()))
        self._prev_pos = pos
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self._body.contains(e.position()):
            return super().mousePressEvent(e)
        t = self._t
        self._poke_t = t
        self._ripple(self._cols[0], 0.7)
        self._clicks = [c for c in self._clicks if t - c < 2.0] + [t]
        self._blink_t = t  # a startled blink
        if len(self._clicks) >= 5:
            self._clicks.clear()
            self._spin_until = t + 2.5
            self.say("Okay, okay. I'm awake.")
            return
        if self.state == "sleepy":
            self.set_state("idle", "I'm up. I'm up.")
        elif self.state == "break":
            self.say("I'm on break too.")
        elif self.state == "focus":
            self.say("Not now. We're focusing.")
        elif self.state in ("idle", "paused"):
            self.say(random.choice(POKE_LINES + [self.mood_line()]), 4)

    def mouseDoubleClickEvent(self, e):
        if self._body.contains(e.position()):
            self._ripple(self._cols[1], 1.0)
            self._ripple(self._cols[0], 0.8, delay=0.2)

    def contextMenuEvent(self, e):
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        self.add_character_menu(menu)
        colors = menu.addMenu("Colour")
        colors.setToolTipsVisible(True)
        for name in PET_COLORS:
            act = colors.addAction(name)
            act.setCheckable(True)
            act.setChecked(name == self.color_name)
            act.triggered.connect(lambda _=False, n=name: (self.set_pet(n), self.color_changed.emit(n)))
        if self.character != "orb":  # the pets keep their own colours; the state colours still show
            colors.setEnabled(False)
            colors.menuAction().setToolTip("Colour is for the Orb. Each pet has its own colours.")
        menu.addAction("How's today going?", lambda: self.say(self.mood_line(), 4))
        if self.state == "sleepy":
            menu.addAction("Wake up", lambda: self.set_state("idle", "Welcome back."))
        elif self.state == "idle":
            menu.addAction("Rest", lambda: self.set_state("sleepy", "Resting. Click to wake."))
        menu.exec(e.globalPos())

    def add_character_menu(self, menu: QMenu, title="Character"):
        """A submenu of characters with thumbnails (also used by the sidebar's Pet menu)."""
        from PyQt6.QtGui import QActionGroup, QIcon, QPixmap
        sub = menu.addMenu(title)
        grp = QActionGroup(sub)
        for key, label in CHARACTERS:
            icon = QIcon(QPixmap.fromImage(render_character(key, 40, dark=theme.IS_DARK, orb_color=self.color_name)))
            act = sub.addAction(icon, label)
            act.setCheckable(True)
            act.setChecked(key == self.character)
            act.setActionGroup(grp)
            act.triggered.connect(lambda _=False, k=key: (self.set_character(k), self.character_changed.emit(k)))
        return sub

    # ---------------------------------------------------------- simulation
    def _colors_for(self, state):
        # Same rule as the web orb: Ready and dozing show the chosen resting colour
        # (dozing dimmed toward grey); the working states keep their own colours.
        # A pet's resting colours are its own accent; the state colours mean the same for all.
        cols = character_colors(self.character, state, self.color_name)
        if self._late and state in ("idle", "paused"):
            cols = [_mix(c, QColor(STATE_COLORS["sleepy"][i]), 0.35) for i, c in enumerate(cols)]
        # a little less saturated on a slow day, richer on a good one
        gray = QColor("#8E8E93")
        return [_mix(c, gray, (1 - self.happiness) * 0.22) for c in cols]

    def _ripple(self, color, strength=1.0, delay=0.0):
        self._ripples.append((self._t + delay, QColor(color), strength))

    def _advance_frame(self):
        self.phase += 1
        now = time.monotonic() - self._start
        dt = min(0.1, now - self._last_frame)
        self._last_frame = self._t = now
        t = now

        # inactivity -> idle (dim); movement -> wake
        cur = QCursor.pos()
        if cur != self._cursor_last:
            self._cursor_last = cur
            self._last_move = t
            if self.state == "sleepy" and self._base_message is None:
                self.set_state("idle", "Welcome back.")
        elif self.state == "idle" and t - self._last_move > SLEEP_AFTER_S:
            self.set_state("sleepy")
            self._base_message = None

        if t - self._late_checked > 30:
            self._late_checked = t
            late = self._late_night()
            if late != self._late:
                self._late = late
                if self.state == "idle" and not self._base_message:
                    self.message = self.mood_line()
                    self.speech.setText(self.message)

        # ease colours and motion toward the current state
        target = self._colors_for(self.state)
        k = 1 - math.exp(-dt * 3.0)
        self._cols = [_mix(a, b, k) for a, b in zip(self._cols, target)]
        tm = MOTION[self.state]
        self._motion = [a + (b - a) * k for a, b in zip(self._motion, tm)]
        self._tint_k += (pc.TINT.get(self.state, 0.0) - self._tint_k) * k
        self._dt = dt
        swirl = self._motion[2] * (5.0 if t < self._spin_until else 1.0) * (1.8 if self._thinking else 1.0)
        self._swirl_t += dt * swirl

        self._pet_accum *= 0.96
        if t >= self._next_blink:  # blink every few seconds, sometimes twice
            self._blink_t = t
            self._next_blink = t + (0.3 if random.random() < 0.15 else random.uniform(2.5, 6.0))

        # a faint ripple on each beat while listening
        if self.state == "media" and t >= self._next_beat:
            self._next_beat = t + 0.5
            self._ripple(self._cols[0], 0.35)
        self._ripples = [r for r in self._ripples if t - r[0] < 1.6]

        if self._reaction_until > 0 and t > self._reaction_until:
            self._reaction_until = -1
            self.speech.setText(self.message)
        self.update()

    def _late_night(self):
        h = datetime.now().hour
        return h >= 23 or h < 5

    def _on_media_change(self, kind, title):
        self._music = kind == "music"
        if kind is None:
            if self.state == "media":
                self.set_state("break" if self._break_active else "idle")
            return
        if self._break_active:
            if kind == "music":
                self.set_state("media", f"Listening: {title}" if title else DEFAULT_MESSAGES["media"])
            else:
                self.set_state("media", "Watching something. Enjoy the break.")
        elif self._focus_active:
            if kind == "video":
                self.set_state("alert", "A video is playing during focus time.")
            else:
                self.say("Music on. Good for focus.", 4)

    # ------------------------------------------------------------- drawing
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._t
        area = QRectF(0, 0, self.width(), max(60, self.speech.geometry().top() - 6))
        self._draw_header(p, area)

        body = area.adjusted(0, 24, 0, 0)
        R = max(24.0, min(body.width() * 0.22, body.height() * 0.30))
        cx, cy = body.center().x(), body.center().y()
        period, amount, _swirl, glow = self._motion
        st = self.state

        # breathing, or a beat while listening
        if st == "media":
            beat = max(0.0, math.sin(t * math.pi * 4)) ** 4
            scale = 1 + 0.045 * beat
        else:
            scale = 1 + amount * math.sin(t * 2 * math.pi / max(0.3, period))
        if st == "alert":
            k = t - self._alert_t
            if k < 2:
                scale += 0.05 * math.sin(k * 18) * math.exp(-k * 2.5)
        # click: a quick squash-and-settle
        sx = sy = scale
        k = t - self._poke_t
        if k < 0.8:
            s = math.sin(k * 20) * math.exp(-k * 6) * 0.07
            sx, sy = scale + s, scale - s

        # light inside leans toward the cursor while you hover
        target = QPointF(0, 0)
        if self._hover and st != "sleepy":
            m = self.mapFromGlobal(QCursor.pos())
            vx, vy = m.x() - cx, m.y() - cy
            d = math.hypot(vx, vy) or 1
            reach = min(1.0, d / (R * 2.5)) * R * 0.22
            target = QPointF(vx / d * reach, vy / d * reach)
        self._lean = self._lean + (target - self._lean) * 0.15
        glow = glow + (0.12 if self._hover else 0) + min(0.25, self._pet_accum / 2400) + self.happiness * 0.1

        # progress ring for a running session
        if self.progress is not None and st in ("focus", "break", "paused", "media"):
            ring = R * 1.42
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(theme.qc("fill"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawEllipse(QPointF(cx, cy), ring, ring)
            if self.progress > 0:
                pen = QPen(_alpha(self._cols[0] if theme.IS_DARK else self._cols[1], 0.95), 3,
                           Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawArc(QRectF(cx - ring, cy - ring, ring * 2, ring * 2), 90 * 16, int(-360 * 16 * self.progress))

        # ripples
        for start, col, strength in self._ripples:
            age = t - start
            if age < 0:
                continue
            r = R * (1.0 + age * 0.9)
            a = (1 - age / 1.6) ** 2 * 0.55 * strength
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_alpha(col, a), max(1.0, 2.2 * (1 - age / 1.6))))
            p.drawEllipse(QPointF(cx, cy), r, r)

        if self.character == "orb":
            paint_orb(p, cx, cy, R, self._cols, self._swirl_t, swirl=1.0, glow=glow, lean=self._lean,
                      sx=sx, sy=sy, dark=theme.IS_DARK)
            eyes, self._body = orb_eyes(cx, cy, R, self._cols), QRectF(cx - R, cy - R, 2 * R, 2 * R)
        else:
            # the pets: same simulation, their own body; time runs a little faster on a spin
            scene = pc.Scene(t=t, dt=getattr(self, "_dt", 0.033), state=st, cols=self._cols, tint_k=self._tint_k,
                             sx=sx, sy=sy, dark=theme.IS_DARK, width=float(self.width()),
                             running=self.progress is not None and st in ("focus", "break", "media"),
                             ctx=self.context, mem=self._mem,
                             motion_scale=(3.0 if t < self._spin_until else 1.0) * (1.4 if self._thinking else 1.0))
            self._dt = 0.0  # repaints without a new frame don't advance the pet's own animation
            eyes, self._body = pc.PAINTERS[self.character](p, cx, cy, R, scene)
        self._draw_eyes(p, eyes, R, t, sx, sy)

        # thinking: a light travelling around the rim
        if self._thinking and st != "sleepy":
            rr = R * 1.12
            cg = QConicalGradient(QPointF(cx, cy), -(t * 220) % 360)
            cg.setColorAt(0.0, _alpha(self._cols[0], 0.95))
            cg.setColorAt(0.25, _alpha(self._cols[2], 0.0))
            cg.setColorAt(0.75, _alpha(self._cols[2], 0.0))
            cg.setColorAt(1.0, _alpha(self._cols[0], 0.95))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(cg, max(2.0, R * 0.03), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawEllipse(QPointF(cx, cy), rr, rr)

    # ---- eyes: two capsules of light, the only "face" it has
    def _eye_shape(self):
        """(kind, height factor) for the current mood."""
        if self._t < self._spin_until:
            return "squint", 0.35
        return eye_shape(self.state, self._late)

    def _look_target(self, cx, cy, R):
        t, st = self._t, self.state
        if st in ("sleepy", "break", "media", "celebrate"):
            return QPointF(0, 0)
        if self._thinking:
            return QPointF(R * 0.12, -R * 0.12)  # glancing up while Hermes thinks
        if st == "focus":
            return QPointF(0, R * 0.08)  # eyes on the work
        if t - self._last_move > 5:  # mouse still: look around now and then
            if t > self._next_wander:
                self._next_wander = t + random.uniform(1.8, 4.0)
                self._wander = QPointF(random.uniform(-1, 1) * R * 0.12, random.uniform(-0.6, 0.6) * R * 0.08)
            return self._wander
        m = self.mapFromGlobal(QCursor.pos())
        vx, vy = m.x() - cx, m.y() - cy
        d = math.hypot(vx, vy) or 1
        k = min(1.0, d / (R * 4)) * R * 0.16
        return QPointF(vx / d * k, vy / d * k)

    def _draw_eyes(self, p, eyes, R, t, sx, sy):
        """Every character's eyes: same look-around, blinks and moods; only place and colour differ."""
        ox, oy = (eyes.x, eyes.y + eyes.r * 0.06) if self.character == "orb" else (eyes.x, eyes.y)
        tgt = self._look_target(ox, oy, R)  # the orb looks from its centre, as it always has
        self._look = self._look + (tgt - self._look) * 0.2
        kind, hk = self._eye_shape()
        bk = (t - self._blink_t) / 0.15
        blink = max(0.08, abs(1 - 2 * bk)) if 0 <= bk < 1 else 1.0
        jitter = math.sin(t * 40) * eyes.r * 0.01 if self.state == "alert" and t - self._alert_t < 1.5 else 0.0
        k = eyes.r / R if R else 1.0  # smaller faces look around less, so the eyes stay on the head
        draw_eyes(p, eyes, kind, hk, blink, QPointF(self._look.x() * k, self._look.y() * k), sx, sy, jitter)

    def _draw_header(self, p, area):
        f = QFont(self.font())
        f.setPointSizeF(9)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        label = STATE_LABELS.get(self.state, "")
        if self._thinking and self.state != "sleepy":
            label += " · Hermes is thinking"
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qc(STATE_DOT[self.state]))
        p.drawEllipse(QPointF(8, 11), 3.5, 3.5)
        p.setPen(theme.qc("secondary"))
        p.drawText(QRectF(18, 2, area.width() - 20, 18), Qt.AlignmentFlag.AlignVCenter, label)
