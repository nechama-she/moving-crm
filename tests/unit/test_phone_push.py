import json
import sys
import time
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
import phone_push
import realtime_handler

# RFC 8291, section 5.
P256DH = 'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4'
AUTH = 'BTBZMqHH6r4Tts7J_aSIgg'


@pytest.fixture
def sent(monkeypatch):
    monkeypatch.setenv('JWT_SECRET', 'testing-secret-at-least-thirty-two-characters')
    monkeypatch.setenv('REALTIME_CONNECTIONS_TABLE', 'connections')
    monkeypatch.setenv('REALTIME_MANAGEMENT_ENDPOINT', 'https://example.test/live')
    table, client, urlopen = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(realtime_handler.boto3, 'resource', lambda *a: SimpleNamespace(Table=lambda *a: table))
    monkeypatch.setattr(realtime_handler.boto3, 'client', lambda *a, **kw: client)
    monkeypatch.setattr(phone_push.urllib.request, 'urlopen', urlopen)
    return SimpleNamespace(table=table, client=client, urlopen=urlopen)


def phone(name, user_id, role, expires_in=60):
    return {'connection_id': f'phone:{name}', 'user_id': user_id, 'role': role, 'site': 'https://crm.test',
            'endpoint': f'https://fcm.googleapis.com/{name}', 'p256dh': P256DH, 'auth': AUTH, 'expires_at': int(time.time()) + expires_in}


def broadcast(payload):
    realtime_handler.handler({'action': 'broadcast', 'payload': payload}, None)


def phones_reached(sent):
    return sorted(call.args[0].full_url.rsplit('/', 1)[1] for call in sent.urlopen.call_args_list)


def test_encryption_matches_the_standard():
    key = ec.derive_private_key(int.from_bytes(phone_push._unb64('yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw'), 'big'), ec.SECP256R1())
    body = phone_push.encrypt(b'When I grow up, I want to be a watermelon', P256DH, AUTH, key, phone_push._unb64('DGv6ra1nlYgDCS1FRnbzlw'))
    assert phone_push._b64(body) == (
        'DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_y'
        'l95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN')


@pytest.mark.parametrize('payload,expected', [
    ({'type': 'lead_assigned', 'lead_id': '1', 'user_ids': ['rep-1']}, ['rep-1']),
    ({'type': 'lead_activity_changed', 'action': 'created', 'lead_id': '1', 'rep_ids': ['rep-1']}, ['rep-1']),
    # An unassigned lead's: the admins'.
    ({'type': 'lead_activity_changed', 'action': 'created', 'lead_id': '1', 'rep_ids': []}, ['admin']),
    # An admin's own lead.
    ({'type': 'lead_activity_changed', 'action': 'created', 'lead_id': '1', 'rep_ids': ['admin']}, ['admin']),
    # Only refreshes open pages.
    ({'type': 'followup_tasks_changed'}, []),
    # A customer page's own event never reaches staff phones.
    ({'type': 'customer_move_updated', 'customer_lead_id': '1'}, []),
])
def test_phones_get_the_notices_their_user_gets(sent, payload, expected):
    sent.table.scan.return_value = {'Items': [phone('admin', 'admin', 'admin'), phone('rep-1', 'rep-1', 'sales_rep'),
                                              phone('rep-2', 'rep-2', 'sales_rep'), phone('old', 'admin', 'admin', -1)]}
    broadcast(payload)
    assert phones_reached(sent) == expected
    sent.client.post_to_connection.assert_not_called()


def test_push_is_signed_with_the_key_the_phone_got(sent):
    sent.table.scan.return_value = {'Items': [phone('admin', 'admin', 'admin')]}
    broadcast({'type': 'lead_activity_changed', 'action': 'created', 'lead_id': '1'})
    token, key = sent.urlopen.call_args.args[0].headers['Authorization'].removeprefix('vapid t=').split(', k=')
    assert key == phone_push.public_key()
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone_push._unb64(key))
    assert jwt.decode(token, public, algorithms=['ES256'], audience='https://fcm.googleapis.com')['sub'] == 'https://crm.test'


def test_a_phone_that_is_gone_is_removed_and_others_still_get_it(sent):
    sent.table.scan.return_value = {'Items': [phone('gone', 'admin', 'admin'), phone('down', 'admin', 'admin'), phone('ok', 'admin', 'admin')]}

    def urlopen(request, timeout):
        if request.full_url.endswith('gone'):
            raise urllib.error.HTTPError(request.full_url, 410, 'Gone', {}, None)
        if request.full_url.endswith('down'):
            raise TimeoutError
        return MagicMock()
    sent.urlopen.side_effect = urlopen
    broadcast({'type': 'lead_activity_changed', 'action': 'created', 'lead_id': '1'})
    assert len(sent.urlopen.call_args_list) == 3
    sent.table.delete_item.assert_called_once_with(Key={'connection_id': 'phone:gone'})


def test_notice_events():
    row = {'type': 'customer_page_state_changed', 'row': {'lead_id': '1'}}
    batch = {'type': 'sales_work_queue_batch', 'events': [{'type': 'followup_tasks_changed'}, row, {**row, 'row': None}]}
    assert phone_push.notice_events(batch) == [row]
    assert len(phone_push.notice_events({'type': 'email_state_changed', 'emails': [{'id': '1'}, {'id': '2'}]})) == 2
    message = {'type': 'lead_message', 'notify': True, 'message': {'text': 'Hi', 'raw': 'x'}}
    assert phone_push.notice_events(message)[0]['message'] == {'text': 'Hi'}
    assert phone_push.notice_events({**message, 'notify': False}) == []


def test_a_long_message_fits_one_push(sent):
    sent.table.scan.return_value = {'Items': [phone('admin', 'admin', 'admin')]}
    broadcast({'type': 'lead_message', 'notify': True, 'user_ids': ['admin'], 'lead_id': '1', 'message': {'text': '\U0001f600' * 5000}})
    assert len(sent.urlopen.call_args.args[0].data) <= 4096


def test_save_phone(sent):
    user = SimpleNamespace(id='rep-1', role='sales_rep')
    phone_push.save_phone(user, 'https://web.push.apple.com/abc', P256DH, AUTH)
    row = sent.table.put_item.call_args.kwargs['Item']
    assert (row['user_id'], row['role']) == ('rep-1', 'sales_rep')
    for bad in ('https://example.test/abc', 'http://web.push.apple.com/abc', 'https://evilfcm.googleapis.com/x'):
        with pytest.raises(ValueError):
            phone_push.save_phone(user, bad, P256DH, AUTH)
    with pytest.raises(ValueError):
        phone_push.save_phone(user, 'https://web.push.apple.com/abc', 'AAAA', AUTH)


def test_other_reps_leads_are_marked_for_the_quiet_bell():
    event = {'type': 'sales_work_queue_batch', 'events': [{'type': 'a', 'rep_ids': ['rep-1']}, {'type': 'b', 'rep_ids': []}]}
    assert realtime_handler.for_user(event, 'admin')['events'] == [{'type': 'a', 'other_rep': True}, {'type': 'b'}]
    assert realtime_handler.for_user(event, 'rep-1')['events'] == [{'type': 'a'}, {'type': 'b'}]
    emails = {'type': 'email_state_changed', 'emails': [{'id': '1', 'rep_ids': ['rep-1']}, {'id': '2', 'rep_ids': []}]}
    assert [item['emails'][0]['id'] for item in phone_push.notice_events(realtime_handler.for_user(emails, 'admin'))] == ['2']
