from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
import sys

import pytest
from fastapi import HTTPException

mock_auth = MagicMock()
mock_auth.get_current_user = MagicMock()
sys.modules.setdefault("auth", mock_auth)

from routes import chats


class FakeLead(SimpleNamespace):
    """A lead row: hashable by identity, as SQLAlchemy rows are."""
    __hash__ = object.__hash__
    instagram_user_id = None

    def __init__(self, **fields):
        super().__init__(**{"contacts": [], **fields})  # Extra phones and emails: none unless given.


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args):
        return self

    def options(self, *args):
        return self

    def all(self):
        return self.rows


class FakeDb:
    def __init__(self, lead_rows):
        self.lead_rows = lead_rows

    def query(self, model):
        if model is chats.Lead:
            return FakeQuery(self.lead_rows)
        return FakeQuery([("company-1",)])


def test_timestamp_normalizes_milliseconds_and_seconds():
    assert chats._timestamp(1_777_000_000_000) == 1_777_000_000
    assert chats._timestamp(1_777_000_000) == 1_777_000_000


def test_sms_page_queries_timestamp_index_newest_first(monkeypatch):
    table = MagicMock()
    table.query.return_value = {"Items": [{"message_id": "m1"}], "LastEvaluatedKey": {"cursor": "next"}}
    monkeypatch.setattr(chats, "sms_messages_table", table)

    items, cursor = chats._query_sms_page({"cursor": "current"}, 20)

    assert items == [{"message_id": "m1"}]
    assert cursor == {"cursor": "next"}
    kwargs = table.query.call_args.kwargs
    assert kwargs["IndexName"] == "record-type-timestamp-index"
    assert kwargs["ScanIndexForward"] is False
    assert kwargs["Limit"] == 20
    assert kwargs["ExclusiveStartKey"] == {"cursor": "current"}


def test_meta_page_queries_timestamp_index_newest_first(monkeypatch):
    table = MagicMock()
    table.query.return_value = {"Items": [{"message_id": "m1"}], "LastEvaluatedKey": {"cursor": "next"}}
    monkeypatch.setattr(chats, "conversations_table", table)

    items, cursor = chats._query_meta_page({"cursor": "current"}, 20)

    assert items == [{"message_id": "m1"}]
    assert cursor == {"cursor": "next"}
    kwargs = table.query.call_args.kwargs
    assert kwargs["IndexName"] == "record-type-timestamp-index"
    assert kwargs["ScanIndexForward"] is False
    assert kwargs["Limit"] == 20
    assert kwargs["ExclusiveStartKey"] == {"cursor": "current"}


def test_cursor_preserves_dynamodb_number_types():
    meta_key = {"user_id": "meta-1", "timestamp": Decimal("123.456")}
    sms_key = {"phone_number": "+12125550199", "timestamp": Decimal("789")}

    decoded_meta, decoded_sms = chats._decode_cursor(chats._encode_cursor(meta_key, sms_key))

    assert decoded_meta == meta_key
    assert decoded_sms == sms_key
    assert isinstance(decoded_meta["timestamp"], Decimal)


def test_reads_more_pages_until_unique_conversation_limit(monkeypatch):
    company = SimpleNamespace(name="Moving Co", aircall_number_id="company-number-1")
    leads = [
        FakeLead(
            id=f"lead-{number}", company_id="company-1", assigned_to=None,
            full_name=f"Client {number}", phone="", facebook_user_id=f"meta-{number}",
            company=company, assignee=None, created_at=datetime(2026, 1, number),
            updated_at=datetime(2026, 1, number),
        )
        for number in (1, 2)
    ]
    meta_pages = iter([
        ([{"user_id": "meta-1", "platform": "messenger", "text": "one", "timestamp": 1}], {"page": "2"}),
        ([{"user_id": "meta-1", "platform": "messenger", "text": "new one", "timestamp": 2}], {"page": "3"}),
        ([{"user_id": "meta-2", "platform": "messenger", "text": "two", "timestamp": 3}], None),
    ])
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(
        chats,
        "_query_meta_page",
        lambda start_key, limit: next(meta_pages),
    )

    result = chats.get_all_chats(
        cursor="", limit=2, source="meta", user=SimpleNamespace(id="admin-1", role="admin"), db=FakeDb(leads),
    )

    assert len(result["items"]) == 2
    assert {item["lead_id"] for item in result["items"]} == {"lead-1", "lead-2"}


def test_returns_all_conversations_from_final_full_batch(monkeypatch):
    company = SimpleNamespace(name="Moving Co")
    lead_rows = [
        FakeLead(
            id=f"lead-{number}", company_id="company-1", assigned_to=None,
            full_name=f"Client {number}", phone="", facebook_user_id=f"meta-{number}",
            company=company, assignee=None, created_at=datetime(2026, 1, 1),
            updated_at=datetime(2026, 1, 1),
        )
        for number in range(1, 28)
    ]
    pages = iter([
        ([{"user_id": f"meta-{number}", "platform": "messenger", "text": str(number), "timestamp": number} for number in range(1, 16)], {"page": "2"}),
        ([{"user_id": f"meta-{number}", "platform": "messenger", "text": str(number), "timestamp": number} for number in range(16, 28)], None),
    ])
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(
        chats,
        "_query_meta_page",
        lambda start_key, limit: next(pages),
    )

    result = chats.get_all_chats(
        cursor="", limit=20, source="meta", user=SimpleNamespace(id="admin-1", role="admin"), db=FakeDb(lead_rows),
    )

    assert len(result["items"]) == 27


def test_keeps_meta_and_sms_sources_separate(monkeypatch):
    company = SimpleNamespace(name="Moving Co")
    lead = FakeLead(
        id="lead-1",
        company_id="company-1",
        assigned_to="rep-1",
        full_name="Jane Client",
        phone="(212) 555-0199",
        facebook_user_id="meta-1",
        company=company,
        assignee=SimpleNamespace(name="Alex Rep", aircall_number_id="rep-number-1"),
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 2),
    )
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(
        chats,
        "_query_meta_page",
        lambda start_key, limit: ([
                {"user_id": "meta-1", "platform": "messenger", "text": "Old", "timestamp": 10},
                {"user_id": "meta-1", "platform": "messenger", "text": "Newest", "timestamp": 30},
                {"user_id": "meta-1", "platform": "instagram", "text": "Instagram", "timestamp": 20},
            ], None),
    )
    monkeypatch.setattr(
        chats,
        "_query_sms_page",
        lambda start_key, limit: ([{
            "phone_number": "+12125550199",
            "company_name": "Moving Co",
            "number_id": "rep-number-1",
            "sales_name": "Message Sender",
            "text": "SMS",
            "timestamp": 25,
            "direction": "received",
        }], None),
    )

    meta_result = chats.get_all_chats(
        cursor="",
        limit=20,
        source="meta",
        user=SimpleNamespace(id="admin-1", role="admin"),
        db=FakeDb([lead]),
    )
    sms_result = chats.get_all_chats(
        cursor="",
        limit=20,
        source="sms",
        user=SimpleNamespace(id="admin-1", role="admin"),
        db=FakeDb([lead]),
    )

    assert [item["platform"] for item in meta_result["items"]] == ["messenger", "instagram"]
    assert meta_result["items"][0]["message"] == "Newest"
    assert meta_result["items"][0]["rep"] == "Alex Rep"
    assert [item["platform"] for item in sms_result["items"]] == ["sms"]
    assert sms_result["items"][0]["rep"] == "Alex Rep"
    assert all(item["lead_id"] == "lead-1" for item in meta_result["items"] + sms_result["items"])


def test_unmatched_sms_is_returned_without_a_lead_link(monkeypatch):
    lead = FakeLead(
        id="lead-sean", company_id="company-1", assigned_to="sean",
        full_name="Shared Client", phone="18046374931", facebook_user_id="",
        company=SimpleNamespace(name="Moving Co", aircall_number_id="company-number"),
        assignee=SimpleNamespace(name="Sean", aircall_number_id="sean-number"),
        created_at=datetime(2026, 1, 1), updated_at=datetime(2026, 1, 2),
    )
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(
        chats,
        "_query_sms_page",
        lambda start_key, limit: ([{
            "phone_number": "+18046374931",
            "number_id": "bushra-number",
            "sales_name": "Bushra A",
            "text": "Bushra message",
            "timestamp": 25,
            "direction": "sent",
        }], None),
    )

    result = chats.get_all_chats(
        cursor="", limit=20, source="sms",
        user=SimpleNamespace(id="admin-1", role="admin"), db=FakeDb([lead]),
    )

    assert len(result["items"]) == 1
    assert result["items"][0]["lead_id"] == ""
    assert result["items"][0]["client"] == "+18046374931"


def test_unmatched_meta_message_uses_sender_id_without_a_lead_link(monkeypatch):
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(
        chats,
        "_query_meta_page",
        lambda start_key, limit: ([{
            "user_id": "sender-123",
            "platform": "messenger",
            "text": "Hello",
            "timestamp": 25,
            "role": "user",
        }], None),
    )

    result = chats.get_all_chats(
        cursor="", limit=20, source="meta",
        user=SimpleNamespace(id="admin-1", role="admin"), db=FakeDb([]),
    )

    assert len(result["items"]) == 1
    assert result["items"][0]["lead_id"] == ""
    assert result["items"][0]["client"] == "sender-123"


def test_an_unsent_reply_is_not_the_conversations_last_word(monkeypatch):
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(chats, "_query_meta_page", lambda start_key, limit: ([
        {"user_id": "sender-123", "platform": "messenger", "text": "", "timestamp": 26, "role": "assistant",
         "send_status": "not_sent", "send_error": "No lead was found for this chat, so the AI did not answer"},
        {"user_id": "sender-123", "platform": "messenger", "text": "Hello", "timestamp": 25, "role": "user"},
    ], None))

    result = chats.get_all_chats(
        cursor="", limit=20, source="meta",
        user=SimpleNamespace(id="admin-1", role="admin"), db=FakeDb([]),
    )

    # The customer is still waiting: the list shows their message.
    assert [(item["message"], item["direction"]) for item in result["items"]] == [("Hello", "user")]


def test_returns_empty_without_company_access(monkeypatch):
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: [])

    result = chats.get_all_chats(
        source="meta",
        user=SimpleNamespace(id="admin-1", role="admin"),
        db=FakeDb([]),
    )

    assert result == {"items": [], "next_cursor": "", "has_more": False}


@pytest.mark.parametrize("role", ["dispatch", "foreman"])
def test_rejects_users_who_are_not_admins_or_reps(role):
    with pytest.raises(HTTPException) as exc:
        chats.get_all_chats(
            cursor="",
            limit=20,
            source="meta",
            user=SimpleNamespace(id="user-1", role=role),
            db=FakeDb([]),
        )

    assert exc.value.status_code == 403


def _website_message(text, timestamp, role="user", **extra):
    return {"user_id": "web-abc123", "platform": "website_gorillah_bot", "page_id": "gorillahaulers.com",
            "message_id": f"m-{timestamp}", "text": text, "timestamp": timestamp, "role": role, **extra}


class _HashableLead(SimpleNamespace):
    """A lead stand-in the route can de-duplicate like a model instance (it keys leads in a dict)."""
    __hash__ = object.__hash__
    instagram_user_id = None


def test_website_chat_links_the_whole_conversation_to_its_lead(monkeypatch):
    company = SimpleNamespace(name="Gorilla Haulers", aircall_number_id="")
    lead = _HashableLead(
        id="lead-7", company_id="company-1", assigned_to=None, full_name="Dana Demo", phone="2405550188",
        facebook_user_id=None, company=company, assignee=None, contacts=[],
        created_at=datetime(2026, 11, 1), updated_at=datetime(2026, 11, 1),
    )
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(chats, "_query_meta_page", lambda start_key, limit: ([
        _website_message("Your request is in. A moving specialist will call you.", 1_777_000_003_000, "assistant", lead_id="lead-7"),
        _website_message("I agree", 1_777_000_002_000, lead_id="lead-7"),
        _website_message("Hi, I'm moving a 2 bedroom", 1_777_000_001_000),
    ], None))

    result = chats.get_all_chats(
        cursor="", limit=20, source="meta", user=SimpleNamespace(id="admin-1", role="admin"), db=FakeDb([lead]),
    )

    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["lead_id"] == "lead-7"
    assert item["client"] == "Dana Demo"
    assert item["platform"] == "website_gorillah_bot"
    assert item["message_partition_key"] == "web-abc123"
    assert item["destination_name"] == "gorillahaulers.com"
    assert item["sender_label"] == "AI"


def test_website_chat_without_a_lead_is_a_website_visitor(monkeypatch):
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(chats, "_query_meta_page", lambda start_key, limit: (
        [_website_message("How much for a studio?", 1_777_000_001_000)], None))

    result = chats.get_all_chats(
        cursor="", limit=20, source="meta", user=SimpleNamespace(id="admin-1", role="admin"), db=FakeDb([]),
    )

    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["lead_id"] == ""
    assert item["client"] == "Website visitor"
    assert item["platform"] == "website_gorillah_bot"
    assert item["message_partition_key"] == "web-abc123"
    assert item["destination_name"] == "gorillahaulers.com"


def test_website_chat_thread_reads_every_page_of_that_platform(monkeypatch):
    table = MagicMock()
    table.query.side_effect = [
        {"Items": [_website_message("one", 1)], "LastEvaluatedKey": {"user_id": "web-abc123", "timestamp": 1}},
        {"Items": [_website_message("two", 2, "assistant")]},
    ]
    monkeypatch.setattr(chats, "conversations_table", table)

    result = chats.get_website_chat_messages("web-abc123", user=SimpleNamespace(id="admin-1", role="admin"))

    assert [message["text"] for message in result["messages"]] == ["one", "two"]
    assert table.query.call_args_list[1].kwargs["ExclusiveStartKey"] == {"user_id": "web-abc123", "timestamp": 1}
    assert table.query.call_args.kwargs["ScanIndexForward"] is True
    assert "FilterExpression" in table.query.call_args.kwargs


def test_website_chat_thread_is_for_admins_and_reps():
    with pytest.raises(HTTPException) as exc:
        chats.get_website_chat_messages("web-abc123", user=SimpleNamespace(id="user-1", role="dispatch"))
    assert exc.value.status_code == 403


def _customer_page_message(text, timestamp, role="user", user_id="cp-access-1", **extra):
    return {"user_id": user_id, "platform": "customer_page_bot", "page_id": "Gorilla Haulers",
            "message_id": f"{user_id}-{timestamp}", "text": text, "timestamp": timestamp, "role": role, **extra}


def test_customer_page_chats_link_to_their_lead_as_two_conversations(monkeypatch):
    company = SimpleNamespace(name="Gorilla Haulers", aircall_number_id="")
    lead = _HashableLead(
        id="lead-7", company_id="company-1", assigned_to=None, full_name="Dana Demo", phone="2405550188",
        facebook_user_id=None, company=company, assignee=SimpleNamespace(name="Sam Rep"), contacts=[],
        created_at=datetime(2026, 11, 1), updated_at=datetime(2026, 11, 1),
    )
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(chats, "_query_meta_page", lambda start_key, limit: ([
        _customer_page_message("Your move date is now Dec 3.", 1_777_000_004_000, "assistant", lead_id="lead-7"),
        _customer_page_message("Move it to Dec 3", 1_777_000_003_000, lead_id="lead-7"),
        _customer_page_message("Add a piano", 1_777_000_002_000, user_id="cp-rep-access-1", lead_id="lead-7"),
        _customer_page_message("Hi", 1_777_000_001_000),
    ], None))

    result = chats.get_all_chats(
        cursor="", limit=20, source="meta", user=SimpleNamespace(id="admin-1", role="admin"), db=FakeDb([lead]),
    )

    items = {item["message_partition_key"]: item for item in result["items"]}
    assert set(items) == {"cp-access-1", "cp-rep-access-1"}
    customer, rep = items["cp-access-1"], items["cp-rep-access-1"]
    assert customer["conversation_id"] != rep["conversation_id"]
    for item in (customer, rep):
        assert item["lead_id"] == "lead-7"
        assert item["client"] == "Dana Demo"
        assert item["platform"] == "customer_page_bot"
        assert item["company"] == "Gorilla Haulers"
        assert item["rep"] == "Sam Rep"
        assert item["destination_name"] == "Gorilla Haulers"
        assert item["company_identifier"] == "Gorilla Haulers"
    assert customer["message"] == "Your move date is now Dec 3."
    assert customer["sender_label"] == "AI"
    assert rep["message"] == "Add a piano"


def test_customer_page_chat_without_a_lead_takes_its_company_from_page_id(monkeypatch):
    monkeypatch.setattr(chats, "_user_company_ids", lambda user, db: ["company-1"])
    monkeypatch.setattr(chats, "_query_meta_page", lambda start_key, limit: (
        [_customer_page_message("When is my move?", 1_777_000_001_000)], None))

    result = chats.get_all_chats(
        cursor="", limit=20, source="meta", user=SimpleNamespace(id="admin-1", role="admin"), db=FakeDb([]),
    )

    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["lead_id"] == ""
    assert item["client"] == "Customer page visitor"
    assert item["company"] == "Gorilla Haulers"
    assert item["destination_name"] == "Gorilla Haulers"
    assert item["platform"] == "customer_page_bot"


def test_customer_page_chat_thread_reads_only_that_platform(monkeypatch):
    table = MagicMock()
    table.query.return_value = {"Items": [_customer_page_message("one", 1), _customer_page_message("two", 2, "assistant")]}
    monkeypatch.setattr(chats, "conversations_table", table)

    result = chats.get_customer_page_chat_messages("cp-access-1", user=SimpleNamespace(id="admin-1", role="admin"))

    assert [message["text"] for message in result["messages"]] == ["one", "two"]
    assert table.query.call_args.kwargs["ScanIndexForward"] is True
    assert table.query.call_args.kwargs["FilterExpression"] == chats.Attr("platform").eq("customer_page_bot")


@pytest.mark.parametrize("role", ["dispatch", "foreman"])
def test_customer_page_chat_thread_is_for_admins_and_reps(role):
    with pytest.raises(HTTPException) as exc:
        chats.get_customer_page_chat_messages("cp-access-1", user=SimpleNamespace(id="user-1", role=role))

    assert exc.value.status_code == 403


class _AccessDb:
    def __init__(self, access_id):
        self.access_id = access_id

    def query(self, *args):
        query = MagicMock()
        query.filter.return_value.scalar.return_value = self.access_id
        return query


def test_lead_customer_page_chats_reads_the_customer_and_rep_conversations(monkeypatch):
    table = MagicMock()
    table.query.side_effect = lambda **kwargs: {"Items": [_customer_page_message(f"in {kwargs['KeyConditionExpression'].get_expression()['values'][1]}", 1)]}
    monkeypatch.setattr(chats, "conversations_table", table)

    result = chats.get_lead_customer_page_chats("lead-7", user=SimpleNamespace(id="admin-1", role="admin"), db=_AccessDb("access-1"))

    assert [m["text"] for m in result["customer"]] == ["in cp-access-1"]
    assert [m["text"] for m in result["rep"]] == ["in cp-rep-access-1"]


def test_lead_without_customer_page_has_no_customer_page_chats(monkeypatch):
    table = MagicMock()
    monkeypatch.setattr(chats, "conversations_table", table)

    result = chats.get_lead_customer_page_chats("lead-7", user=SimpleNamespace(id="admin-1", role="admin"), db=_AccessDb(None))

    assert result == {"customer": [], "rep": []}
    table.query.assert_not_called()


@pytest.mark.parametrize("role", ["sales_rep", "dispatch", "foreman"])
def test_lead_customer_page_chats_are_for_admins(role):
    with pytest.raises(HTTPException) as exc:
        chats.get_lead_customer_page_chats("lead-7", user=SimpleNamespace(id="user-1", role=role), db=_AccessDb("access-1"))

    assert exc.value.status_code == 403
