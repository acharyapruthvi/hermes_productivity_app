"""Pet characters for the focus companion: painters that share the orb's simulation.

PetWidget (pet_widget.py) runs one simulation for every character: the state machine, eye
behaviour, blinking, speech, pokes, ripples, the thinking light, the progress ring and the idle
greying. A character only decides how its body looks and where its two eyes sit. Each painter
draws the body and returns an ``Eyes`` anchor; the widget then draws the shared eyes there.

``PET_SPECS`` is the single table of colours, sizes and speeds. The web page (web/app.html)
draws the same characters on a canvas from this table, which web_server.snapshot() sends it,
so the desktop and the web can't drift apart. Sizes are in units of the body radius R.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF

# (key, label) in menu order. "orb" is the default and is drawn by pet_widget.paint_orb.
CHARACTERS = (("orb", "Orb"), ("dust", "Dust devil"), ("frost", "Frost"), ("tardigrade", "Tardigrade"),
              ("rover", "Pebble rover"), ("moth", "Lamp moth"), ("sky", "Night sky"))
CHARACTER_KEYS = tuple(k for k, _ in CHARACTERS)
DEFAULT_CHARACTER = "orb"

# Per state: how strongly a pet takes on the state colour (focus indigo, break teal, alert red,
# done gold, paused amber...). Ready keeps the pet's own colours.
TINT = {"idle": 0.0, "focus": 1.0, "paused": 0.8, "break": 1.0, "celebrate": 1.0, "alert": 1.0,
        "media": 1.0, "sleepy": 1.0}

PET_SPECS = {
    "tint": TINT,
    "dust": {
        # top to bottom: x radius, y radius, y centre (units of R/40), colour
        "rx": [40, 32, 23, 14, 6], "ry": [10, 8.5, 7, 5.5, 4], "y": [-24, -11, 1, 12, 21],
        "colors": ["#E39A72", "#D9825B", "#C96A44", "#B5563A", "#9C4630"],
        "sway": [1.0, 2.0, 3.2, 4.6, 6.0],
        "eye": "#3A1C10", "eye_r": 0.85,
        # spin speed (rad/s) per state: slow when ready, fast while focusing, nearly still when paused
        "spin": {"idle": 1.4, "focus": 4.2, "paused": 0.15, "break": 0.7, "celebrate": 5.0, "alert": 3.0,
                 "media": 2.4, "sleepy": 0.12},
        "particles": 6, "tint": 0.15, "line": 0.9,
        "accent": ["#F0B48E", "#D9825B", "#9C4630"],
    },
    "frost": {
        "fill": "#CDE9F5", "outline": "#5FA8C9", "facet": "#EEF8FC", "eye": "#1F4E66",
        "size": 0.92, "spike": 0.26, "eye_y": 0.24, "eye_r": 0.86,
        "crystals_max": 8, "crystal_orbit": 1.38, "crystal_size": 0.13,
        "shimmer_speed": 0.32, "melt_scale": 0.9, "tint": 0.3,
        "accent": ["#E6F5FB", "#5FA8C9", "#2F7FA3"],
    },
    "tardigrade": {
        "body": "#D7C49E", "outline": "#A68B5B", "legs": "#C3AE82", "eye": "#3E3018",
        "rx": 0.95, "ry": 0.66, "eye_y": -0.14, "eye_r": 0.8, "mouth_y": 0.13,
        "walk_speed": 7.0, "squash": [1.28, 0.7], "curl": 0.7, "tint": 0.12, "line": 0.9,
        "accent": ["#E8DBBE", "#A68B5B", "#7A6440"],
    },
    "rover": {
        "body": "#C9CDD6", "outline": "#7D828E", "panel": "#3D5A8A", "panel_line": "#7FA3D9",
        "head": "#F0A04B", "head_outline": "#B86A1E", "wheel": "#4A4D55", "hub": "#A9ADB6",
        "eye": "#3A2410", "head_r": 0.4, "mast": 0.55, "step": 0.34, "speed": 0.7, "wheel_r": 0.17,
        "tint": 0.1, "line": 0.9, "panel_tint": 0.75, "scale": 1.2,
        "accent": ["#FFC88A", "#F0A04B", "#B86A1E"],
    },
    "moth": {
        "wing": "#F2D98A", "wing_outline": "#C9A94A", "spot": "#C9A94A", "body": "#8B6B4A",
        "head": "#F6E3A6", "eye": "#3A2A10", "glow": "#FFE7A0", "glow_alpha": 0.25,
        "glow_r": [0.95, 1.75], "glow_cap_min": 45, "head_r": 0.3, "eye_r": 0.56,
        # flap speed (rad/s) and depth per state: slow when ready, slower and wider while focusing
        "flap": {"idle": [2.4, 0.32], "focus": [1.3, 0.55], "paused": [0.4, 0.15], "break": [1.6, 0.3],
                 "celebrate": [6.0, 0.5], "alert": [4.5, 0.4], "media": [3.0, 0.35], "sleepy": [0.0, 0.0]},
        "tint": 0.12, "line": 0.9,
        "accent": ["#FFF0B8", "#F2D98A", "#C9A94A"],
    },
    "sky": {
        "fill": "#2E2A5E", "outline": "#5C55A8", "star": "#FFE08A", "dot": "#B8B2E8", "eye": "#E8E2FF",
        "eye_y": -0.3, "eye_r": 0.85, "lit_max": 12, "unlit_max": 8, "dots": 11, "tint": 0.25,
        "accent": ["#FFE08A", "#7C75D0", "#2E2A5E"],
    },
}


def _mix(a: QColor, b: QColor, k: float) -> QColor:
    k = max(0.0, min(1.0, k))
    return QColor(int(a.red() + (b.red() - a.red()) * k), int(a.green() + (b.green() - a.green()) * k),
                  int(a.blue() + (b.blue() - a.blue()) * k), int(a.alpha() + (b.alpha() - a.alpha()) * k))


def _alpha(c: QColor, a: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(max(0.0, min(1.0, a)))
    return c


@dataclass
class Eyes:
    """Where the shared eyes go: centre, size (the orb uses its radius) and colours."""
    x: float
    y: float
    r: float
    color: QColor
    glow: QColor | None = None  # light eyes glow; dark eyes on a light body don't


@dataclass
class Scene:
    """One frame's input for a painter. ``mem`` keeps a character's own animation between frames."""
    t: float = 0.0
    dt: float = 0.033
    state: str = "idle"
    cols: list = field(default_factory=list)  # the eased state colours (highlight, core, depth)
    tint_k: float = 0.0  # eased TINT for the state
    sx: float = 1.0
    sy: float = 1.0
    dark: bool = True
    width: float = 280.0
    running: bool = False  # a session (focus or break) is counting down
    ctx: dict = field(default_factory=dict)
    mem: dict = field(default_factory=dict)
    motion_scale: float = 1.0


def default_context():
    return {"sessions": 0, "tasks_done": 0, "open_tasks": 0, "focus_minutes": 0.0,
            "overloaded": False, "nudge_t": -100.0, "group_done_t": -100.0}


def _ease(mem, key, target, dt, rate=3.0):
    v = mem.get(key, target)
    v += (target - v) * (1 - math.exp(-dt * rate))
    mem[key] = v
    return v


def _tinted(s: Scene, hex_color: str, amount: float) -> QColor:
    base = QColor(hex_color)
    if not s.cols:
        return base
    return _mix(base, s.cols[1], amount * s.tint_k)


def _pen(color, width):
    return QPen(color, max(1.0, width), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


# ---------------------------------------------------------------------------- painters
def paint_dust(p: QPainter, cx, cy, R, s: Scene) -> tuple[Eyes, QRectF]:
    sp = PET_SPECS["dust"]
    u = R / 40.0
    speed = sp["spin"].get(s.state, 1.0) * s.motion_scale
    spin = _ease(s.mem, "dust_speed", speed, s.dt, 2.0)
    phase = s.mem["dust_phase"] = s.mem.get("dust_phase", 0.0) + s.dt * spin
    tint = sp["tint"]
    p.save()
    p.translate(cx, cy)
    p.scale(s.sx, s.sy)
    # dust drifting off the swirl
    n = sp["particles"]
    for i in range(n):
        age = (phase * 0.18 + i / n) % 1.0
        side = -1 if i % 2 else 1
        x = side * (14 + age * 34) * u + math.sin(phase + i) * 3 * u
        y = (-16 + i * 6 - age * 18) * u
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_alpha(_tinted(s, sp["colors"][2], sp["line"]), (1 - age) * 0.7))
        p.drawEllipse(QPointF(x, y), (1.0 + 1.2 * (1 - age)) * u, (1.0 + 1.2 * (1 - age)) * u)
    eye_pos = QPointF(0, 0)
    # the state colour shows on the rims, the streaks and the dust; the body keeps its own sand colours
    state_col = s.cols[1] if s.cols else QColor(sp["colors"][1])
    outline = _mix(_alpha(QColor("#000000"), 0.12), _alpha(state_col, 0.95), s.tint_k * sp["line"])
    for i, (rx, ry, y, col) in enumerate(zip(sp["rx"], sp["ry"], sp["y"], sp["colors"])):
        x = math.sin(phase + i * 0.7) * sp["sway"][i] * u
        c = _tinted(s, col, tint)
        p.setPen(QPen(outline, max(1.0, (0.8 + 0.7 * s.tint_k) * u)))
        p.setBrush(c)
        p.drawEllipse(QPointF(x, y * u), rx * u, ry * u)
        # a lighter streak that runs around the ellipse: reads as spinning
        hx = math.cos(phase * 2.2 + i * 1.3) * rx * u * 0.62
        depth = math.sin(phase * 2.2 + i * 1.3)  # >0: front of the swirl
        p.setPen(Qt.PenStyle.NoPen)
        streak = _mix(_mix(c, QColor("#FFFFFF"), 0.35), s.cols[0] if s.cols else c, 0.8 * s.tint_k)
        p.setBrush(_alpha(streak, 0.18 + 0.32 * max(0.0, depth) + 0.2 * s.tint_k))
        p.drawEllipse(QPointF(x + hx, (y - ry * 0.15) * u), rx * u * 0.22, ry * u * 0.42)
        if i == 1:
            eye_pos = QPointF(x, y * u)
    p.restore()
    eyes = Eyes(cx + eye_pos.x() * s.sx, cy + eye_pos.y() * s.sy, R * sp["eye_r"], QColor(sp["eye"]))
    return eyes, QRectF(cx - R, cy - 36 * u, 2 * R, 62 * u)


def _hexagon(r, cx=0.0, cy=0.0):
    return [QPointF(cx + r * math.cos(math.radians(-90 + 60 * k)), cy + r * math.sin(math.radians(-90 + 60 * k)))
            for k in range(6)]  # pointy top: 0 top, 1 upper right, 5 upper left


def paint_frost(p: QPainter, cx, cy, R, s: Scene) -> tuple[Eyes, QRectF]:
    sp = PET_SPECS["frost"]
    melting = s.state in ("break", "media")
    melt = _ease(s.mem, "melt", 1.0 if melting else 0.0, s.dt, 2.0)
    shimmer = _ease(s.mem, "shimmer", 1.0 if s.state == "focus" else 0.0, s.dt, 2.0)
    r = R * sp["size"] * (1 - (1 - sp["melt_scale"]) * melt)
    tint = sp["tint"]
    fill = _tinted(s, sp["fill"], tint)
    line = _tinted(s, sp["outline"], tint * 2)
    lw = max(1.5, R * 0.045)
    # finished focus sessions today float around it as small crystals
    n = min(sp["crystals_max"], int(s.ctx.get("sessions", 0) or 0))
    for i in range(n):
        a = i * 2 * math.pi / sp["crystals_max"] + s.t * 0.25 * s.motion_scale - math.pi / 2
        orbit = R * sp["crystal_orbit"]
        px = cx + math.cos(a) * orbit
        py = cy + math.sin(a) * orbit * 0.72 + math.sin(s.t * 1.3 + i) * R * 0.04
        cr = R * sp["crystal_size"]
        p.setPen(_pen(line, lw * 0.6))
        p.setBrush(_mix(fill, QColor("#FFFFFF"), 0.3))
        p.drawPolygon(QPolygonF(_hexagon(cr, px, py)))
    p.save()
    p.translate(cx, cy)
    p.scale(s.sx, s.sy * (1 + 0.04 * melt))
    pts = _hexagon(r)
    # melting: the bottom corners droop
    for k in (2, 3, 4):
        pts[k] = QPointF(pts[k].x() * (1 - 0.06 * melt), pts[k].y() + r * 0.1 * melt)
    body = QPolygonF(pts)
    # short spikes on the three top corners
    p.setPen(_pen(line, lw))
    p.setBrush(fill)
    for k in (5, 0, 1):
        v = pts[k]
        d = math.hypot(v.x(), v.y()) or 1
        ux, uy = v.x() / d, v.y() / d
        tip = QPointF(v.x() + ux * r * sp["spike"], v.y() + uy * r * sp["spike"])
        side = QPointF(-uy * r * 0.09, ux * r * 0.09)
        p.drawPolygon(QPolygonF([v + side, tip, v - side]))
    p.drawPolygon(body)
    # lighter top facet
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_alpha(_tinted(s, sp["facet"], tint * 0.6), 0.9))
    p.drawPolygon(QPolygonF([pts[5], pts[0], pts[1], QPointF(0, -r * 0.12)]))
    # shimmer: a slow highlight sweeping across while focusing
    if shimmer > 0.02:
        path = QPainterPath()
        path.addPolygon(body)
        p.setClipPath(path)
        sweep = ((s.t * sp["shimmer_speed"] * s.motion_scale) % 1.0) * 3.2 - 1.6
        g = QLinearGradient(QPointF((sweep - 0.35) * r, -r), QPointF((sweep + 0.35) * r, r))
        g.setColorAt(0.0, QColor(255, 255, 255, 0))
        g.setColorAt(0.5, QColor(255, 255, 255, int(150 * shimmer)))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(g)
        p.drawRect(QRectF(-r * 1.2, -r * 1.2, r * 2.4, r * 2.4))
        p.setClipping(False)
    p.setPen(_pen(line, lw))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolygon(body)
    # a drip forming and falling while it melts
    if melt > 0.05:
        k = (s.t * 0.45 * s.motion_scale) % 1.0
        dy = pts[3].y() + r * 0.05 + k * k * r * 0.45
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_alpha(line, melt * (1 - k) * 0.9))
        p.drawEllipse(QPointF(0, dy), r * 0.05, r * 0.07)
    p.restore()
    eyes = Eyes(cx, cy + r * sp["eye_y"] * s.sy, R * sp["eye_r"], QColor(sp["eye"]))
    return eyes, QRectF(cx - r, cy - r * 1.25, 2 * r, r * 2.3)


def paint_tardigrade(p: QPainter, cx, cy, R, s: Scene) -> tuple[Eyes, QRectF]:
    sp = PET_SPECS["tardigrade"]
    squash = _ease(s.mem, "squash", 1.0 if s.ctx.get("overloaded") else 0.0, s.dt, 2.5)
    curl = _ease(s.mem, "curl", 1.0 if s.state == "sleepy" else 0.0, s.dt, 2.0)
    walking = s.running and s.state in ("focus", "break", "media")
    walk = _ease(s.mem, "walk", 1.0 if walking else 0.0, s.dt, 3.0)
    s.mem["walk_phase"] = s.mem.get("walk_phase", 0.0) + s.dt * sp["walk_speed"] * walk * s.motion_scale
    ph = s.mem["walk_phase"]
    wx = 1 + (sp["squash"][0] - 1) * squash
    wy = 1 + (sp["squash"][1] - 1) * squash
    rx = R * sp["rx"] * (1 - curl * (1 - sp["curl"] / sp["rx"])) * wx
    ry = R * sp["ry"] * (1 + curl * (sp["curl"] / sp["ry"] - 1)) * wy
    tint = sp["tint"]
    body = _tinted(s, sp["body"], tint)
    line = _tinted(s, sp["outline"], sp["line"])
    legs = _tinted(s, sp["legs"], tint)
    lw = max(1.5, R * 0.04)
    p.save()
    p.translate(cx, cy + R * 0.12 + (1 - wy) * R * 0.5)
    p.scale(s.sx, s.sy)
    bob = math.sin(ph * 2) * R * 0.02 * walk
    # four stubby legs (tucked in when curled up)
    if curl < 0.95:
        lh = R * 0.3 * (1 - curl)
        for i, fx in enumerate((-0.62, -0.22, 0.22, 0.62)):
            step = math.sin(ph + i * math.pi / 2) * walk
            lx = fx * rx + step * R * 0.07
            ly = ry * 0.62 - max(0.0, step) * R * 0.05
            p.setPen(_pen(line, lw * 0.8))
            p.setBrush(legs)
            p.drawRoundedRect(QRectF(lx - R * 0.11, ly, R * 0.22, lh), R * 0.1, R * 0.1)
    p.setPen(_pen(line, lw))
    p.setBrush(body)
    p.drawEllipse(QPointF(0, bob), rx, ry)
    # two faint segment arcs
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(_pen(_alpha(line, 0.35 * (1 - curl * 0.5)), lw * 0.8))
    for fx in (-0.42, 0.42):
        arc = QPainterPath(QPointF(fx * rx, bob - ry * 0.78))
        arc.quadTo(QPointF(fx * rx * 1.12, bob), QPointF(fx * rx, bob + ry * 0.78))
        p.drawPath(arc)
    # a tiny mouth dot under the eyes
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(sp["eye"]))
    p.drawEllipse(QPointF(0, bob + R * sp["mouth_y"] * wy), R * 0.035, R * 0.035)
    p.restore()
    oy = cy + R * 0.12 + (1 - wy) * R * 0.5
    eyes = Eyes(cx, oy + (bob + R * sp["eye_y"] * wy) * s.sy, R * sp["eye_r"] * min(1.0, 0.75 + 0.25 * wy),
                QColor(sp["eye"]))
    return eyes, QRectF(cx - rx, oy - ry, 2 * rx, 2 * ry + R * 0.3)


def paint_rover(p: QPainter, cx, cy, R, s: Scene) -> tuple[Eyes, QRectF]:
    sp = PET_SPECS["rover"]
    R *= sp["scale"]  # a small machine: drawn a bit larger so the face on its head reads
    tint = sp["tint"]
    half = max(0.0, s.width / 2 - R * 0.95)  # how far it can drive either way inside the widget
    span = 2 * half
    steps = int(s.ctx.get("tasks_done", 0) or 0)
    target = ((steps * sp["step"] * R) % span) - half if span > 1 else 0.0
    x = s.mem.get("rover_x", target)
    prev = s.mem.get("rover_steps", steps)
    if steps > prev and target < x - 1:  # drove past the right edge: come back in from the left
        x = -half
    move = sp["speed"] * R * s.dt * s.motion_scale
    moving = abs(target - x) > 0.5
    x = target if abs(target - x) <= move else x + math.copysign(move, target - x)
    s.mem["rover_x"], s.mem["rover_steps"] = x, steps
    if moving:
        s.mem["wheel_a"] = s.mem.get("wheel_a", 0.0) + move / max(1.0, R * sp["wheel_r"])
    parked = s.state == "sleepy"
    mast = _ease(s.mem, "mast", 0.0 if parked else 1.0, s.dt, 2.5)
    lw = max(1.5, R * 0.035)
    bx, by = cx + x, cy + R * 0.48
    bw, bh = R * 1.3, R * 0.42
    p.save()
    p.translate(bx, by)
    p.scale(s.sx, s.sy)
    # mast and head (the head carries the eyes)
    hr = R * sp["head_r"]
    top = -bh / 2
    head_y = top - R * 0.08 - R * sp["mast"] * mast - hr * (0.55 + 0.45 * mast)
    p.setPen(_pen(_tinted(s, sp["outline"], sp["line"]), lw * 1.4))
    p.drawLine(QPointF(0, top), QPointF(0, head_y + hr * 0.5))
    # wheels
    wr = R * sp["wheel_r"]
    a = s.mem.get("wheel_a", 0.0)
    for fx in (-0.45, 0.0, 0.45):
        wx = fx * R
        wy = bh / 2 + wr * 0.35
        p.setPen(_pen(QColor("#2E3036"), lw))
        p.setBrush(QColor(sp["wheel"]))
        p.drawEllipse(QPointF(wx, wy), wr, wr)
        p.setPen(_pen(QColor(sp["hub"]), lw * 0.8))
        for k in range(3):
            aa = a + k * 2 * math.pi / 3
            p.drawLine(QPointF(wx, wy), QPointF(wx + math.cos(aa) * wr * 0.75, wy + math.sin(aa) * wr * 0.75))
    # body with a solar panel strip
    p.setPen(_pen(_tinted(s, sp["outline"], sp["line"]), lw))
    p.setBrush(_tinted(s, sp["body"], tint))
    p.drawRoundedRect(QRectF(-bw / 2, -bh / 2, bw, bh), R * 0.1, R * 0.1)
    panel = QRectF(-bw / 2 + R * 0.07, -bh / 2 + R * 0.06, bw - R * 0.14, bh * 0.38)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_tinted(s, sp["panel"], sp["panel_tint"]))
    p.drawRoundedRect(panel, R * 0.03, R * 0.03)
    p.setPen(_pen(_alpha(QColor(sp["panel_line"]), 0.7), max(1.0, lw * 0.5)))
    for k in range(1, 5):
        xx = panel.left() + panel.width() * k / 5
        p.drawLine(QPointF(xx, panel.top() + 1), QPointF(xx, panel.bottom() - 1))
    p.setPen(_pen(_tinted(s, sp["head_outline"], sp["line"]), lw))
    p.setBrush(_tinted(s, sp["head"], tint))
    p.drawEllipse(QPointF(0, head_y), hr, hr * 0.92)
    p.restore()
    eyes = Eyes(bx, by + head_y * s.sy, hr * 1.7, QColor(sp["eye"]))
    return eyes, QRectF(bx - bw / 2, by + head_y - hr, bw, -head_y + hr + bh / 2 + wr * 1.4)


def paint_moth(p: QPainter, cx, cy, R, s: Scene) -> tuple[Eyes, QRectF]:
    sp = PET_SPECS["moth"]
    tint = sp["tint"]
    speed, depth = sp["flap"].get(s.state, [2.0, 0.3])
    spd = _ease(s.mem, "flap_speed", speed * s.motion_scale, s.dt, 2.0)
    dep = _ease(s.mem, "flap_depth", depth, s.dt, 2.0)
    ph = s.mem["flap_phase"] = s.mem.get("flap_phase", 0.0) + s.dt * spd
    flap = 1 - dep * (0.5 + 0.5 * math.sin(ph))  # 1 = wings spread
    # the lamp glow grows with minutes of unbroken focus, and flickers when the nudge fires
    mins = 0.0 if s.state == "sleepy" else min(float(s.ctx.get("focus_minutes", 0) or 0), sp["glow_cap_min"])
    grow = mins / sp["glow_cap_min"]
    gr = R * (sp["glow_r"][0] + (sp["glow_r"][1] - sp["glow_r"][0]) * grow)
    ga = sp["glow_alpha"] * (0.55 + 0.45 * grow)
    since = s.t - float(s.ctx.get("nudge_t", -100.0))
    if 0 <= since < 5:
        ga *= 0.35 + 0.35 * abs(math.sin(s.t * 23) * math.sin(s.t * 7.3))
    glow_col = _mix(QColor(sp["glow"]), s.cols[1] if s.cols else QColor(sp["glow"]), 0.5 * s.tint_k)
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_alpha(glow_col, ga))
    p.drawEllipse(QPointF(cx, cy), gr, gr)
    p.translate(cx, cy)
    p.scale(s.sx, s.sy)
    wing = _tinted(s, sp["wing"], tint)
    line = _tinted(s, sp["wing_outline"], sp["line"])
    lw = max(1.5, R * 0.035)
    for side in (-1, 1):
        for (ox, oy, rx, ry, rot, spot) in ((0.5, -0.12, 0.56, 0.4, 28, True), (0.36, 0.36, 0.38, 0.28, -22, False)):
            p.save()
            p.translate(side * R * 0.08, 0)
            p.scale(flap, 1.0)
            p.translate(side * R * (ox - 0.08), R * oy)
            p.rotate(side * rot)
            p.setPen(_pen(line, lw))
            p.setBrush(wing)
            p.drawEllipse(QPointF(0, 0), R * rx, R * ry)
            if spot:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_alpha(_tinted(s, sp["spot"], sp["line"]), 0.8))
                p.drawEllipse(QPointF(side * R * 0.12, 0), R * 0.11, R * 0.11)
            p.restore()
    p.setPen(_pen(_mix(QColor(sp["body"]), QColor("#000000"), 0.25), lw * 0.8))
    p.setBrush(QColor(sp["body"]))
    p.drawEllipse(QPointF(0, R * 0.18), R * 0.13, R * 0.42)
    hr = R * sp["head_r"]
    hy = -R * 0.36
    # antennae
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(_pen(QColor(sp["body"]), lw))
    for side in (-1, 1):
        a = QPainterPath(QPointF(side * hr * 0.35, hy - hr * 0.8))
        a.quadTo(QPointF(side * hr * 0.5, hy - hr * 1.9), QPointF(side * hr * 1.35, hy - hr * 2.05))
        p.drawPath(a)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(sp["body"]))
    for side in (-1, 1):
        p.drawEllipse(QPointF(side * hr * 1.35, hy - hr * 2.05), R * 0.04, R * 0.04)
    p.setPen(_pen(line, lw))
    p.setBrush(_tinted(s, sp["head"], tint * 0.5))
    p.drawEllipse(QPointF(0, hy), hr, hr)
    p.restore()
    eyes = Eyes(cx, cy + hy * s.sy, R * sp["eye_r"], QColor(sp["eye"]))
    return eyes, QRectF(cx - R * 1.05, cy - R * 1.0, R * 2.1, R * 1.75)


def _sky_points(n, R):
    """Where the chain of stars sits: a gentle zigzag across the lower half."""
    if n <= 0:
        return []
    pts = []
    for k in range(n):
        f = k / (n - 1) if n > 1 else 0.5
        pts.append(QPointF((-0.68 + 1.36 * f) * R, (0.3 + 0.2 * math.sin(k * 1.9 + 0.6)) * R))
    return pts


def paint_sky(p: QPainter, cx, cy, R, s: Scene) -> tuple[Eyes, QRectF]:
    sp = PET_SPECS["sky"]
    tint = sp["tint"]
    lit = min(sp["lit_max"], int(s.ctx.get("tasks_done", 0) or 0))
    unlit = min(sp["unlit_max"], int(s.ctx.get("open_tasks", 0) or 0))
    lw = max(1.5, R * 0.04)
    p.save()
    p.translate(cx, cy)
    p.scale(s.sx, s.sy)
    p.setPen(_pen(_tinted(s, sp["outline"], tint * 3), lw))
    p.setBrush(_tinted(s, sp["fill"], tint))
    p.drawEllipse(QPointF(0, 0), R, R)
    # dim background dots, twinkling a little
    p.setPen(Qt.PenStyle.NoPen)
    for k in range(sp["dots"]):
        a = k * 2.399963  # golden angle: spread evenly, same every frame
        d = R * (0.25 + 0.65 * ((k * 0.618) % 1.0))
        tw = 0.22 + 0.13 * math.sin(s.t * 1.1 * s.motion_scale + k * 1.7)
        p.setBrush(_alpha(QColor(sp["dot"]), tw))
        p.drawEllipse(QPointF(math.cos(a) * d, math.sin(a) * d * 0.9), R * 0.018, R * 0.018)
    pts = _sky_points(lit + unlit, R)
    star = QColor(sp["star"])
    tw_age = s.t - float(s.ctx.get("group_done_t", -100.0))
    # the chain: lit stars joined by lines; the waiting ones are faint, with a faint dotted way ahead
    if lit > 1:
        p.setPen(_pen(_alpha(star, 0.75), lw * 0.7))
        for a, b in zip(pts[:lit - 1], pts[1:lit]):
            p.drawLine(a, b)
    if unlit and lit:
        dash = QPen(_alpha(star, 0.22), lw * 0.5, Qt.PenStyle.DotLine)
        p.setPen(dash)
        p.drawLine(pts[lit - 1], pts[lit])
    for k, pt in enumerate(pts):
        if k < lit:
            boost = 0.0
            if 0 <= tw_age < 3:  # a twinkle running along the chain when a group is done
                boost = math.exp(-((tw_age - k * 0.14) / 0.12) ** 2)
            r = R * (0.06 + 0.05 * boost)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_alpha(star, 0.25 + 0.4 * boost))
            p.drawEllipse(pt, r * 2.0, r * 2.0)
            p.setBrush(star)
            p.drawPolygon(QPolygonF([pt + QPointF(0, -r * 1.5), pt + QPointF(r * 0.45, 0), pt + QPointF(0, r * 1.5),
                                     pt + QPointF(-r * 0.45, 0)]))
            p.drawPolygon(QPolygonF([pt + QPointF(-r * 1.5, 0), pt + QPointF(0, r * 0.45), pt + QPointF(r * 1.5, 0),
                                     pt + QPointF(0, -r * 0.45)]))
        else:
            p.setPen(_pen(_alpha(star, 0.3), max(1.0, lw * 0.45)))
            p.setBrush(_alpha(star, 0.08))
            p.drawEllipse(pt, R * 0.035, R * 0.035)
    p.restore()
    eye = QColor(sp["eye"])
    eyes = Eyes(cx, cy + R * sp["eye_y"] * s.sy, R * sp["eye_r"], eye, _alpha(eye, 0.35))
    return eyes, QRectF(cx - R, cy - R, 2 * R, 2 * R)


PAINTERS = {"dust": paint_dust, "frost": paint_frost, "tardigrade": paint_tardigrade, "rover": paint_rover,
            "moth": paint_moth, "sky": paint_sky}


def normalize(key) -> str:
    """A known character key, or the orb for anything else (old or hand-edited data)."""
    key = str(key or "").strip().lower()
    return key if key in CHARACTER_KEYS else DEFAULT_CHARACTER
