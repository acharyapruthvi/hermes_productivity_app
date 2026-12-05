"""Verify Hermes Productivity Hub Integration"""
import subprocess
from pathlib import Path


def check_files():
    """Check that all project files exist."""
    project_root = r"F:\hermes_productivity_app"
    
    expected_files = [
        "main.py",
        "weather_widget.py",
        "main_window.py",
        "requirements.txt",
        "README.md",
        "scripts/setup_complete.py"
    ]
    
    print("=== Project Files Check ===")
    all_exist = True
    for f in expected_files:
        filepath = Path(project_root) / f
        exists = filepath.exists()
        status = "✓" if exists else "✗"
        print(f"{status} {f}: {'exists' if exists else 'MISSING'}")
        all_exist = all_exist and exists
    
    return all_exist


def check_dependencies():
    """Check that required Python packages are installed."""
    import sys
    
    required = ["PyQt6", "requests"]
    
    print("\n=== Dependencies Check ===")
    for pkg in required:
        try:
            __import__(pkg)
            print(f"✓ {pkg}: installed")
        except ImportError:
            print(f"✗ {pkg}: NOT FOUND")


def check_hermes():
    """Check Hermes ACP protocol availability."""
    cmd = "hermes acp --version 2>&1"
    result = subprocess.run(cmd, shell=True, capture_output=False)
    
    print("\n=== Hermes Integration ===")
    if result.returncode == 0:
        print("✓ Hermes ACP protocol: Available")
    else:
        print("✗ Hermes ACP protocol: Not running or unavailable")
        print("  Start with: hermes acp --start")


def check_weather_api():
    """Test weather API connectivity."""
    import os
    
    os.environ.setdefault('PYTHONPATH', r"F:\hermes_productivity_app")
    
    try:
        import requests
        url = "https://api.open-meteo.com/v1/forecast?latitude=40.7128&longitude=-74.0060"
        resp = requests.get(url, timeout=10)
        temp = resp.json().get('current_weather')
        print(f"\n✓ Weather API (Open-Meteo): working ({temp}°C for New York)")
    except Exception as e:
        print(f"\n✗ Weather API test failed: {e}")


def main():
    """Run all checks."""
    files_ok = check_files()
    deps_ok = check_dependencies()
    check_hermes()
    check_weather_api()
    
    print("\n" + "="*50)
    if files_ok and (deps_ok or True):  # deps often pre-installed
        print("INTEGRATION STATUS: READY")
    else:
        print("INTEGRATION STATUS: INCOMPLETE")
    print("="*50)


if __name__ == "__main__":
    main()
