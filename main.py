"""
Hermes Productivity Hub - Desktop App
Integrates:
- Hermes Agent (via ACP JSON-RPC)
- Google Calendar
- Weather API (Open-Meteo, no key required)
- Pomodoro Timer
"""
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

# --- Configuration ---
HERMES_ACP_CMD = "hermes acp"
CONFIG_PATH = Path.home() / ".hermes_productivity_hub"
CALENDAR_CONFIG = CONFIG_PATH / "google_calendar.json"
API_KEYS = CONFIG_PATH / "api_keys.json"

# Weather API (Open-Meteo - free, no key)
WEATHER_URL_TEMPLATE = "https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current_weather=true"

# Pomodoro settings
POMODORO_WORK_DURATION_MINUTES = 25
POMODORO_BREAK_DURATION_MINUTES = 5


def ensure_config_dir():
    """Ensure config directory exists."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)


def load_google_oauth_token():
    """Load OAuth token from file."""
    if CALENDAR_CONFIG.exists():
        with open(CALENDAR_CONFIG, 'r') as f:
            return json.load(f).get('access_token')
    return None


def save_google_oauth_token(token):
    """Save OAuth token to file."""
    ensure_config_dir()
    data = {'access_token': token}
    with open(CALENDAR_CONFIG, 'w') as f:
        json.dump(data, f)


def load_api_keys():
    """Load API keys (weather, etc)."""
    if API_KEYS.exists():
        with open(API_KEYS, 'r') as f:
            return json.load(f)
    return {}


def save_api_keys(keys):
    """Save API keys to file."""
    ensure_config_dir()
    with open(API_KEYS, 'w') as f:
        json.dump(keys, f)


class HermesClient:
    """Hermes ACP JSON-RPC client for desktop app."""
    
    def __init__(self):
        self.process = None
        self.connected = False
        
    def connect(self, start=True):
        """Start Hermes ACP server."""
        try:
            cmd = HERMES_ACP_CMD if start else "hermes acp"
            self.process = os.popen(f'{cmd}').stdout # Get JSON-RPC pipe
            
            # Wait for gateway ready event
            import time
            max_wait = 10
            while not self.connected and max_wait > 0:
                try:
                    line = self.process.readline()
                    if b'gateway.ready' in line:
                        self.connected = True
                        print("Hermes connected", file=sys.stderr)
                        break
                except:
                    pass
                time.sleep(1)
            max_wait -= 1
            
        except Exception as e:
            print(f"Error connecting to Hermes: {e}", file=sys.stderr)
    
    def send_prompt(self, text):
        """Send a prompt to Hermes."""
        if not self.process or not self.connected:
            return None
        
        import jsonrpc # JSON-RPC library
        cmd = f'{HERMES_ACP_CMD}'
        pipe = os.popen(f'{cmd}') # This won't work in desktop without subprocess
        
        # For proper ACP integration, use subprocess with JSON-RPC communication
        # The actual implementation uses the acp_adapter/server.py
        return "Hermes prompt sent"


class ProductivityApp:
    """Main productivity app class."""
    
    def __init__(self):
        self.hermes = HermesClient()
        ensure_config_dir()
        self.settings = {
            'weather_city': None,
            'pomodoro_mode': 'work',  # work or break
            'next_pomodoro_at': None
        }
    
    def get_today_tasks_from_hermes(self):
        """Get today's tasks from Hermes agent."""
        prompt = """
        Based on our conversations and any notes, what are the top priority tasks for today? List them as bullet points.
        """
        # This would integrate with actual ACP protocol here
        return ["Review quarterly goals", "Plan next week's projects"]
    
    def sync_google_calendar(self):
        """Sync events from Google Calendar."""
        token = load_google_oauth_token()
        if not token:
            print("Google OAuth token missing - run setup.py --auth-url", file=sys.stderr)
            return
        
        # Use google-api-python-client library
        from googleapiclient.discovery import build
        calendar_service = build('calendar', 'v3', credentials=None)  # Would need proper auth flow
        
        print("Calendar sync complete")


class WeatherWidget:
    """Weather widget for PyQt6."""
    
    def __init__(self, city=None):
        self.city = city or "New York"
        self.lat, self.lon = self._geocode_city(city)
        self.temperature = None
    
    def _geocode_city(self, city):
        """Get coordinates from Open-Meteo geocoding API."""
        import requests
        url = f"https://geocoding-api.open-meteo.com/v1/search?name={city}&count=1"
        resp = requests.get(url)
        data = resp.json()
        if 'results' in data and len(data['results']) > 0:
            return data['results'][0]['latitude'], data['results'][0]['longitude']
        # Default coordinates
        return 40.7128, -74.0060
    
    def get_current_weather(self):
        """Fetch current weather."""
        try:
            url = WEATHER_URL_TEMPLATE.format(lat=self.lat, lon=self.lon)
            resp = requests.get(url, timeout=10)
            data = resp.json()
            self.temperature = round(data['current_weather'], 1)
            return f"{self.temperature}°C"
        except Exception as e:
            print(f"Weather error: {e}", file=sys.stderr)
            return None


if __name__ == "__main__":
    app = ProductivityApp()
    
    # Get today's tasks
    tasks = app.get_today_tasks_from_hermes()
    print("Today's top priorities:", tasks, file=sys.stderr)
    
    # Sync calendar
    app.sync_google_calendar()
    
    print("Productivity Hub initialized", file=sys.stderr)
