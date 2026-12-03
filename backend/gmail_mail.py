"""Sending through a company's Gmail (Company.mail_provider == "google"), so the CRM's emails are in its Sent folder.

The company's Google codes (gmail_client_id, gmail_client_secret, from Google Cloud > Clients) and one sign-in with
Google from the company's settings (Connect Gmail): Google then gives a lasting token (gmail_refresh_token) the CRM
sends with."""
import base64
import json
import logging
import time
from email.message import EmailMessage
from email.utils import formataddr
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException

logger = logging.getLogger("moving-crm")

SCOPE = "https://www.googleapis.com/auth/gmail.send"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CALLBACK_PATH = "/api/gmail/oauth/callback"


def uses_gmail(company) -> bool:
    return bool(company is not None and (company.mail_provider or "") == "google")


def connect_url(company, origin):
    """Google's sign-in page for the company's mailbox; Google sends the browser back to the CRM (origin)."""
    from auth import _secret_key
    if not company.gmail_client_id or not company.gmail_client_secret:
        raise HTTPException(400, "Save the Google Client ID and secret first.")
    redirect_uri = origin.rstrip("/") + CALLBACK_PATH
    state = jwt.encode({"company_id": company.id, "redirect_uri": redirect_uri, "exp": int(time.time()) + 900},
                       _secret_key(), algorithm="HS256")
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": company.gmail_client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "login_hint": company.sender_email or "", "state": state})


def finish_connect(db, code, state):
    """Google's answer after the sign-in: the lasting token saved on the company. Returns the company."""
    from auth import _secret_key
    from models import Company
    try:
        data = jwt.decode(state, _secret_key(), algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(400, "The Gmail connection expired. Try again.")
    company = db.get(Company, data["company_id"])
    if company is None:
        raise HTTPException(404, "Company not found")
    response = httpx.post(TOKEN_URL, data={"code": code, "client_id": company.gmail_client_id,
                                           "client_secret": company.gmail_client_secret,
                                           "redirect_uri": data["redirect_uri"], "grant_type": "authorization_code"}, timeout=15)
    if response.status_code != 200 or not response.json().get("refresh_token"):
        logger.error(json.dumps({"event": "gmail_connect", "company": company.id, "status": response.status_code,
                                 "error": response.text[:500]}))
        raise HTTPException(502, "Google did not connect the Gmail. Try again.")
    company.gmail_refresh_token = response.json()["refresh_token"]
    db.commit()
    return company


def _token(company):
    """An access token to send as the company's Gmail."""
    if not company.gmail_refresh_token:
        raise HTTPException(503, "Gmail is not connected: click Connect Gmail in the company's settings.")
    response = httpx.post(TOKEN_URL, data={"client_id": company.gmail_client_id, "client_secret": company.gmail_client_secret,
                                           "refresh_token": company.gmail_refresh_token, "grant_type": "refresh_token"}, timeout=15)
    if response.status_code != 200:
        logger.error(json.dumps({"event": "gmail_token", "company": company.id, "status": response.status_code,
                                 "error": response.text[:500]}))
        raise HTTPException(502, "Gmail is disconnected: click Connect Gmail in the company's settings again.")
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
                          headers={"Authorization": "Bearer " + _token(company)},
                          json={"raw": base64.urlsafe_b64encode(message.as_bytes()).decode()}, timeout=30)
    if response.status_code != 200:
        logger.error(json.dumps({"event": "gmail_send", "sender": sender, "status": response.status_code,
                                 "error": response.text[:500]}))
        raise HTTPException(502, "Could not send email. Please retry.")
