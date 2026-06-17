"""
jarvis/plugins/email.py - Email via Gmail API with attachments + thread reading.

Setup (Gmail API):
  1. Go to https://console.cloud.google.com
  2. Enable Gmail API
  3. Create OAuth 2.0 Desktop credentials -> download JSON
  4. Save as ~/.jarvis/credentials.json
  5. pip install google-auth-oauthlib google-auth-httplib2 google-api-python-client

Setup (SMTP fallback - send only, no attachments):
  Set SMTP_EMAIL and SMTP_PASSWORD in .env
"""
from __future__ import annotations

import base64
import logging
import mimetypes
import os
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

from ..core.activity import log_activity
from ..core.approvals import enqueue_approval, register_approval_handler
from ..core.plugin import Plugin
from ..core.permissions import enforce_confirmation
from ..core.security import validate_email

logger = logging.getLogger("jarvis.email")

_CREDS_PATH = Path.home() / ".jarvis" / "credentials.json"
_TOKEN_PATH = Path.home() / ".jarvis" / "gmail_token.json"
_SCOPES     = ["https://www.googleapis.com/auth/gmail.modify"]


def _gmail_setup_message() -> str:
    if _CREDS_PATH.exists() or _TOKEN_PATH.exists():
        return (
            "FAILED: Email not sent. Gmail authorization required — "
            "complete Gmail setup once, or configure SMTP_EMAIL and SMTP_PASSWORD in .env."
        )
    return (
        "FAILED: Email not sent. Email is not configured — "
        "add Gmail credentials at ~/.jarvis/credentials.json and authorize once, "
        "or configure SMTP_EMAIL and SMTP_PASSWORD in .env."
    )


def _get_service(*, interactive: bool = False):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        creds = None
        if _TOKEN_PATH.exists():
            creds = Credentials.from_authorized_user_file(str(_TOKEN_PATH), _SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            elif _CREDS_PATH.exists():
                if not interactive:
                    logger.info("Gmail credentials found but authorization has not been completed yet.")
                    return None
                flow = InstalledAppFlow.from_client_secrets_file(str(_CREDS_PATH), _SCOPES)
                try:
                    creds = flow.run_local_server(port=0)
                except Exception:
                    # Fallback to console auth for headless environments
                    creds = flow.run_console()
                _TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
                _TOKEN_PATH.write_text(creds.to_json())
            else:
                return None
        return build("gmail", "v1", credentials=creds)
    except ImportError:
        return None
    except Exception as e:
        logger.error("Gmail auth error: %s", e)
        return None


class EmailPlugin(Plugin):
    name = "email"

    def startup(self) -> None:
        if _CREDS_PATH.exists() and not _TOKEN_PATH.exists():
            logger.info("Gmail credentials found — opening browser for one-time authorization…")
            try:
                _get_service(interactive=True)
                logger.info("Gmail authorization complete.")
            except Exception as e:
                logger.warning("Gmail authorization failed: %s", e)

    def tools(self) -> list[dict]:
        return [
            {
                "name": "send_email",
                "description": (
                    "Send an email, optionally with a file attachment. "
                    "Use when user says: send email to X, email X saying Y, "
                    "send the report to X."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "to":         {"type": "string", "description": "Recipient email address"},
                        "subject":    {"type": "string", "description": "Email subject line"},
                        "body":       {"type": "string", "description": "Email body text"},
                        "attachment": {"type": "string", "description": "Optional full file path to attach"},
                        "cc":         {"type": "string", "description": "Optional CC email address"},
                        "confirm":    {"type": "boolean", "description": "Set true to confirm sending.", "default": False},
                    },
                    "required": ["to", "subject", "body"],
                },
            },
            {
                "name": "read_emails",
                "description": (
                    "Read recent emails from inbox. Use when user asks: "
                    "read my emails, any new mail, check my inbox."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "count":       {"type": "integer", "default": 5},
                        "unread_only": {"type": "boolean", "default": True},
                        "from_sender": {"type": "string", "description": "Filter by sender name or email"},
                    },
                },
            },
            {
                "name": "read_email_thread",
                "description": (
                    "Read the full conversation thread of a specific email. "
                    "Use when user says: read that email, open the thread from X, "
                    "what did X say, read the conversation about Y."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "subject_or_sender": {
                            "type": "string",
                            "description": "Subject keyword or sender name to find the thread",
                        },
                    },
                    "required": ["subject_or_sender"],
                },
            },
            {
                "name": "search_emails",
                "description": "Search emails by keyword, sender, or subject.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query e.g. from:boss subject:report"},
                        "count": {"type": "integer", "default": 5},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "mark_as_read",
                "description": "Mark emails as read.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "subject_or_sender": {"type": "string"},
                    },
                    "required": ["subject_or_sender"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "send_email":
                return self._send(args["to"], args["subject"], args["body"],
                                  args.get("attachment"), args.get("cc"), args.get("confirm", False))
            case "read_emails":
                return self._read(args.get("count", 5), args.get("unread_only", True),
                                  args.get("from_sender", ""))
            case "read_email_thread":
                return self._read_thread(args["subject_or_sender"])
            case "search_emails":
                return self._search(args["query"], args.get("count", 5))
            case "mark_as_read":
                return self._mark_read(args["subject_or_sender"])
        return "Unknown email command."

    # -- Send ------------------------------------------------------------------
    def _send(self, to, subject, body, attachment, cc, confirm: bool, approved_via_queue: bool = False) -> str:
        if not validate_email(to):
            return f"Invalid email address: {to}"
        if cc and not validate_email(cc):
            return f"Invalid CC email address: {cc}"

        preview = f"send an email to {to} with subject '{subject[:60]}'"
        if not approved_via_queue:
            allowed, message = enforce_confirmation("send_email", confirm, preview=preview)
            if not allowed:
                approval_id = enqueue_approval(
                    "send_email",
                    preview,
                    payload={
                        "to": to,
                        "subject": subject,
                        "body": body,
                        "attachment": attachment,
                        "cc": cc,
                    },
                )
                return f"{message} Approval ID: {approval_id}"

        service = _get_service()
        log_activity("action", "running", "send_email", preview)
        if service:
            result = self._send_gmail(service, to, subject, body, attachment, cc)
        elif os.getenv("SMTP_EMAIL") and os.getenv("SMTP_PASSWORD"):
            result = self._send_smtp(to, subject, body)
        else:
            result = _gmail_setup_message()
        log_activity("action", "completed", "send_email", result, {"to": to})
        return result


    def _send_gmail(self, service, to, subject, body, attachment, cc) -> str:
        try:
            if attachment:
                msg = MIMEMultipart()
                msg["to"] = to
                msg["subject"] = subject
                if cc:
                    msg["cc"] = cc
                msg.attach(MIMEText(body))
                attach_path = Path(attachment).expanduser()
                if not attach_path.exists():
                    return f"Attachment not found: {attachment}"
                with open(attach_path, "rb") as f:
                    part = MIMEApplication(f.read(), Name=attach_path.name)
                part["Content-Disposition"] = f'attachment; filename="{attach_path.name}"'
                msg.attach(part)
            else:
                msg = MIMEText(body)
                msg["to"] = to
                msg["subject"] = subject
                if cc:
                    msg["cc"] = cc

            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
            service.users().messages().send(userId="me", body={"raw": raw}).execute()
            extra = f" with attachment {Path(attachment).name}" if attachment else ""
            return f"Email sent to {to}{extra}."
        except Exception as e:
            return f"Failed to send email: {e}"

    def _send_smtp(self, to, subject, body) -> str:
        smtp_email = os.getenv("SMTP_EMAIL")
        smtp_pass  = os.getenv("SMTP_PASSWORD")
        if not smtp_email or not smtp_pass:
            return "Email not configured. Set SMTP_EMAIL and SMTP_PASSWORD in .env."
        try:
            import smtplib
            msg = MIMEMultipart()
            msg["From"] = smtp_email
            msg["To"] = to
            msg["Subject"] = subject
            msg.attach(MIMEText(body, "plain"))
            with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
                server.login(smtp_email, smtp_pass)
                server.send_message(msg)
            return f"Email sent to {to}."
        except Exception as e:
            return f"Email failed: {e}"

    # -- Read ------------------------------------------------------------------
    def _read(self, count, unread_only, from_sender) -> str:
        service = _get_service()
        if not service:
            return _gmail_setup_message()
        try:
            query_parts = []
            if unread_only:
                query_parts.append("is:unread")
            if from_sender:
                query_parts.append(f"from:{from_sender}")
            result = service.users().messages().list(
                userId="me", q=" ".join(query_parts), maxResults=count
            ).execute()
            messages = result.get("messages", [])
            if not messages:
                return f"No {'unread ' if unread_only else ''}emails found."
            summaries = []
            for m in messages[:count]:
                msg = service.users().messages().get(
                    userId="me", id=m["id"], format="metadata",
                    metadataHeaders=["Subject", "From"],
                ).execute()
                headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}
                snippet = msg.get("snippet", "")[:80]
                summaries.append(
                    f"From {headers.get('From','?')}: "
                    f"{headers.get('Subject','(no subject)')} - {snippet}"
                )
            return (f"You have {len(messages)} {'unread ' if unread_only else ''}email(s). "
                    + "; ".join(summaries))
        except Exception as e:
            return f"Could not read emails: {e}"

    # -- Read thread -----------------------------------------------------------
    def _read_thread(self, subject_or_sender) -> str:
        service = _get_service()
        if not service:
            return _gmail_setup_message()
        try:
            result = service.users().messages().list(
                userId="me", q=subject_or_sender, maxResults=1
            ).execute()
            messages = result.get("messages", [])
            if not messages:
                return f"No email found matching '{subject_or_sender}'."
            msg = service.users().messages().get(
                userId="me", id=messages[0]["id"], format="full"
            ).execute()
            thread = service.users().threads().get(
                userId="me", id=msg["threadId"]
            ).execute()
            parts = []
            for m in thread.get("messages", [])[-5:]:
                headers = {h["name"]: h["value"] for h in m["payload"]["headers"]}
                body = self._extract_body(m["payload"])
                if body:
                    parts.append(
                        f"--- {headers.get('From','?')} ({headers.get('Date','')}) ---\n"
                        f"{body[:300]}"
                    )
            if not parts:
                return "Could not read thread content."
            total = len(thread.get("messages", []))
            return f"Thread ({total} messages): " + " | ".join(parts)
        except Exception as e:
            return f"Could not read thread: {e}"

    def _extract_body(self, payload) -> str:
        if payload.get("mimeType") == "text/plain":
            data = payload.get("body", {}).get("data", "")
            if data:
                return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
        for part in payload.get("parts", []):
            result = self._extract_body(part)
            if result:
                return result
        return ""

    # -- Search ----------------------------------------------------------------
    def _search(self, query, count) -> str:
        service = _get_service()
        if not service:
            return _gmail_setup_message()
        try:
            result = service.users().messages().list(
                userId="me", q=query, maxResults=count
            ).execute()
            messages = result.get("messages", [])
            if not messages:
                return f"No emails found for '{query}'."
            summaries = []
            for m in messages[:count]:
                msg = service.users().messages().get(
                    userId="me", id=m["id"], format="metadata",
                    metadataHeaders=["Subject", "From"],
                ).execute()
                headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}
                summaries.append(
                    f"{headers.get('From','?')}: {headers.get('Subject','(no subject)')}"
                )
            return f"Found {len(messages)} email(s): " + "; ".join(summaries)
        except Exception as e:
            return f"Search failed: {e}"

    # -- Mark as read ----------------------------------------------------------
    def _mark_read(self, subject_or_sender) -> str:
        service = _get_service()
        if not service:
            return _gmail_setup_message()
        try:
            result = service.users().messages().list(
                userId="me", q=f"is:unread {subject_or_sender}", maxResults=10
            ).execute()
            messages = result.get("messages", [])
            if not messages:
                return f"No unread emails matching '{subject_or_sender}'."
            for m in messages:
                service.users().messages().modify(
                    userId="me", id=m["id"],
                    body={"removeLabelIds": ["UNREAD"]},
                ).execute()
            return f"Marked {len(messages)} email(s) as read."
        except Exception as e:
            return f"Could not mark as read: {e}"

def _execute_approved_send_email(payload: dict[str, Any]) -> str:
    plugin = EmailPlugin()
    return plugin._send(
        payload["to"],
        payload["subject"],
        payload["body"],
        payload.get("attachment"),
        payload.get("cc"),
        True,
        approved_via_queue=True,
    )


register_approval_handler("send_email", _execute_approved_send_email)
