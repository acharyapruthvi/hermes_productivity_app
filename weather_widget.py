"""Weather card: Open-Meteo lookup in a background thread (no API key needed)."""
import sys

import requests
from PyQt6.QtCore import QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QVBoxLayout,
)

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather codes -> (icon, text)
WMO = {
    0: ("☀️", "Clear sky"), 1: ("🌤️", "Mostly clear"), 2: ("⛅", "Partly cloudy"),
    3: ("☁️", "Overcast"), 45: ("🌫️", "Fog"), 48: ("🌫️", "Rime fog"),
    51: ("🌦️", "Light drizzle"), 53: ("🌦️", "Drizzle"), 55: ("🌧️", "Heavy drizzle"),
    61: ("🌧️", "Light rain"), 63: ("🌧️", "Rain"), 65: ("🌧️", "Heavy rain"),
    71: ("🌨️", "Light snow"), 73: ("🌨️", "Snow"), 75: ("❄️", "Heavy snow"),
    80: ("🌦️", "Rain showers"), 81: ("🌧️", "Rain showers"), 82: ("⛈️", "Violent showers"),
    95: ("⛈️", "Thunderstorm"), 96: ("⛈️", "Thunderstorm, hail"), 99: ("⛈️", "Thunderstorm, hail"),
}


class WeatherFetcher(QThread):
    """Looks up a city and its current weather. Emits done(dict) or failed(str)."""
    done = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, city, parent=None):
        super().__init__(parent)
        self.city = city

    def run(self):
        try:
            g = requests.get(GEO_URL, params={"name": self.city, "count": 1}, timeout=10)
            g.raise_for_status()
            results = g.json().get("results")
            if not results:
                self.failed.emit(f'City "{self.city}" not found')
                return
            place = results[0]
            w = requests.get(FORECAST_URL, params={
                "latitude": place["latitude"], "longitude": place["longitude"],
                "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
            }, timeout=10)
            w.raise_for_status()
            cur = w.json()["current"]
            self.done.emit({
                "city": place["name"], "country": place.get("country", ""),
                "temp": cur["temperature_2m"], "humidity": cur["relative_humidity_2m"],
                "wind": cur["wind_speed_10m"], "code": cur["weather_code"],
            })
        except requests.RequestException:
            self.failed.emit("Can't reach the weather service")
        except Exception as e:  # unexpected response shape
            self.failed.emit(f"Weather error: {e}")


class WeatherWidget(QFrame):
    """Compact weather glance for the sidebar. Click it to change city or refresh.
    Emits city_changed(str) so the host can save the choice."""
    city_changed = pyqtSignal(str)

    def __init__(self, city="New York", parent=None):
        super().__init__(parent)
        self.setObjectName("weather")
        self.city = city
        self._thread = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to change city or refresh")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.setSpacing(0)

        self.place = QLabel(self.city)
        self.place.setObjectName("headline")
        self.place.setStyleSheet("font-size: 13px;")
        row = QHBoxLayout()
        row.setSpacing(6)
        self.temp = QLabel("--°")
        self.temp.setObjectName("bigTemp")
        self.icon = QLabel("")
        self.icon.setObjectName("weatherIcon")
        row.addWidget(self.temp)
        row.addStretch()
        row.addWidget(self.icon)
        self.desc = QLabel("Loading…")
        self.desc.setObjectName("caption")
        self.extra = QLabel("")
        self.extra.setObjectName("caption")
        lay.addWidget(self.place)
        lay.addLayout(row)
        lay.addWidget(self.desc)
        lay.addWidget(self.extra)

    def mousePressEvent(self, e):
        menu = QMenu(self)
        menu.addAction("Change city…", self.open_city_dialog)
        menu.addAction("Refresh", self.refresh_weather)
        menu.exec(e.globalPosition().toPoint())

        # auto-refresh every 15 minutes; first load right after the window shows
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_weather)
        self.timer.start(15 * 60 * 1000)
        QTimer.singleShot(200, self.refresh_weather)

    def open_city_dialog(self):
        city, ok = QInputDialog.getText(self, "Change city", "City name:",
                                        QLineEdit.EchoMode.Normal, self.city)
        city = city.strip()
        if ok and city:
            self.city = city
            self.refresh_weather()

    def refresh_weather(self):
        if self._thread is not None and self._thread.isRunning():
            return
        self.desc.setText("Loading…")
        self._thread = WeatherFetcher(self.city, self)
        self._thread.done.connect(self._on_done)
        self._thread.failed.connect(self._on_failed)
        self._thread.start()

    def _on_done(self, d):
        icon, text = WMO.get(d["code"], ("🌡️", "Unknown"))
        self.icon.setText(icon)
        self.temp.setText(f"{d['temp']:.0f}°")
        self.place.setText(d["city"])
        self.place.setToolTip(f"{d['city']}, {d['country']}".rstrip(", "))
        self.desc.setText(text)
        self.extra.setText(f"Humidity {d['humidity']}%  ·  Wind {d['wind']:.0f} km/h")
        self.city = d["city"]
        self.city_changed.emit(self.city)
        self._retry_ms = 0

    def _on_failed(self, msg):
        self.icon.setText("")
        if "not found" in msg:  # a wrong city won't fix itself
            self.desc.setText(msg)
            return
        # Usually the network wasn't ready yet (e.g. right after Windows login): try again soon,
        # backing off 30 s, 1 min, 2 min … up to the normal 15 min refresh.
        self._retry_ms = min(max(getattr(self, "_retry_ms", 0) * 2, 30_000), 15 * 60 * 1000)
        self.desc.setText(f"{msg} · retrying in {self._retry_ms // 60000 or '<1'} min"
                          if self._retry_ms >= 60_000 else f"{msg} · retrying shortly")
        QTimer.singleShot(self._retry_ms, self.refresh_weather)

    def closeEvent(self, e):
        if self._thread is not None:
            self._thread.wait(3000)
        super().closeEvent(e)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = WeatherWidget()
    w.show()
    sys.exit(app.exec())
