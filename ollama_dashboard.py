"""Ollama Cloud helpers + usage dashboard dialog.

Ollama exposes token/cost usage (api/usage) and the model list (api/tags) but NO
"remaining quota" number, so "left" is computed from a monthly budget you set yourself.
"""
import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QComboBox, QDoubleSpinBox, QProgressBar, QFrame, QGridLayout)

ENV_FILE = Path.home() / "AppData/Local/hermes/.env"
BASE = "https://ollama.com"


def api_key():
    import os
    if os.environ.get("OLLAMA_API_KEY"):
        return os.environ["OLLAMA_API_KEY"]
    try:
        m = re.search(r"^OLLAMA_API_KEY=(\S+)", ENV_FILE.read_text(errors="ignore"), re.M)
        return m.group(1).strip("\"'") if m else ""
    except OSError:
        return ""


def _get(path, timeout=10):
    key = api_key()
    if not key:
        raise RuntimeError("No OLLAMA_API_KEY found in Hermes .env")
    req = urllib.request.Request(BASE + path, headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def cloud_models():
    """Names of every Ollama Cloud model your key can use (sorted)."""
    return sorted(m["name"] for m in _get("/api/tags")["models"])


def fetch_usage(range_="7d"):
    return _get(f"/api/usage?range={range_}")


def month_usage():
    """Usage since the 1st of this month (UTC) - used for the budget bar."""
    d = fetch_usage("30d")
    start = datetime.now(timezone.utc).strftime("%Y-%m-01")
    tot = {"request_count": 0, "usage_usd": 0.0, "input_tokens": 0,
           "cached_input_tokens": 0, "output_tokens": 0}
    for b in d.get("buckets", []):
        if b["from"][:10] >= start:
            for k in tot:
                tot[k] += b.get(k, 0)
    return tot


def fmt_tokens(n):
    n = float(n)
    for unit, div in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if n >= div:
            return f"{n / div:.2f}{unit}"
    return str(int(n))


class _Loader(QThread):
    done = pyqtSignal(object, object)   # usage, month_totals
    failed = pyqtSignal(str)

    def __init__(self, range_, parent=None):
        super().__init__(parent)
        self.range_ = range_

    def run(self):
        try:
            self.done.emit(fetch_usage(self.range_), month_usage())
        except Exception as e:
            self.failed.emit(str(e))


class OllamaDashboard(QDialog):
    """Usage dashboard. `data` is the app's saved-settings dict; `save` persists it."""

    def __init__(self, data, save, parent=None):
        super().__init__(parent)
        self.data, self.save = data, save
        self.setWindowTitle("Ollama usage")
        self.resize(560, 520)
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Range"))
        self.range_box = QComboBox()
        for label, v in (("Last 7 days", "7d"), ("Last 30 days", "30d"), ("Last 24 hours", "24h")):
            self.range_box.addItem(label, v)
        self.range_box.currentIndexChanged.connect(self.load)
        top.addWidget(self.range_box)
        top.addStretch(1)
        btn = QPushButton("Refresh")
        btn.clicked.connect(self.load)
        top.addWidget(btn)
        lay.addLayout(top)

        grid = QGridLayout()
        self.cards = {}
        for i, (key, title) in enumerate((("request_count", "Requests"), ("input_tokens", "Input tokens"),
                                          ("output_tokens", "Output tokens"), ("usage_usd", "Cost (USD)"))):
            f = QFrame()
            f.setObjectName("tile")
            fl = QVBoxLayout(f)
            v = QLabel("–")
            v.setStyleSheet("font-size: 22px; font-weight: 700;")
            fl.addWidget(v)
            fl.addWidget(QLabel(title))
            self.cards[key] = v
            grid.addWidget(f, i // 2, i % 2)
        lay.addLayout(grid)
        self.cache_lbl = QLabel("")
        lay.addWidget(self.cache_lbl)

        lay.addWidget(QLabel("<b>Daily usage</b>"))
        self.bars = QVBoxLayout()
        lay.addLayout(self.bars)

        lay.addWidget(QLabel("<b>Monthly budget</b> (Ollama has no 'remaining' API - set your own limit)"))
        brow = QHBoxLayout()
        self.budget = QDoubleSpinBox()
        self.budget.setPrefix("$ ")
        self.budget.setRange(0, 10000)
        self.budget.setDecimals(2)
        self.budget.setValue(float(self.data.get("ollama_budget_usd", 20.0)))
        self.budget.valueChanged.connect(self.on_budget)
        brow.addWidget(self.budget)
        self.left_lbl = QLabel("")
        brow.addWidget(self.left_lbl, 1)
        lay.addLayout(brow)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        lay.addWidget(self.bar)
        self.status = QLabel("Loading…")
        lay.addWidget(self.status)
        lay.addStretch(1)
        self.month = None
        self.load()

    def load(self):
        self.status.setText("Loading…")
        self._loader = _Loader(self.range_box.currentData(), self)
        self._loader.done.connect(self.show_data)
        self._loader.failed.connect(lambda m: self.status.setText(f"Could not load usage: {m}"))
        self._loader.start()

    def show_data(self, d, month):
        t = d["totals"]
        self.cards["request_count"].setText(f"{t['request_count']:,}")
        self.cards["input_tokens"].setText(fmt_tokens(t["input_tokens"]))
        self.cards["output_tokens"].setText(fmt_tokens(t["output_tokens"]))
        self.cards["usage_usd"].setText(f"${t['usage_usd']:.2f}")
        self.cache_lbl.setText(f"{fmt_tokens(t['cached_input_tokens'])} of the input tokens were cached (cheaper).")
        while self.bars.count():
            w = self.bars.takeAt(0).widget()
            if w:
                w.deleteLater()
        buckets = d.get("buckets", [])[-14:]
        peak = max([b["usage_usd"] for b in buckets] + [0.0001])
        for b in buckets:
            row = QWidget_row(b["from"][5:10], b["usage_usd"], peak,
                              f"${b['usage_usd']:.2f}  ·  {fmt_tokens(b['input_tokens'] + b['output_tokens'])} tok")
            self.bars.addWidget(row)
        self.month = month
        self.update_budget()
        self.status.setText("Updated " + datetime.now().strftime("%H:%M:%S"))

    def on_budget(self, v):
        self.data["ollama_budget_usd"] = v
        self.save()
        self.update_budget()

    def update_budget(self):
        if not self.month:
            return
        spent, cap = self.month["usage_usd"], self.budget.value()
        if cap <= 0:
            self.left_lbl.setText(f"Spent this month: ${spent:.2f}")
            self.bar.setValue(0)
            return
        self.left_lbl.setText(f"Spent ${spent:.2f}  ·  Left ${max(cap - spent, 0):.2f}")
        self.bar.setValue(min(int(spent / cap * 100), 100))


def QWidget_row(day, value, peak, text):
    from PyQt6.QtWidgets import QWidget
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    d = QLabel(day)
    d.setFixedWidth(44)
    bar = QProgressBar()
    bar.setRange(0, 1000)
    bar.setValue(int(value / peak * 1000))
    bar.setTextVisible(False)
    bar.setFixedHeight(10)
    t = QLabel(text)
    t.setFixedWidth(170)
    h.addWidget(d)
    h.addWidget(bar, 1)
    h.addWidget(t)
    return w
