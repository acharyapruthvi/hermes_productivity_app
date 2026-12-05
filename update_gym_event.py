#!/usr/bin/env python3
"""Update gym event time from 14:00 to 14:30 for today."""
import datetime

# Load existing events
from google.api import CalendarService, BaseResponse
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SERVICE_TOKEN_FILE = 'C:/Users/DaVinci/AppData/Local/hermes/google_token.json'
CLIENT_SECRET_FILE = 'C:/Users/DaVinci/AppData/Local/hermes/google_client_secret.json'

def load_creds():
    """Load credentials and token."""
    import json
    with open(SERVICE_TOKEN_FILE) as f:
        token = json.load(f)['token']
    
    # Find service account for OAuth2Service
    from google.oauth2 import service_account
    with open(CLIENT_SECRET_FILE) as f:
        creds = service_account.Credentials.from_service_account_file(
            'C:/Users/DaVinci/AppData/Local/hermes/google_service_account.json',
            scopes=['https://www.googleapis.com/auth/calendar']
        )
    return token, creds

def update_event():
    """Update gym event for today."""
    service_token, creds = load_creds()
    calendar = build('calendar', 'v3', credentials=creds)

    # Find today's date (2026-12-04)
    today = datetime.datetime(2026, 12, 4, 0, 0, tzinfo=datetime.timezone.utc)
    
    # New event: gym from 14:30 to 15:30 (change from 14:00-15:00)
    updated_event = {
        'summary': 'Pull Day',
        'start': {
            'dateTime': '2026-12-04T14:30:00Z',
            'timeZone': 'America/Los_Angeles'
        },
        'end': {
            'dateTime': '2026-12-04T15:30:00Z',
            'timeZone': 'America/Los_Angeles'
        },
        'description': 'Pull workout for today'
    }
    
    # Update by event ID (need to fetch it first)
    events_result = calendar.events().list(
        'minDate', today.isoformat(),
        'singleEvents', True,
        'orderBy', 'startTime',
        'keyProperties', 'attendees,recurring'
    ).execute()

    for event in events_result.get('items', []):
        if event.get('summary') == 'Pull Day':
            old_start = datetime.datetime.strptime(
                event['start']['dateTime'].replace('+00:00', ''),
                '%Y-%m-%dT%H:%M:%S%z'
            )
            if old_start == datetime.datetime(2026, 12, 4, 14, 0, tzinfo=datetime.timezone.utc):
                event_id = event.get('id')
                calendar.events().patch(
                    'events/' + event_id,
                    body=updated_event
                ).execute()
                print(f"Updated event {event_id}: Pull Day from 14:00 to 14:30")
                return

    print("No matching gym event found for today")

if __name__ == '__main__':
    update_event()
