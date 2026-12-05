#!/usr/bin/env python3
"""Web server + API for Hermes Productivity Hub over Tailscale."""
import datetime
import json
import os
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HUB_DIR = Path.home() / ".hermes_productivity_hub"
DATA_FILE = HUB_DIR / "app_data.json"
CALENDAR_CANDIDATES = [
    HUB_DIR / "calendar_events.json",
    Path(__file__).parent / "config" / "calendar_events.json",
    Path(__file__).parent / "config" / "google_calendar.json",
]
KEY_FILE = Path(__file__).parent / "access_key.txt"
UI_FILE = Path(__file__).parent / "hermes_client.html"
PORT = 8080


def load_access_key() -> str:
    env_key = os.environ.get("HERMES_ACCESS_KEY", "").strip()
    if env_key:
        return env_key
    if KEY_FILE.exists():
        return KEY_FILE.read_text(encoding="utf-8").strip()
    return ""


ACCESS_KEY = load_access_key()


def default_data() -> dict:
    return {
        "city": "New York",
        "day": datetime.date.today().strftime("%A"),
        "timer_minutes": 25,
        "tasks": [
            {"id": "1", "title": "Review today's top priorities", "done": False, "minutes": 25},
        ],
        "deleted": {},
        "chat": [
            {"role": "assistant", "text": "Connected to Hermes Hub. Add tasks, run your timer, or send a message."}
        ],
    }


def read_app_data() -> dict:
    if not DATA_FILE.exists():
        data = default_data()
        save_app_data(data)
    else:
        try:
            data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                data = default_data()
        except (OSError, ValueError):
            data = default_data()

    data.setdefault("city", "New York")
    data.setdefault("day", datetime.date.today().strftime("%A"))
    data.setdefault("timer_minutes", 25)
    data.setdefault("tasks", [])
    data.setdefault("deleted", {})
    data.setdefault("chat", [])
    data["events"] = read_calendar_events()
    return data


def save_app_data(data: dict) -> None:
    to_save = {k: v for k, v in data.items() if k != "events"}
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(to_save, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


def _normalize_event(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    title = raw.get("title") or raw.get("summary") or "Untitled Event"
    start = raw.get("start") or raw.get("start_time") or ""
    if isinstance(start, dict):
        start = start.get("dateTime") or start.get("date") or ""
    end = raw.get("end") or raw.get("end_time") or ""
    if isinstance(end, dict):
        end = end.get("dateTime") or end.get("date") or ""
    return {
        "title": str(title),
        "start": str(start),
        "end": str(end),
        "location": str(raw.get("location") or ""),
    }


def read_calendar_events() -> list[dict]:
    """Load calendar events from local cache/config if available."""
    for path in CALENDAR_CANDIDATES:
        if not path.exists():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue

        raw_events = payload.get("events") if isinstance(payload, dict) else payload
        if not isinstance(raw_events, list):
            continue

        events = []
        for item in raw_events:
            norm = _normalize_event(item)
            if norm:
                events.append(norm)
        return events
    return []


def run_hermes_reply(prompt: str, model: str, context: dict) -> str:
    hermes_bin = shutil.which("hermes")
    if hermes_bin:
        full_prompt = f"{prompt}\nContext: {json.dumps(context)}"
        cmd = [hermes_bin]
        if model:
            cmd.extend(["-m", model])
        cmd.extend(["-z", full_prompt])
        try:
            proc = subprocess.run(
                cmd,
                text=True,
                capture_output=True,
                timeout=60,
            )
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            if proc.returncode == 0 and out:
                return out
            return out or err or "Hermes returned no output."
        except Exception as exc:
            return f"Hermes CLI error: {exc}"
    return f"Local echo ({model or 'default'}): {prompt}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[HTTP] {self.address_string()} - {fmt % args}", flush=True)

    def _send_bytes(self, status: int, payload: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_text(self, status: int, text: str, content_type: str = "text/plain; charset=utf-8") -> None:
        self._send_bytes(status, text.encode("utf-8"), content_type)

    def _send_json(self, data: dict, status: int = 200) -> None:
        self._send_bytes(status, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")

    def _is_authorized(self, qs: dict) -> bool:
        if not ACCESS_KEY:
            return False
        provided = qs.get("key", [""])[0]
        header_key = self.headers.get("X-Access-Key", "")
        return provided == ACCESS_KEY or header_key == ACCESS_KEY

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if not self._is_authorized(qs):
            return self._send_text(403, "Forbidden: invalid or missing ?key=")

        path = parsed.path.lstrip("/")

        if path in ("", "index.html", "hermes_client.html"):
            target = UI_FILE if UI_FILE.exists() else Path(__file__).parent / "hermes_browser.html"
            if not target.exists():
                return self._send_text(404, "UI HTML file not found")
            return self._send_bytes(200, target.read_bytes(), "text/html; charset=utf-8")

        if path == "api/models":
            return self._send_json({"models": ["default", "qwen3.5:4b", "claude-sonnet-4-5"]})

        if path == "api/app_data":
            return self._send_json(read_app_data())

        if path == "api/calendar":
            return self._send_json({"events": read_calendar_events()})

        return self._send_text(404, "Not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if not self._is_authorized(qs):
            return self._send_text(403, "Forbidden: invalid or missing ?key=")

        path = parsed.path.lstrip("/")
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"

        try:
            payload = json.loads(raw_body) if raw_body.strip() else {}
        except ValueError:
            return self._send_json({"error": "Invalid JSON"}, status=400)

        if path == "api/app_data":
            current = read_app_data()
            for key in ("city", "day", "timer_minutes", "tasks", "deleted", "chat"):
                if key in payload:
                    current[key] = payload[key]
            save_app_data(current)
            updated = read_app_data()
            return self._send_json({"ok": True, "data": updated})

        if path == "api/chat":
            text = str(payload.get("text", "")).strip()
            model = str(payload.get("model", "")).strip()
            if not text:
                return self._send_json({"error": "Empty message"}, status=400)

            current = read_app_data()
            current.setdefault("chat", []).append({"role": "user", "text": text})
            reply = run_hermes_reply(text, model, {"tasks": current.get("tasks", []), "city": current.get("city", "")})
            current["chat"].append({"role": "assistant", "text": reply})
            save_app_data(current)
            return self._send_json({"reply": reply, "chat": current["chat"]})

        return self._send_text(404, "Not found")


def main():
    if not ACCESS_KEY:
        print("Warning: No access key set in access_key.txt or HERMES_ACCESS_KEY; all requests will be 403.", file=sys.stderr)
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    key_hint = f"/?key={ACCESS_KEY}" if ACCESS_KEY else "/?key=YOUR_KEY"
    print(f"Serving on http://127.0.0.1:{port}{key_hint}", flush=True)
    print(f"Over Tailscale, open http://100.67.213.99:{port}{key_hint}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()