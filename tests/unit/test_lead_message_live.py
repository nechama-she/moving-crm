"""A lead's new message goes live to the users who can open the lead's chat: the open chat box shows it, else a notice."""
import sys
from pathlib import Path

import pytest
from boto3.dynamodb.types import TypeSerializer
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import message_stream_handler
from models import Base, Company, Lead, User, UserCompany


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([Company(id="gorilla", name="Gorilla", facebook_page_id="page-1"), Company(id="wilson", name="Wilson")])
        for user_id, role in [("all-admin", "admin"), ("gorilla-admin", "admin"), ("wilson-admin", "admin"),
                              ("gorilla-rep", "sales_rep"), ("wilson-rep", "sales_rep"), ("gorilla-dispatch", "dispatch")]:
            session.add(User(id=user_id, email=f"{user_id}@example.com", password_hash="x", name=user_id, role=role))
        session.flush()
        session.add_all([UserCompany(user_id="gorilla-admin", company_id="gorilla"), UserCompany(user_id="wilson-admin", company_id="wilson"),
                         UserCompany(user_id="gorilla-rep", company_id="gorilla"), UserCompany(user_id="wilson-rep", company_id="wilson"),
                         UserCompany(user_id="gorilla-dispatch", company_id="gorilla")])
        session.add(Lead(id="lead-1", full_name="Sandta McClain", company_id="gorilla", facebook_user_id="meta-1"))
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
    message_stream_handler._publish_lead_message(db, "lead-1", "messenger", True, message)

    [event] = published
    # Admins of the lead's company or of every company, and its company's sales reps; no one else.
    assert sorted(event.pop("user_ids")) == ["all-admin", "gorilla-admin", "gorilla-rep"]
    assert event == {"type": "lead_message", "lead_id": "lead-1", "client": "Sandta McClain", "channel": "messenger",
                     "notify": True, "message": message}


@pytest.mark.parametrize("role, notify", [("user", True), ("assistant", False)])
def test_every_lead_message_goes_live_and_only_the_customers_notifies(db, role, notify):
    item = {"user_id": "meta-1", "page_id": "page-1", "message_id": "m-1", "timestamp": 1795000000000, "text": "Hi",
            "platform": "messenger", "role": role, "record_type": "message"}
    message_stream_handler._process_record(db, record(item), "1")
    lead_id, channel, notified, message = db.info.pop("lead_message")
    assert (lead_id, channel, notified, message["message_id"]) == ("lead-1", "messenger", notify, "m-1")
