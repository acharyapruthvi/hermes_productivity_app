"""Colour themes for the app, in light and dark, following the system or a fixed appearance.

A theme is a set of colour overrides on top of the base LIGHT/DARK palettes (see THEMES).
``configure()`` picks the theme, the appearance (system/light/dark) and an optional custom accent;
``apply()`` restyles the whole app. The web page gets the same colours from ``web_vars()``.

Everything that paints its own colours (calendar, pet, icons) reads from
``theme.C`` at paint time, so switching appearance only needs ``apply()``.
"""
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QApplication

LIGHT = {
    "window": "#F5F5F7", "sidebar": "#EAEAEE", "card": "#FFFFFF", "elevated": "#FFFFFF",
    "text": "#1D1D1F", "secondary": "#6E6E73", "tertiary": "#AEAEB2",
    "separator": "rgba(0,0,0,0.08)", "fill": "rgba(118,118,128,0.12)", "fill_hover": "rgba(118,118,128,0.20)",
    "input": "rgba(118,118,128,0.10)",
    "accent": "#007AFF", "accent_hover": "#0A6CDB", "accent_soft": "rgba(0,122,255,0.12)",
    "red": "#FF3B30", "green": "#34C759", "orange": "#FF9500", "yellow": "#FFCC00",
    "purple": "#AF52DE", "pink": "#FF2D55", "teal": "#30B0C7", "indigo": "#5856D6", "gray": "#8E8E93",
    "bubble_me": "#007AFF", "bubble_them": "#E9E9EB", "bubble_them_text": "#1D1D1F",
    "grid": "rgba(0,0,0,0.07)", "today_fill": "rgba(0,122,255,0.05)",
}
DARK = {
    "window": "#1C1C1E", "sidebar": "#252527", "card": "#2C2C2E", "elevated": "#3A3A3C",
    "text": "#F5F5F7", "secondary": "#98989D", "tertiary": "#636366",
    "separator": "rgba(255,255,255,0.09)", "fill": "rgba(118,118,128,0.24)", "fill_hover": "rgba(118,118,128,0.34)",
    "input": "rgba(118,118,128,0.20)",
    "accent": "#0A84FF", "accent_hover": "#409CFF", "accent_soft": "rgba(10,132,255,0.20)",
    "red": "#FF453A", "green": "#30D158", "orange": "#FF9F0A", "yellow": "#FFD60A",
    "purple": "#BF5AF2", "pink": "#FF375F", "teal": "#40C8E0", "indigo": "#5E5CE6", "gray": "#98989D",
    "bubble_me": "#0A84FF", "bubble_them": "#3A3A3C", "bubble_them_text": "#F5F5F7",
    "grid": "rgba(255,255,255,0.08)", "today_fill": "rgba(10,132,255,0.08)",
}

C = dict(LIGHT)
IS_DARK = False
GLASS = False  # True when the main window has a Windows 11 acrylic backdrop

FONT_STACK = ('"SF Pro Text", "SF Pro Display", -apple-system, "Segoe UI Variable Text", '
              '"Segoe UI", "Helvetica Neue", Arial, sans-serif')


def qc(name, alpha=None):
    """QColor for a palette key (handles rgba() strings)."""
    v = C.get(name, name)
    if v.startswith("rgba"):
        r, g, b, a = [x.strip() for x in v[5:-1].split(",")]
        col = QColor(int(r), int(g), int(b), int(float(a) * 255))
    else:
        col = QColor(v)
    if alpha is not None:
        col.setAlpha(int(alpha))
    return col


def system_is_dark():
    app = QApplication.instance()
    try:
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:  # Qt < 6.5 or no app
        return False


# ---------------------------------------------------------------------------
# Themes: each one overrides a few base colours in light and in dark. "accent2" is the second stop of
# the button gradient. Hover, soft fills and chat bubbles are derived from the accent.
# ---------------------------------------------------------------------------
THEMES = {
    "classic": {"label": "Classic", "orb": "Blue", "light": {}, "dark": {}},
    "forest": {"label": "Forest", "orb": "Mint",
               "light": {"accent": "#2F855A", "accent2": "#2C7A7B", "window": "#F2F5F0", "sidebar": "#E3EADF",
                         "card": "#FFFFFF", "elevated": "#FFFFFF"},
               "dark": {"accent": "#38A169", "accent2": "#319795", "window": "#141A16", "sidebar": "#1B231E",
                        "card": "#212A24", "elevated": "#2C372F"}},
    "sunset": {"label": "Sunset", "orb": "Peach",
               "light": {"accent": "#D9480F", "accent2": "#C2255C", "window": "#FBF5F0", "sidebar": "#F1E5DA",
                         "card": "#FFFFFF", "elevated": "#FFFFFF"},
               "dark": {"accent": "#E8590C", "accent2": "#D6336C", "window": "#1D1614", "sidebar": "#261C19",
                        "card": "#2E2320", "elevated": "#3B2E2A"}},
    "ocean": {"label": "Ocean", "orb": "Ocean",
              "light": {"accent": "#0B7285", "accent2": "#1C64F2", "window": "#F0F5F8", "sidebar": "#DFEAF0",
                        "card": "#FFFFFF", "elevated": "#FFFFFF"},
              "dark": {"accent": "#1098AD", "accent2": "#3B82F6", "window": "#0E191D", "sidebar": "#13222A",
                       "card": "#1A2B33", "elevated": "#24393F"}},
    "lavender": {"label": "Lavender", "orb": "Lavender",
                 "light": {"accent": "#7048E8", "accent2": "#C2255C", "window": "#F6F4FB", "sidebar": "#EAE5F5",
                           "card": "#FFFFFF", "elevated": "#FFFFFF"},
                 "dark": {"accent": "#845EF7", "accent2": "#E64980", "window": "#17141E", "sidebar": "#1F1B29",
                          "card": "#272233", "elevated": "#332D42"}},
    "mars": {"label": "Mars", "orb": "Ember",
             "light": {"accent": "#B4532A", "accent2": "#C77D1E", "window": "#F8F2EC", "sidebar": "#ECE0D5",
                       "card": "#FFFDFB", "elevated": "#FFFDFB"},
             "dark": {"accent": "#CC6236", "accent2": "#D9902B", "window": "#1B1411", "sidebar": "#231A16",
                      "card": "#2C211C", "elevated": "#3A2C25"}},
    "graphite": {"label": "Graphite", "orb": "Graphite",
                 "light": {"accent": "#3A3A3C", "accent2": "#636366"},
                 "dark": {"accent": "#7C7C82", "accent2": "#5A5A60", "window": "#161617", "sidebar": "#1E1E20",
                          "card": "#262628", "elevated": "#323235"}},
}
APPEARANCES = ("system", "light", "dark")
THEME = "classic"
APPEARANCE = "system"
CUSTOM_ACCENT = ""  # "#RRGGBB" overrides the theme's accent in both light and dark


def _hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _hex(rgb):
    return "#" + "".join(f"{max(0, min(255, round(v))):02X}" for v in rgb)


def _mix_hex(a, b, k):
    ra, rb = _hex_rgb(a), _hex_rgb(b)
    return _hex([x + (y - x) * k for x, y in zip(ra, rb)])


def _rgba_hex(h, a):
    r, g, b = _hex_rgb(h)
    return f"rgba({r},{g},{b},{a})"


def _luminance(h):
    def f(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _hex_rgb(h)
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable_accent(h, min_ratio=3.0):
    """Darken a custom accent until white button text on it is readable."""
    for _ in range(20):
        if contrast("#FFFFFF", h) >= min_ratio:
            break
        h = _mix_hex(h, "#000000", 0.08)
    return h


def fit_accent(h, card, min_ratio=3.0):
    """Adjust a custom accent so white text on it AND the accent on the card both reach min_ratio.

    Darkens first (for white text); if it is then too dark for the card (a dark theme), lightens toward white
    in small steps until both hold. If no step satisfies both, keeps the step with the best worse-ratio."""
    h = readable_accent(h, min_ratio)
    if contrast(h, card) >= min_ratio:
        return h
    best, best_score = h, -1.0
    for i in range(1, 51):
        cand = _mix_hex(h, "#FFFFFF", i / 50)
        a, b = contrast("#FFFFFF", cand), contrast(cand, card)
        if a >= min_ratio and b >= min_ratio:
            return cand
        if min(a, b) > best_score:
            best, best_score = cand, min(a, b)
    return best


def valid_hex(value):
    v = str(value or "").strip()
    return len(v) == 7 and v.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in v[1:])


def palette(theme_key="classic", dark=False, custom_accent=""):
    """The full colour dict for a theme in light or dark (no Qt needed)."""
    base = dict(DARK if dark else LIGHT)
    spec = THEMES.get(theme_key, THEMES["classic"])
    over = dict(spec["dark" if dark else "light"])
    accent = over.pop("accent", base["accent"])
    accent2 = over.pop("accent2", base["indigo"])
    if valid_hex(custom_accent):
        accent = custom_accent.upper()
        if dark:  # a little lighter so it reads on dark surfaces
            accent = _mix_hex(accent, "#FFFFFF", 0.12)
        accent = fit_accent(accent, over.get("card", base["card"]))
        accent2 = _mix_hex(accent, "#5856D6", 0.45)
    base.update(over)
    if accent != base["accent"] or spec is not THEMES["classic"] or valid_hex(custom_accent):
        base.update({
            "accent": accent,
            "accent_hover": _mix_hex(accent, "#FFFFFF", 0.22) if dark else _mix_hex(accent, "#000000", 0.12),
            "accent_soft": _rgba_hex(accent, 0.20 if dark else 0.12),
            "bubble_me": accent,
            "today_fill": _rgba_hex(accent, 0.08 if dark else 0.05),
        })
        base["indigo"] = accent2
        if over.get("elevated"):
            base["bubble_them"] = over["elevated"] if dark else _mix_hex(over.get("window", base["window"]), "#000000", 0.06)
    return base


def configure(theme_key=None, appearance=None, custom_accent=None):
    """Choose the theme, appearance and custom accent (unknown values are ignored). Call apply() after."""
    global THEME, APPEARANCE, CUSTOM_ACCENT
    if theme_key in THEMES:
        THEME = theme_key
    if appearance in APPEARANCES:
        APPEARANCE = appearance
    if custom_accent is not None:
        CUSTOM_ACCENT = custom_accent.upper() if valid_hex(custom_accent) else ""


def wants_dark():
    if APPEARANCE == "dark":
        return True
    if APPEARANCE == "light":
        return False
    return system_is_dark()


# web page CSS variable -> palette key
_WEB_KEYS = {"--window": "window", "--sidebar": "sidebar", "--card": "card", "--elevated": "elevated",
             "--text": "text", "--sub": "secondary", "--ter": "tertiary", "--accent": "accent",
             "--accent2": "accent_hover", "--accentSoft": "accent_soft", "--indigo": "indigo",
             "--themBubble": "bubble_them", "--sep": "separator", "--fill": "fill", "--fill2": "fill_hover",
             "--grid": "grid", "--red": "red", "--green": "green", "--orange": "orange", "--yellow": "yellow",
             "--purple": "purple", "--pink": "pink", "--teal": "teal", "--gray": "gray"}


def web_vars():
    """The current theme as CSS variables for the web page, in light and dark.

    Each mode has every variable that differs between light and dark, so a fixed appearance
    ("always dark" on a Mac in light mode) can use one set on its own."""
    out = {"theme": THEME, "appearance": APPEARANCE, "accent": CUSTOM_ACCENT}
    for mode, dark in (("light", False), ("dark", True)):
        c = palette(THEME, dark, CUSTOM_ACCENT)
        v = {css: c[key] for css, key in _WEB_KEYS.items()}
        v["--glass"] = _rgba_hex(c["card"], 0.58 if dark else 0.62)
        v["--glass-side"] = _rgba_hex(c["sidebar"], 0.55)
        v["--glass-edge"] = "rgba(255,255,255,.08)" if dark else "rgba(255,255,255,.75)"
        v["--glass-shadow"] = ("0 10px 40px rgba(0,0,0,.35)" if dark
                               else "0 10px 40px rgba(20,20,60,.08), 0 1px 2px rgba(0,0,0,.04)")
        v["--shadow"] = "rgba(0,0,0,.27)" if dark else "rgba(0,0,0,.13)"
        v["--ambient-1"] = _rgba_hex(c["accent"], 0.20 if dark else 0.16)
        v["--ambient-2"] = _rgba_hex(c["indigo"], 0.16 if dark else 0.13)
        v["--ambient-3"] = "rgba(48,201,168,.12)"
        out[mode] = v
    return out


def set_mode(dark):
    global IS_DARK
    IS_DARK = bool(dark)
    C.clear()
    C.update(palette(THEME, IS_DARK, CUSTOM_ACCENT))


def _chevron_file():
    """A small down-chevron PNG for combo boxes (Qt stylesheets need an image file)."""
    import tempfile
    from pathlib import Path
    path = Path(tempfile.gettempdir()) / "hermes_hub_chevron.png"
    if not path.exists() and QApplication.instance() is not None:
        pm = QPixmap(24, 24)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#8E8E93"), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline([QPointF(6, 9), QPointF(12, 15), QPointF(18, 9)])
        p.end()
        pm.save(str(path))
    return path.as_posix()


def _rgba(hex_color, a):
    c = QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{a})"


def surfaces():
    """Background colours; translucent when the window has a glass (acrylic) backdrop."""
    c = C
    if GLASS:
        return {
            "window": "transparent",
            "sidebar": _rgba(c["sidebar"], 0.38),
            "page": _rgba(c["window"], 0.80 if IS_DARK else 0.78),
            "card": _rgba(c["card"], 0.70 if IS_DARK else 0.74),
            "card_border": "rgba(255,255,255,0.10)" if IS_DARK else "rgba(255,255,255,0.85)",
        }
    return {"window": c["window"], "sidebar": c["sidebar"], "page": c["window"], "card": c["card"],
            "card_border": c["separator"]}


def stylesheet():
    c = C
    s = surfaces()
    grad = f"qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {c['accent']}, stop:1 {c['indigo']})"
    grad_hover = f"qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {c['accent_hover']}, stop:1 {c['purple']})"
    return f"""
* {{ font-family: {FONT_STACK}; font-size: 13px; color: {c['text']}; }}
QMainWindow {{ background: {s['window']}; }}
QDialog, QMessageBox, QInputDialog {{ background: {c['window']}; }}
QWidget#page {{ background: {s['page']}; }}
QWidget#sidebar {{ background: {s['sidebar']}; border-right: 1px solid {c['separator']}; }}
QLabel {{ background: transparent; border: none; }}
QLabel#appName {{ font-size: 17px; font-weight: 800; letter-spacing: -0.3px; }}
QLabel#sideSection {{ color: {c['secondary']}; font-size: 11px; font-weight: 600; }}
QLabel#largeTitle {{ font-size: 32px; font-weight: 800; letter-spacing: -0.9px; }}
QLabel#title2 {{ font-size: 19px; font-weight: 700; letter-spacing: -0.3px; }}
QLabel#headline {{ font-size: 15px; font-weight: 600; }}
QLabel#subtitle {{ color: {c['secondary']}; font-size: 15px; font-weight: 500; }}
QLabel#muted, QLabel#caption {{ color: {c['secondary']}; }}
QLabel#caption {{ font-size: 12px; }}
QLabel#hermes {{ color: {c['secondary']}; }}
QLabel#status {{ color: {c['secondary']}; font-size: 12px; }}
QLabel#timer {{ font-size: 60px; font-weight: 200; letter-spacing: -1px; }}
QLabel#focusLabel {{ color: {c['secondary']}; font-weight: 500; }}
QLabel#bigTemp {{ font-size: 34px; font-weight: 200; }}
QLabel#weatherIcon {{ font-size: 30px; }}

QFrame#card {{ background: {s['card']}; border: 1px solid {s['card_border']}; border-radius: 18px; }}
QFrame#tile {{ background: {c['fill']}; border: none; border-radius: 12px; }}
QFrame#hline {{ background: {c['separator']}; border: none; max-height: 1px; min-height: 1px; }}

QPushButton {{ background: {c['fill']}; border: none; border-radius: 9px; padding: 6px 14px; font-weight: 500; }}
QPushButton:hover {{ background: {c['fill_hover']}; }}
QPushButton:pressed {{ background: {c['fill']}; }}
QPushButton:disabled {{ color: {c['tertiary']}; }}
QPushButton#primary {{ background: {grad}; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: {grad_hover}; }}
QPushButton#primary:disabled {{ background: {c['fill']}; color: {c['tertiary']}; }}
QPushButton#plain {{ background: transparent; color: {c['accent']}; padding: 4px 6px; font-weight: 600; }}
QPushButton#plain:hover {{ color: {c['accent_hover']}; background: transparent; }}
QPushButton#plain:disabled {{ color: {c['tertiary']}; }}
QPushButton#icon {{ background: transparent; padding: 4px; border-radius: 8px; }}
QPushButton#icon:hover {{ background: {c['fill']}; }}
QPushButton#danger {{ background: transparent; color: {c['red']}; }}
QPushButton#danger:hover {{ background: {c['fill']}; }}
QPushButton#stop {{ background: transparent; color: {c['red']}; padding: 6px 10px; }}
QPushButton#stop:disabled {{ color: {c['tertiary']}; }}
QPushButton#round {{ border-radius: 22px; padding: 0; font-size: 14px; font-weight: 600; }}
QPushButton#roundPrimary {{ border-radius: 22px; padding: 0; font-size: 14px; font-weight: 600;
    background: {grad}; color: white; }}
QPushButton#roundPrimary:hover {{ background: {grad_hover}; }}
QPushButton::menu-indicator {{ image: none; width: 0; }}

QPushButton#nav {{ background: transparent; text-align: left; padding: 7px 10px; border-radius: 9px;
    font-size: 13px; font-weight: 500; }}
QPushButton#nav:hover {{ background: {c['fill']}; }}
QPushButton#nav:checked {{ background: {c['accent_soft']}; }}
QFrame#banner {{ background: {c['accent_soft']}; border-radius: 10px; }}

QFrame#segmented {{ background: {c['fill']}; border-radius: 10px; }}
QFrame#segmented QPushButton {{ background: transparent; border-radius: 8px; padding: 5px 14px; font-weight: 500; }}
QFrame#segmented QPushButton:checked {{ background: {c['elevated']}; border: 1px solid {c['separator']};
    font-weight: 600; }}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDateEdit, QTimeEdit {{
    background: {c['input']}; border: 1px solid transparent; border-radius: 10px; padding: 7px 10px;
    selection-background-color: {c['accent']}; selection-color: white; }}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus,
QDateEdit:focus, QTimeEdit:focus {{ border: 1px solid {c['accent']}; }}
QLineEdit#search {{ border-radius: 18px; padding: 8px 14px; }}
QLineEdit#newTask {{ background: transparent; border: none; padding: 6px 2px; font-size: 14px; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox::down-arrow {{ image: url({_chevron_file()}); width: 12px; height: 12px; margin-right: 8px; }}
QComboBox QAbstractItemView {{ background: {c['elevated']}; border: 1px solid {c['separator']}; border-radius: 10px;
    selection-background-color: {c['accent']}; selection-color: white; padding: 4px; outline: none; }}

QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ padding: 0; border: none; }}
QListWidget::item:selected {{ background: transparent; }}

QCheckBox {{ spacing: 8px; }}
QMenu {{ background: {c['elevated']}; border: 1px solid {c['separator']}; border-radius: 12px; padding: 5px; }}
QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 7px; }}
QMenu::item:selected {{ background: {c['accent']}; color: white; }}
QMenu::item:disabled {{ color: {c['tertiary']}; }}
QMenu::separator {{ height: 1px; background: {c['separator']}; margin: 4px 8px; }}
QToolTip {{ background: {c['elevated']}; color: {c['text']}; border: 1px solid {c['separator']}; padding: 5px 8px;
    border-radius: 8px; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['fill_hover']}; border-radius: 3px; min-height: 30px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {c['gray']}; }}
QScrollBar:horizontal {{ height: 0; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; width: 0; background: none; }}
QStatusBar {{ color: {c['secondary']}; background: {s['page']}; font-size: 12px; }}
QStatusBar::item {{ border: none; }}
QDialogButtonBox QPushButton {{ min-width: 70px; }}

QPushButton#nav QLabel {{ background: transparent; }}
QLabel#navCount {{ color: {c['secondary']}; font-size: 12px; }}
QLabel#petSpeech {{ background: transparent; color: {c['secondary']}; font-size: 13px; font-weight: 500; padding: 4px 8px; }}
QLabel#toast {{ background: {'rgba(58,58,60,0.94)' if IS_DARK else 'rgba(29,29,31,0.90)'}; color: white;
    border-radius: 18px; padding: 9px 20px; font-weight: 600; }}
QWidget#chatInner {{ background: transparent; }}
QLabel#bubbleMe {{ background: {grad}; color: white; border-radius: 18px; padding: 8px 14px; font-size: 14px; }}
QLabel#bubbleThem {{ background: {c['bubble_them']}; color: {c['bubble_them_text']}; border-radius: 18px;
    padding: 8px 14px; font-size: 14px; }}
QLabel#typing {{ background: {c['bubble_them']}; color: {c['secondary']}; border-radius: 18px; padding: 8px 14px; }}
QFrame#composer {{ background: {c['card']}; border: 1px solid {c['separator']}; border-radius: 21px; }}
QFrame#composer QLineEdit {{ background: transparent; border: none; font-size: 14px; padding: 6px 4px; }}
"""


def apply(app=None):
    """Pick light/dark (system or fixed) and the theme's colours, and restyle the whole app."""
    from PyQt6.QtGui import QPalette
    app = app or QApplication.instance()
    set_mode(wants_dark())
    pal = QPalette()
    for role, key in ((QPalette.ColorRole.Window, "window"), (QPalette.ColorRole.Base, "card"),
                      (QPalette.ColorRole.AlternateBase, "window"), (QPalette.ColorRole.Button, "card"),
                      (QPalette.ColorRole.Text, "text"), (QPalette.ColorRole.WindowText, "text"),
                      (QPalette.ColorRole.ButtonText, "text"), (QPalette.ColorRole.ToolTipBase, "elevated"),
                      (QPalette.ColorRole.ToolTipText, "text"), (QPalette.ColorRole.Highlight, "accent"),
                      (QPalette.ColorRole.PlaceholderText, "tertiary")):
        pal.setColor(role, qc(key))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("white"))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet())
    for w in app.allWidgets():
        if hasattr(w, "on_theme_changed"):
            w.on_theme_changed()
        w.update()


# ---------------------------------------------------------------------------
# Small line icons drawn in code (no icon fonts, works on Windows and macOS)
# ---------------------------------------------------------------------------
def icon(name, color=None, size=18):
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    col = QColor(color) if color else qc("accent")
    pen = QPen(col, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    s = size
    if name == "today":  # sun
        c = QPointF(s / 2, s / 2)
        p.drawEllipse(c, s * 0.2, s * 0.2)
        import math
        for i in range(8):
            a = i * math.pi / 4
            p.drawLine(QPointF(c.x() + math.cos(a) * s * 0.32, c.y() + math.sin(a) * s * 0.32),
                       QPointF(c.x() + math.cos(a) * s * 0.44, c.y() + math.sin(a) * s * 0.44))
    elif name == "calendar":
        r = QRectF(s * 0.14, s * 0.2, s * 0.72, s * 0.66)
        p.drawRoundedRect(r, 3, 3)
        p.drawLine(QPointF(r.left(), s * 0.4), QPointF(r.right(), s * 0.4))
        p.drawLine(QPointF(s * 0.34, s * 0.1), QPointF(s * 0.34, s * 0.28))
        p.drawLine(QPointF(s * 0.66, s * 0.1), QPointF(s * 0.66, s * 0.28))
    elif name == "chat":
        path = QPainterPath()
        path.addRoundedRect(QRectF(s * 0.12, s * 0.16, s * 0.76, s * 0.56), 6, 6)
        p.drawPath(path)
        p.drawLine(QPointF(s * 0.3, s * 0.72), QPointF(s * 0.24, s * 0.9))
        p.drawLine(QPointF(s * 0.24, s * 0.9), QPointF(s * 0.46, s * 0.72))
    elif name == "review":  # three rising bars
        for i, h in enumerate((0.3, 0.5, 0.7)):
            x = s * (0.24 + i * 0.26)
            p.drawLine(QPointF(x, s * 0.84), QPointF(x, s * (0.84 - h)))
    elif name == "laptop":
        p.drawRoundedRect(QRectF(s * 0.2, s * 0.22, s * 0.6, s * 0.42), 2, 2)
        p.drawLine(QPointF(s * 0.08, s * 0.78), QPointF(s * 0.92, s * 0.78))
    elif name == "more":
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        for x in (0.25, 0.5, 0.75):
            p.drawEllipse(QPointF(s * x, s / 2), 1.6, 1.6)
    elif name == "plus":
        p.drawLine(QPointF(s / 2, s * 0.2), QPointF(s / 2, s * 0.8))
        p.drawLine(QPointF(s * 0.2, s / 2), QPointF(s * 0.8, s / 2))
    elif name == "left":
        p.drawLine(QPointF(s * 0.6, s * 0.25), QPointF(s * 0.38, s / 2))
        p.drawLine(QPointF(s * 0.38, s / 2), QPointF(s * 0.6, s * 0.75))
    elif name == "right":
        p.drawLine(QPointF(s * 0.4, s * 0.25), QPointF(s * 0.62, s / 2))
        p.drawLine(QPointF(s * 0.62, s / 2), QPointF(s * 0.4, s * 0.75))
    elif name == "send":  # arrow up in a filled circle
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(QRectF(1, 1, s - 2, s - 2))
        p.setPen(QPen(QColor("white"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(s / 2, s * 0.72), QPointF(s / 2, s * 0.3))
        p.drawLine(QPointF(s * 0.32, s * 0.47), QPointF(s / 2, s * 0.29))
        p.drawLine(QPointF(s * 0.68, s * 0.47), QPointF(s / 2, s * 0.29))
    elif name == "sync":
        p.drawArc(QRectF(s * 0.18, s * 0.18, s * 0.64, s * 0.64), 30 * 16, 150 * 16)
        p.drawArc(QRectF(s * 0.18, s * 0.18, s * 0.64, s * 0.64), 210 * 16, 150 * 16)
    elif name == "palette":  # three overlapping dots
        p.setPen(Qt.PenStyle.NoPen)
        for i, (x, y) in enumerate(((0.36, 0.38), (0.64, 0.38), (0.5, 0.64))):
            p.setBrush(QColor(col.red(), col.green(), col.blue(), (255, 170, 110)[i]))
            p.drawEllipse(QPointF(s * x, s * y), s * 0.2, s * 0.2)
    elif name == "mic":
        p.drawRoundedRect(QRectF(s * 0.38, s * 0.14, s * 0.24, s * 0.44), s * 0.12, s * 0.12)
        p.drawArc(QRectF(s * 0.26, s * 0.3, s * 0.48, s * 0.4), 180 * 16, 180 * 16)
        p.drawLine(QPointF(s * 0.5, s * 0.7), QPointF(s * 0.5, s * 0.84))
    elif name == "sparkle":
        path = QPainterPath()
        cx, cy, r = s / 2, s / 2, s * 0.38
        path.moveTo(cx, cy - r)
        path.quadTo(cx, cy, cx + r, cy)
        path.quadTo(cx, cy, cx, cy + r)
        path.quadTo(cx, cy, cx - r, cy)
        path.quadTo(cx, cy, cx, cy - r)
        p.setBrush(col)
        p.drawPath(path)
    p.end()
    return QIcon(pm)
