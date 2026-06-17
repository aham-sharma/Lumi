"""
jarvis/plugins/calendar_plugin.py - Google Calendar integration.

Setup:
  1. Go to https://console.cloud.google.com
  2. Create or reuse your Jarvis project
  3. Enable Google Calendar API
  4. Credentials -> OAuth 2.0 Client ID -> Desktop App -> Download JSON
  5. Save as ~/.jarvis/credentials.json
     (same file used for Gmail - one credentials file covers both)
  6. pip install google-auth-oauthlib google-auth-httplib2 google-api-python-client

First run opens a browser for one-time login. Token saved at ~/.jarvis/calendar_token.json
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..core.config import cfg
from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.calendar")

_CREDS_PATH = Path.home() / ".jarvis" / "credentials.json"
_TOKEN_PATH = Path.home() / ".jarvis" / "calendar_token.json"
_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
]


def _get_service():
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        logger.info("token_path=%s exists=%s creds_path=%s exists=%s",
                    _TOKEN_PATH, _TOKEN_PATH.exists(), _CREDS_PATH, _CREDS_PATH.exists())
        creds = None
        if _TOKEN_PATH.exists():
            creds = Credentials.from_authorized_user_file(str(_TOKEN_PATH), _SCOPES)
            logger.info("creds loaded: valid=%s expired=%s", creds.valid, creds.expired)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            elif _CREDS_PATH.exists():
                flow = InstalledAppFlow.from_client_secrets_file(str(_CREDS_PATH), _SCOPES)
                try:
                    creds = flow.run_local_server(port=0)
                except Exception:
                    creds = flow.run_console()
                _TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
                _TOKEN_PATH.write_text(creds.to_json())
            else:
                logger.error("Calendar: no token and no credentials.json at %s", _CREDS_PATH)
                return None
        return build("calendar", "v3", credentials=creds)
    except ImportError as e:
        logger.error("Calendar ImportError: %s", e)
        return None
    except Exception as e:
        logger.error("Calendar auth error: %s", e, exc_info=True)
        return None


class CalendarPlugin(Plugin):
    name = "calendar"

    def startup(self) -> None:
        if _CREDS_PATH.exists() and not _TOKEN_PATH.exists():
            logger.info("Google Calendar credentials found — opening browser for one-time authorization…")
            try:
                _get_service()
                logger.info("Google Calendar authorization complete.")
            except Exception as e:
                logger.warning("Google Calendar authorization failed: %s", e)

    def tools(self) -> list[dict]:
        return [
            {
                "name": "get_schedule",
                "description": (
                    "Get upcoming calendar events. Use when user asks: "
                    "what is on my schedule, what are my events today, "
                    "do I have any meetings, what is coming up this week."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "days_ahead": {
                            "type": "integer",
                            "description": "How many days ahead to look. 0 = today only, 1 = tomorrow, 7 = this week. Default 1.",
                            "default": 1,
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum events to return. Default 5.",
                            "default": 5,
                        },
                    },
                },
            },
            {
                "name": "add_event",
                "description": (
                    "Add a new event to Google Calendar. Use when user says: "
                    "add a meeting, schedule, block time, create an event, "
                    "put something on my calendar."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Event title",
                        },
                        "date": {
                            "type": "string",
                            "description": "Date in natural language, e.g. today, tomorrow, next Monday, 2025-01-15",
                        },
                        "start_time": {
                            "type": "string",
                            "description": "Start time, e.g. 3pm, 14:30, 9 AM. Leave empty for all-day event.",
                        },
                        "end_time": {
                            "type": "string",
                            "description": "End time, e.g. 4pm, 15:30. Defaults to 1 hour after start.",
                        },
                        "description": {
                            "type": "string",
                            "description": "Optional event notes or description.",
                        },
                    },
                    "required": ["title", "date"],
                },
            },
            {
                "name": "delete_event",
                "description": "Delete a calendar event by title.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Title or partial title of the event to delete.",
                        },
                    },
                    "required": ["title"],
                },
            },
            {
                "name": "next_event",
                "description": "Get the very next upcoming event on the calendar.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        service = _get_service()
        if not service:
            return (
                "Google Calendar is not set up. "
                "Place credentials.json in your home directory under dot jarvis folder, "
                "then run Jarvis again to complete the one-time login."
            )
        match tool_name:
            case "get_schedule":
                return self._get_schedule(service, args.get("days_ahead", 1), args.get("max_results", 5))
            case "add_event":
                return self._add_event(service, args)
            case "delete_event":
                return self._delete_event(service, args["title"])
            case "next_event":
                return self._next_event(service)
        return "Unknown calendar command."

    # -- Get schedule ----------------------------------------------------------
    def _get_schedule(self, service, days_ahead: int, max_results: int) -> str:
        try:
            now = datetime.utcnow()
            time_min = now.isoformat() + "Z"
            time_max = (now + timedelta(days=days_ahead + 1)).isoformat() + "Z"

            events_result = service.events().list(
                calendarId="primary",
                timeMin=time_min,
                timeMax=time_max,
                maxResults=max_results,
                singleEvents=True,
                orderBy="startTime",
            ).execute()

            events = events_result.get("items", [])
            if not events:
                period = "today" if days_ahead == 0 else f"the next {days_ahead + 1} days"
                return f"No events scheduled for {period}."

            summaries = []
            for event in events:
                title = event.get("summary", "Untitled")
                start = event["start"].get("dateTime", event["start"].get("date", ""))
                if "T" in start:
                    dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
                    time_str = dt.strftime("%A %I:%M %p")
                else:
                    time_str = start
                summaries.append(f"{title} at {time_str}")

            return f"You have {len(events)} event(s): " + "; ".join(summaries) + "."

        except Exception as e:
            logger.error("Calendar fetch error: %s", e)
            return f"Could not fetch calendar: {e}"

    # -- Add event -------------------------------------------------------------
    def _add_event(self, service, args: dict) -> str:
        try:
            from dateutil import parser as dparser

            title       = args["title"]
            date_str    = args["date"]
            start_str   = args.get("start_time", "")
            end_str     = args.get("end_time", "")
            description = args.get("description", "")

            # Parse date
            base_date = dparser.parse(date_str, fuzzy=True)

            if start_str:
                # Timed event
                start_dt = dparser.parse(f"{base_date.date()} {start_str}")
                if end_str:
                    end_dt = dparser.parse(f"{base_date.date()} {end_str}")
                else:
                    end_dt = start_dt + timedelta(hours=1)

                event_body = {
                    "summary": title,
                    "description": description,
                    "start": {"dateTime": start_dt.isoformat(), "timeZone": cfg.get("user", "timezone", default="Asia/Kolkata")},
                    "end":   {"dateTime": end_dt.isoformat(),   "timeZone": cfg.get("user", "timezone", default="Asia/Kolkata")},
                }
            else:
                # All-day event
                event_body = {
                    "summary": title,
                    "description": description,
                    "start": {"date": str(base_date.date())},
                    "end":   {"date": str((base_date + timedelta(days=1)).date())},
                }

            service.events().insert(calendarId="primary", body=event_body).execute()

            if start_str:
                return f"Added '{title}' on {base_date.strftime('%A, %B %d')} at {start_str}."
            return f"Added all-day event '{title}' on {base_date.strftime('%A, %B %d')}."

        except ImportError:
            return "python-dateutil not installed. pip install python-dateutil"
        except Exception as e:
            logger.error("Add event error: %s", e)
            return f"Could not add event: {e}"

    # -- Delete event ----------------------------------------------------------
    def _delete_event(self, service, title: str) -> str:
        try:
            now = datetime.utcnow().isoformat() + "Z"
            events_result = service.events().list(
                calendarId="primary",
                timeMin=now,
                maxResults=20,
                singleEvents=True,
                orderBy="startTime",
                q=title,
            ).execute()

            events = events_result.get("items", [])
            if not events:
                return f"No upcoming event found matching '{title}'."

            # Delete the first match
            event = events[0]
            service.events().delete(calendarId="primary", eventId=event["id"]).execute()
            return f"Deleted event: {event.get('summary', title)}."

        except Exception as e:
            return f"Could not delete event: {e}"

    # -- Next event ------------------------------------------------------------
    def _next_event(self, service) -> str:
        try:
            now = datetime.utcnow().isoformat() + "Z"
            events_result = service.events().list(
                calendarId="primary",
                timeMin=now,
                maxResults=1,
                singleEvents=True,
                orderBy="startTime",
            ).execute()

            events = events_result.get("items", [])
            if not events:
                return "You have no upcoming events."

            event = events[0]
            title = event.get("summary", "Untitled")
            start = event["start"].get("dateTime", event["start"].get("date", ""))
            if "T" in start:
                dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
                time_str = dt.strftime("%A, %B %d at %I:%M %p")
            else:
                time_str = start

            return f"Your next event is {title} on {time_str}."

        except Exception as e:
            return f"Could not get next event: {e}"
