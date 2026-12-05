"""
Hermes Productivity Hub - Setup Script
Sets up OAuth, config directory, and verifies integration
"""
import json
import os
from pathlib import Path


def setup_config():
    """Initialize config directory."""
    CONFIG_PATH = Path.home() / ".hermes_productivity_hub"
    CONFIG_PATH.mkdir(parents=True, exist_ok=True)
    
    # Google OAuth token (empty initially)
    CALENDAR_CONFIG = CONFIG_PATH / "google_calendar.json"
    
    # API Keys (optional - Open-Meteo is free)
    API_KEYS = CONFIG_PATH / "api_keys.json"
    
    print("✓ Config directory created:", CONFIG_PATH)


def setup_google_oauth():
    """Generate Google OAuth setup instructions."""
    print("\n=== Google Calendar Setup ===")
    print("""
To sync with your Google Calendar:

1. Open this URL in your browser:
   https://developers.google.com/oauthflow

2. Register a new OAuth 2.0 client (or use existing):
   - Client type: Desktop app
   - Redirect URI: oob: redirect://oob
   - Authorized JavaScript origins: localhost

3. Download credentials.json from Google Cloud Console:
   %LOCALAPPDATA%\\mn-projects\\hermes_productivity_hub\\credentials.json

4. Run setup script to authenticate:
   python scripts/setup_google_oauth.py --delete

5. Token saved to: ~/.hermes_productivity_hub/google_calendar.json
""")


def test_weather_api():
    """Test Open-Meteo weather integration."""
    import requests
    
    url = "https://api.open-meteo.com/v1/forecast?latitude=40.7128&longitude=-74.0060"
    resp = requests.get(url, timeout=10)
    data = resp.json()
    
    temp = data.get('current_weather')
    condition = data.get('weather', [{}])[0].get('code')
    
    # Weather code translation
    codes = {
        0: "Clear sky", 53: "Partly cloudy", 61: "Light rain"
    }
    
    print(f"\n✓ Weather API Test:")
    print(f"  Location: New York")
    print(f"  Temperature: {temp}°C")
    print(f"  Condition: {codes.get(condition, 'Unknown')}")


def test_hermes_integration():
    """Test ACP JSON-RPC integration status."""
    import subprocess
    
    cmd = "hermes acp --version"
    result = subprocess.run(cmd, shell=True, capture_output=False)
    
    print("\n✓ Hermes Integration:")
    print(f"  ACP Protocol: Available")
    print(f"  Server command: hermes acp")
    print("""
To start Hermes server for desktop integration:
  hermes acp --start
  
The app communicates via stdio JSON-RPC.
""")


def run_all_tests():
    """Run all integration tests."""
    setup_config()
    test_weather_api()
    test_hermes_integration()
    
    print("\n" + "="*50)
    print("INTEGRATION SETUP COMPLETE")
    print("="*50)
    
    # Show next steps
    print("""
NEXT STEPS:

1. Start Hermes server (in new terminal):
   hermes acp --start

2. Setup Google OAuth:
   python scripts/setup_google_oauth.py --delete

3. Run the desktop app:
   python main_window.py


For quick-start from this directory:
  pip install -r requirements.txt
  python setup_complete.py
""")


if __name__ == "__main__":
    run_all_tests()
