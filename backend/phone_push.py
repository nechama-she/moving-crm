"""Phone notifications (web push): the CRM's notices on a user's phone, also when it is locked or the CRM is closed.

A phone is a row of the live connections table, beside the open pages, so realtime_handler's one broadcast decides who
gets an event on either. Its wording is the bell's (frontend/src/notices.ts, run on the phone by pushWorker.ts)."""

import base64
import hashlib
import json
import logging
import os
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import boto3
import jwt
from boto3.dynamodb.conditions import Attr
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

logger = logging.getLogger("moving-crm")

# A phone is kept this long after its user last opened the CRM on it.
KEPT_SECONDS = 60 * 24 * 3600
# The browsers' own push services: the only addresses the CRM sends to.
SERVICES = ("fcm.googleapis.com", ".push.apple.com", ".push.services.mozilla.com", ".notify.windows.com")
CURVE_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hkdf(key: bytes, salt: bytes | None, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(key)


def _point(key) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _signing_key():
    """The key that proves to the push services that the CRM is the sender: made from JWT_SECRET, so no other secret is
    kept. If that changes, each phone gets the new key the next time the CRM opens on it."""
    seed = _hkdf(os.environ["JWT_SECRET"].encode(), None, b"moving-crm phone notifications", 48)
    return ec.derive_private_key(int.from_bytes(seed, "big") % (CURVE_ORDER - 1) + 1, ec.SECP256R1())


def public_key() -> str:
    return _b64(_point(_signing_key()))


def _table():
    return boto3.resource("dynamodb").Table(os.environ["REALTIME_CONNECTIONS_TABLE"])


def save_phone(user, endpoint: str, p256dh: str, auth: str) -> None:
    """Keeps the user's phone, or keeps it longer. A phone has one row: whoever signed in on it last. ValueError when
    it is not a push address."""
    address = urlsplit(endpoint)
    host = address.hostname or ""
    if address.scheme != "https" or not any(host == item or (item[0] == "." and host.endswith(item)) for item in SERVICES):
        raise ValueError("Not a push service address")
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _unb64(p256dh))
    if len(_unb64(auth)) != 16:
        raise ValueError("Not a push key")
    _table().put_item(Item={
        "connection_id": f"phone:{hashlib.sha256(endpoint.encode()).hexdigest()}", "user_id": user.id, "role": user.role,
        "endpoint": endpoint, "p256dh": p256dh, "auth": auth, "site": os.getenv("PUBLIC_MOVE_ORIGIN", ""),
        "expires_at": int(time.time()) + KEPT_SECONDS,
    })


def forget_phones(user_id: str) -> None:
    """A deleted user's phones get nothing more."""
    if not os.getenv("REALTIME_CONNECTIONS_TABLE"):
        return
    table = _table()
    query = {"FilterExpression": Attr("user_id").eq(user_id) & Attr("endpoint").exists()}
    while True:
        response = table.scan(**query)
        for row in response.get("Items", []):
            table.delete_item(Key={"connection_id": row["connection_id"]})
        if "LastEvaluatedKey" not in response:
            return
        query["ExclusiveStartKey"] = response["LastEvaluatedKey"]


def notice_events(event: dict) -> list[dict]:
    """The events in this one that are a notice, one notice each; most events only refresh open pages. The one list of
    what goes to phones: a new kind of notice is added here, and its wording in notices.ts."""
    if event.get("other_rep"):
        return []  # On an admin's quiet bell only.
    kind = event.get("type")
    if kind == "sales_work_queue_batch":
        return [notice for item in event.get("events") or [] for notice in notice_events(item)]
    if kind == "email_state_changed":
        return [{"type": kind, "emails": [email]} for email in event.get("emails") or [] if not email.get("other_rep")]
    if kind == "lead_message":
        text = (event.get("message") or {}).get("text")
        return [{**event, "message": {"text": text}}] if event.get("notify") else []
    is_notice = {
        "customer_activity": event.get("activity"),
        "customer_page_state_changed": event.get("row"),
        "meeting_requested": event.get("meeting"),
        "lead_activity_changed": event.get("action") == "created",
        "lead_assigned": True,
    }.get(kind)
    return [event] if is_notice else []


def _short(value):
    """Long texts cut: a push holds 4 KB, and a notification shows a few lines."""
    if isinstance(value, dict):
        return {key: _short(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_short(item) for item in value]
    return value[:300] if isinstance(value, str) else value


def encrypt(data: bytes, p256dh: str, auth: str, key=None, salt: bytes | None = None) -> bytes:
    """data as only this phone can read it (RFC 8291, aes128gcm). key and salt: new for each push."""
    key = key or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    phone, ours = _unb64(p256dh), _point(key)
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone))
    secret = _hkdf(shared, _unb64(auth), b"WebPush: info\0" + phone + ours, 32)
    sealed = AESGCM(_hkdf(secret, salt, b"Content-Encoding: aes128gcm\0", 16)).encrypt(
        _hkdf(secret, salt, b"Content-Encoding: nonce\0", 12), data + b"\x02", None)
    return salt + (4096).to_bytes(4, "big") + bytes([len(ours)]) + ours + sealed


def _send(row: dict, event: dict, key) -> bool:
    """Sends one push. False when the phone is gone: notifications turned off, or signed out."""
    address = urlsplit(row["endpoint"])
    token = jwt.encode({"aud": f"{address.scheme}://{address.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": row["site"]},
                       key, algorithm="ES256")
    data = json.dumps(_short(event), separators=(",", ":"), ensure_ascii=False).encode()
    request = urllib.request.Request(row["endpoint"], encrypt(data, row["p256dh"], row["auth"]), {
        "Authorization": f"vapid t={token}, k={_b64(_point(key))}", "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream", "TTL": "86400", "Urgency": "high"}, method="POST")
    try:
        urllib.request.urlopen(request, timeout=5).close()
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            return False
        logger.warning("Phone notification refused: %s %s", exc.code, exc.read(300))
    except Exception as exc:  # One phone never stops the others, nor makes the whole event run again.
        logger.warning("Phone notification not sent: %s", exc)
    return True


def send_to_phones(pushes: list[tuple[dict, dict]], table) -> None:
    """Sends each phone its notices; a phone that is gone is removed."""
    key = _signing_key()
    with ThreadPoolExecutor(max_workers=10) as pool:
        sent = [(row, pool.submit(_send, row, event, key)) for row, event in pushes]
    for connection_id in {row["connection_id"] for row, result in sent if not result.result()}:
        table.delete_item(Key={"connection_id": connection_id})
