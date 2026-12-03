"""Sending through a company's Gmail (Company.mail_provider == "google"), so the CRM's emails are in its Sent folder.

Access: a Google service account with domain-wide delegation (Gmail send) in each company's Google Workspace. Its key
(the JSON file) is the SSM parameter GMAIL_SERVICE_ACCOUNT_KEY."""
import base64
import json
import logging
import time
from email.message import EmailMessage
from email.utils import formataddr

import httpx
import jwt
from fastapi import HTTPException

logger = logging.getLogger("moving-crm")

SCOPE = "https://www.googleapis.com/auth/gmail.send"


def uses_gmail(company) -> bool:
    return bool(company is not None and (company.mail_provider or "") == "google")


def _token(mailbox):
    """An access token to send as the mailbox."""
    from routes.public_moves import setting
    raw = setting("GMAIL_SERVICE_ACCOUNT_KEY")
    if not raw:
        raise HTTPException(503, "Gmail is not set up: the service account key is missing.")
    key = json.loads(raw)
    now = int(time.time())
    assertion = jwt.encode({"iss": key["client_email"], "sub": mailbox, "scope": SCOPE, "aud": key["token_uri"],
                            "iat": now, "exp": now + 3600}, key["private_key"], algorithm="RS256")
    response = httpx.post(key["token_uri"], data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                                   "assertion": assertion}, timeout=15)
    if response.status_code != 200:
        logger.error(json.dumps({"event": "gmail_token", "mailbox": mailbox, "status": response.status_code,
                                 "error": response.text[:500]}))
        raise HTTPException(502, f"Gmail did not give access to {mailbox}.")
    return response.json()["access_token"]


def send(company, to, subject, text, html_body=None):
    """Sends from the company's Gmail (it lands in its Sent folder)."""
    sender = company.sender_email.strip()
    message = EmailMessage()
    message["From"] = formataddr(((company.name or "").strip() or "Your moving team", sender))
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
    if html_body:
        message.add_alternative(html_body, subtype="html")
    response = httpx.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                          headers={"Authorization": "Bearer " + _token(sender)},
                          json={"raw": base64.urlsafe_b64encode(message.as_bytes()).decode()}, timeout=30)
    if response.status_code != 200:
        logger.error(json.dumps({"event": "gmail_send", "sender": sender, "status": response.status_code,
                                 "error": response.text[:500]}))
        raise HTTPException(502, "Could not send email. Please retry.")
