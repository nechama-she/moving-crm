"""A lead's new message goes live to the users who can open the lead's chat: the open chat box shows it, else a notice."""
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from boto3.dynamodb.types import TypeSerializer
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import message_stream_handler
from models import Base, Company, Lead, User, UserCompany


@pytest.fixture
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def postgres_functions(connection, record):
        connection.create_function("regexp_replace", 4, lambda value, pattern, new, flags: re.sub(pattern, new, value or ""))
        connection.create_function("right", 2, lambda value, length: (value or "")[-length:])

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([Company(id="gorilla", name="Gorilla", facebook_page_id="page-1", aircall_number_id="111"),
                         Company(id="wilson", name="Wilson", aircall_number_id="222")])
        for user_id, role in [("all-admin", "admin"), ("gorilla-admin", "admin"), ("wilson-admin", "admin"),
                              ("gorilla-rep", "sales_rep"), ("other-gorilla-rep", "sales_rep"), ("wilson-rep", "sales_rep"),
                              ("gorilla-dispatch", "dispatch")]:
            session.add(User(id=user_id, email=f"{user_id}@example.com", password_hash="x", name=user_id, role=role))
        session.flush()
        session.add_all([UserCompany(user_id="gorilla-admin", company_id="gorilla"), UserCompany(user_id="wilson-admin", company_id="wilson"),
                         UserCompany(user_id="gorilla-rep", company_id="gorilla"), UserCompany(user_id="wilson-rep", company_id="wilson"),
                         UserCompany(user_id="other-gorilla-rep", company_id="gorilla"),
                         UserCompany(user_id="gorilla-dispatch", company_id="gorilla")])
        session.add_all([Lead(id="lead-1", full_name="Sandta McClain", company_id="gorilla", facebook_user_id="meta-1", phone="(240) 555-0188", assigned_to="gorilla-rep",
                              created_at=datetime(2026, 12, 1, tzinfo=timezone.utc)),
                         # The same phone on another lead of the texted line, and on a lead of another line.
                         Lead(id="lead-2", full_name="Test lead", company_id="gorilla", phone="2405550188",
                              created_at=datetime(2026, 12, 11, tzinfo=timezone.utc)),
                         Lead(id="lead-3", full_name="Wilson lead", company_id="wilson", phone="2405550188")])
        session.commit()
        yield session
    engine.dispose()


def record(item):
    return {"eventName": "INSERT", "eventSourceARN": "arn:aws:dynamodb:us-east-1:1:table/conversations/stream/2026",
            "dynamodb": {"NewImage": {key: TypeSerializer().serialize(value) for key, value in item.items()}, "SequenceNumber": "1"}}


def test_lead_message_goes_to_the_users_who_can_open_the_lead_chat(db, monkeypatch):
    published = []
    monkeypatch.setattr(message_stream_handler, "publish_realtime_event", published.append)
    message = {"message_id": "m-1", "text": "Hello", "platform": "messenger"}
    message_stream_handler._publish_lead_message(db, ["lead-1"], "messenger", True, message)

    [event] = published
    # Admins of the lead's company or of every company, and the lead's own rep; no other rep of the company.
    assert sorted(event.pop("user_ids")) == ["all-admin", "gorilla-admin", "gorilla-rep"]
    assert event == {"type": "lead_message", "rep_ids": ["gorilla-rep"], "lead_id": "lead-1", "client": "Sandta McClain", "channel": "messenger",
                     "notify": True, "message": message}


@pytest.mark.parametrize("role, notify", [("user", True), ("assistant", False)])
def test_every_lead_message_goes_live_and_only_the_customers_notifies(db, role, notify):
    item = {"user_id": "meta-1", "page_id": "page-1", "message_id": "m-1", "timestamp": 1795000000000, "text": "Hi",
            "platform": "messenger", "role": role, "record_type": "message"}
    message_stream_handler._process_record(db, record(item), "1")
    lead_ids, channel, notified, message = db.info.pop("lead_message")
    assert (lead_ids, channel, notified, message["message_id"]) == (["lead-1"], "messenger", notify, "m-1")


def test_a_text_goes_live_to_every_lead_whose_chat_box_shows_it(db, monkeypatch):
    published = []
    monkeypatch.setattr(message_stream_handler, "publish_realtime_event", published.append)
    item = {"phone_number": "+12405550188", "company_number": "+12405550100", "number_id": 111, "message_id": "sms-1",
            "timestamp": 1795000000000, "text": "Hi", "direction": "received", "record_type": "message"}
    # Its phone on the texted Aircall line (the company's): both Gorilla leads, the newest first; not the Wilson one.
    lead_ids = message_stream_handler._text_chat_leads(db, item)
    assert lead_ids == ["lead-2", "lead-1"]
    message_stream_handler._publish_lead_message(db, lead_ids, "sms", True, item)
    # Both chat boxes get it; only the newest lead's is a notice.
    assert sorted((event["lead_id"], event["client"], sorted(event["user_ids"]), event["notify"]) for event in published) == [
        ("lead-1", "Sandta McClain", ["all-admin", "gorilla-admin", "gorilla-rep"], False),
        ("lead-2", "Test lead", ["all-admin", "gorilla-admin"], True),
    ]


@pytest.mark.parametrize("lead_2_rep, expected", [
    (None, []),  # One of the customer's leads is unassigned: every admin's main bell.
    ("gorilla-admin", ["gorilla-admin", "gorilla-rep"]),  # One is an admin's: their main bell.
])
def test_a_text_on_several_leads_names_all_their_reps(db, monkeypatch, lead_2_rep, expected):
    db.get(Lead, "lead-2").assigned_to = lead_2_rep
    db.commit()
    published = []
    monkeypatch.setattr(message_stream_handler, "publish_realtime_event", published.append)
    message_stream_handler._publish_lead_message(db, ["lead-2", "lead-1"], "sms", True, {"text": "Hi"})
    assert [sorted(event["rep_ids"]) for event in published] == [expected, expected]


def test_a_customer_page_chat_is_sent_once(monkeypatch):
    chat = {"type": "customer_page_state_changed", "row": {"lead_id": "lead-1"}, "rep_ids": ["gorilla-admin"]}
    unassigned = {**chat, "rep_ids": []}
    events = iter([chat, unassigned])
    published = []
    monkeypatch.setattr(message_stream_handler, "SessionLocal", MagicMock())
    monkeypatch.setattr(message_stream_handler, "_customer_page_chat", lambda db, record: next(events))
    monkeypatch.setattr(message_stream_handler, "publish_realtime_event", published.append)
    message_stream_handler.handler({"Records": [{}, {}]}, None)
    assert published == [chat, {"type": "sales_work_queue_batch", "events": [unassigned]}]
