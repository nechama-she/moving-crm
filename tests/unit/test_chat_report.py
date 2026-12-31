"""The chat's one call when the customer has sent all their files: Import from chat and the report, in the worker."""
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ.setdefault('JWT_SECRET', 'test-only-secret-with-at-least-32-characters')


@pytest.fixture
def db(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from models import Base, Company, Lead, LeadAttachment, PublicMoveAccess, User
    monkeypatch.setenv('PUBLIC_MOVE_SYNC_QUEUE_URL', 'queue')
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        from datetime import datetime, timedelta
        session.add_all([
            Company(id='c1', name='Movers'), User(id='chat', name='Chat', email='chat@example.com', role='admin', password_hash='x'),
            Lead(id='l1', full_name='Ann', company_id='c1', status='New'),
            PublicMoveAccess(id='a1', lead_id='l1', job_id='j1', key_hash='k', request_hash='r', token_hash='t',
                             expires_at=datetime.utcnow() + timedelta(days=1)),
            LeadAttachment(id='f1', lead_id='l1', file_name='video.mp4', file_size=1, file_blob=b'', uploaded_by='chat',
                           liveswitch_panel_visible=False),
        ])
        session.commit()
        yield session
    engine.dispose()


def test_the_call_only_queues_the_work(db, monkeypatch):
    from models import Lead, User
    from routes import public_moves
    sqs, page = MagicMock(), MagicMock()
    monkeypatch.setattr(public_moves.boto3, 'client', lambda name: sqs)
    monkeypatch.setattr(public_moves, 'generate_customer_page', page)
    user = db.get(User, 'chat')
    run_id = public_moves.chat_report('l1', None, user, db)['id']
    page.assert_called_once_with('l1', user, db)
    assert json.loads(sqs.send_message.call_args.kwargs['MessageBody']) == {'chat_report': 'l1', 'actor_id': 'chat', 'run_id': run_id, 'files': None}
    # A booked lead keeps its price.
    db.get(Lead, 'l1').status = 'Booked'
    db.commit()
    with pytest.raises(HTTPException) as error:
        public_moves.chat_report('l1', None, user, db)
    assert error.value.status_code == 409 and sqs.send_message.call_count == 1


def test_the_worker_imports_every_page_then_runs_the_report(db, monkeypatch):
    import public_move_sync_handler as worker
    from models import ChatReport, LeadAttachment, User
    from routes import liveswitch, public_moves
    db.add(ChatReport(id='run', lead_id='l1'))
    db.commit()

    def status():
        result = public_moves.chat_report_status('l1', 'run', db.get(User, 'chat'), db)
        return result['status'], result['error']

    assert status() == ('running', '')
    pages = [{'done': False, 'conversation': 0, 'cursor': {'user_id': 'fb'}, 'failed': 0},
             {'done': False, 'conversation': 1, 'cursor': None, 'failed': 0}, {'done': True, 'failed': 0}]
    asked, report = [], MagicMock()

    def imported(lead_id, body, user, session):
        asked.append((lead_id, body.conversation, body.cursor, user.id))
        return pages[len(asked) - 1]

    monkeypatch.setattr(public_moves, 'import_chat_files', imported)
    monkeypatch.setattr(liveswitch, 'trigger_lead_spark', report)
    monkeypatch.setattr(worker, 'SessionLocal', lambda: MagicMock(__enter__=lambda _: db, __exit__=lambda *_: False))
    event = {'Records': [{'messageId': 'm', 'body': json.dumps({'chat_report': 'l1', 'actor_id': 'chat', 'run_id': 'run'})}]}
    assert worker.handler(event, None) == {'batchItemFailures': []}
    assert asked == [('l1', 0, None, 'chat'), ('l1', 0, {'user_id': 'fb'}, 'chat'), ('l1', 1, None, 'chat')]
    report.assert_not_called()  # No files in the chat: no report.
    assert status() == ('failed', 'The chat has no files.')
    db.get(LeadAttachment, 'f1').liveswitch_panel_visible = True
    db.commit()

    def run_with(status, files):
        from models import LeadLiveSwitch
        db.merge(LeadLiveSwitch(lead_id='l1', details=json.dumps({'last_spark_id': 's1', 'last_spark_status': status,
                                                                  'report_files': [{'id': file} for file in files]})))
        db.commit()
        report.reset_mock()
        asked.clear()
        assert worker.handler(event, None) == {'batchItemFailures': []}
        return report.call_count, json.loads(db.get(LeadLiveSwitch, 'l1').details).get('last_spark_id')

    # The same files: not made again. A file sent since, or a failed report: the one before goes to history, a new one runs.
    assert run_with('running', ['f1']) == (0, 's1')
    assert run_with('completed', ['f1']) == (0, 's1')
    assert run_with('running', ['f0']) == (1, None)
    assert run_with('failed', ['f1']) == (1, None)
    report.assert_called_once_with('l1', None, db)
    # The files changed since the call; the retries ran out; nothing came for an hour; another lead's report.
    assert status()[0] == 'failed'
    run = db.get(ChatReport, 'run')
    run.step = 'importing'
    db.commit()
    monkeypatch.setenv('PUBLIC_MOVE_SYNC_DLQ_ARN', 'dead')
    worker.handler({'Records': [{**event['Records'][0], 'eventSourceARN': 'dead'}]}, None)
    assert status() == ('failed', 'The report could not be made.')
    from datetime import datetime, timedelta
    run.step, run.created_at = 'importing', datetime.utcnow() - timedelta(minutes=61)
    db.commit()
    assert status() == ('failed', 'The report took too long.')
    with pytest.raises(HTTPException) as error:
        public_moves.chat_report_status('l1', 'other', db.get(User, 'chat'), db)
    assert error.value.status_code == 404


def test_from_the_chats_call_to_the_liveswitch_report(monkeypatch):
    """The real code all the way; only the outside services are stand-ins: Facebook, the message table, S3, SQS and LiveSwitch."""
    import io
    from datetime import timedelta
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    import boto3
    import db as dynamo
    import meta_attachment_archiver as archiver
    import public_move_sync_handler as worker
    from models import Base, Company, Lead, LeadAttachment, LeadJob, LeadLiveSwitch, PublicMoveUpload, User
    from routes import liveswitch, public_moves
    monkeypatch.setenv('PUBLIC_MOVE_SYNC_QUEUE_URL', 'queue')
    monkeypatch.setenv('ATTACHMENTS_BUCKET', 'bucket')
    monkeypatch.setattr(public_moves, 'setting', lambda name: 'https://move.example.test' if name == 'PUBLIC_MOVE_ORIGIN' else '')
    monkeypatch.delenv('REALTIME_FUNCTION_NAME', raising=False)
    engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr(worker, 'SessionLocal', maker)
    session = maker()
    session.add_all([
        Company(id='c1', name='Movers', phone='5550009999', facebook_page_id='page'),
        User(id='chat', name='Chat', email='chat@example.com', role='admin', password_hash='x'),
        Lead(id='l1', full_name='Ann', company_id='c1', status='New', facebook_user_id='fb'),
        LeadJob(id='j1', lead_id='l1', company_id='c1', job_order=1),
    ])
    session.commit()

    # Facebook's links and the saved messages: a video over the live limit, a text, a photo, another page's photo, a photo
    # whose link expired and a shared location (no file).
    files = {'https://fb/video.mp4': (b'\0\0\0\x18ftypmp42' + b'v' * (16 * 1024 * 1024), 'video/mp4'),
             'https://fb/photo.jpg': (b'\xff\xd8\xff\xe0' + b'p' * 100, 'image/jpeg'),
             'https://fb/late.jpg': (b'\xff\xd8\xff\xe0' + b'l' * 100, 'image/jpeg')}

    def message(message_id, *urls, page='page'):
        return {'user_id': 'fb', 'message_id': message_id, 'page_id': page, 'platform': 'messenger', 'text': '' if urls else 'hi',
                'attachments': [{'type': 'video' if url.endswith('mp4') else 'image', 'payload': {'url': url}} for url in urls]}

    messages = [message('m1', 'https://fb/video.mp4'), message('m2'), message('m3', 'https://fb/photo.jpg'),
                message('m4', 'https://fb/photo.jpg', page='other'), message('gone', 'https://fb/expired.jpg'),
                {**message('place'), 'attachments': [{'type': 'location', 'payload': {'coordinates': {'lat': 1, 'long': 2}}}]}]

    def query(ExclusiveStartKey=None, **_):
        at = ExclusiveStartKey['at'] if ExclusiveStartKey else 0
        more = {'LastEvaluatedKey': {'user_id': 'fb', 'at': at + 1}} if at + 1 < len(messages) else {}
        return {'Items': messages[at:at + 1], **more}

    def facebook(request, timeout):
        content, kind = files[request.full_url]
        response = MagicMock(headers={'content-length': str(len(content)), 'content-type': kind}, read=io.BytesIO(content).read)
        response.__enter__.return_value = response
        return response

    bucket, queue, calls, uploaded = {}, [], [], []
    s3, sqs = MagicMock(), MagicMock()
    s3.put_object.side_effect = lambda Key, Body, **_: bucket.__setitem__(Key, bytes(Body))
    s3.get_object.side_effect = lambda Key, **_: {'Body': MagicMock(iter_chunks=lambda chunk_size: iter([bucket[Key]])),
                                                  'ContentLength': len(bucket[Key])}
    sqs.send_message.side_effect = lambda MessageBody, DelaySeconds=0, **_: queue.append((json.loads(MessageBody), DelaySeconds))

    def send_batch(Entries, **_):
        queue.extend((json.loads(entry['MessageBody']), 0) for entry in Entries)
        return {'Successful': Entries}

    sqs.send_message_batch.side_effect = send_batch

    def live_switch(path, body):
        calls.append((path, body))
        if path == 'conversations':
            return {'id': f'conversation-{sum(call[0] == path for call in calls)}'}
        if 'upload-urls' in path:
            return {'results': [{'fileName': file['fileName'], 'presignedUrl': 'https://x.amazonaws.com/' + file['fileName']} for file in body]}
        return {'id': f'spark-{sum(call[0].endswith("sparks") for call in calls)}', 'status': 'queued'}

    def put(url, content, **_):
        uploaded.append((url, sum(len(chunk) for chunk in content)))
        return MagicMock()

    monkeypatch.setattr(boto3, 'client', lambda name, **_: {'s3': s3, 'sqs': sqs}[name])
    monkeypatch.setattr(dynamo, 'conversations_table', MagicMock(query=query))
    monkeypatch.setattr(archiver, 'urlopen', facebook)
    monkeypatch.setattr(liveswitch, '_connection_config', lambda: {'spark_template_id': 'template'})
    monkeypatch.setattr(liveswitch, '_api_post', live_switch)
    monkeypatch.setattr(worker.httpx, 'put', put)

    def work():
        """Every queued message, in order, until only delayed ones are left (returned)."""
        delayed = []
        while queue:
            body, delay = queue.pop(0)
            if delay:
                delayed.append((body, delay))
            else:
                event = {'Records': [{'messageId': 'm', 'body': json.dumps(body)}]}
                assert worker.handler(event, None) == {'batchItemFailures': []}, body
        return delayed

    def call(*links):
        with maker() as request_db:
            body = public_moves.ChatReportRequest(files=list(links)) if links else None
            run = public_moves.chat_report('l1', body, request_db.get(User, 'chat'), request_db)
            assert run['status'] == 'running'
            return run['id']

    def answer(run_id):
        with maker() as request_db:
            return public_moves.chat_report_status('l1', run_id, request_db.get(User, 'chat'), request_db)

    def status(run_id):
        return answer(run_id)['status']

    def details():
        session.expire_all()
        return json.loads(session.get(LeadLiveSwitch, 'l1').details)

    def five_minutes_later(delayed):
        state = details()
        assert delayed[0][0] == {'start_report': state['last_spark_id'], 'lead_id': 'l1'} and 290 < delayed[0][1] <= 300
        state['last_spark_at'] -= 400
        session.get(LeadLiveSwitch, 'l1').details = json.dumps(state)
        for row in session.query(PublicMoveUpload):
            row.synced_at -= timedelta(seconds=400)
        session.commit()
        queue.append((delayed[0][0], 0))
        return work()

    # The call: only a queued message. The worker: both of the customer's files imported and in LiveSwitch, the report waiting.
    first = call()
    assert not calls and len(queue) == 1 and status(first) == 'running'
    delayed = work()
    assert status(first) == 'running'
    assert sorted(size for _, size in uploaded) == [104, 12 + 16 * 1024 * 1024]
    assert sorted(path for path, _ in calls) == ['conversations', 'conversations/conversation-1/upload-urls/images',
                                                 'conversations/conversation-1/upload-urls/videos']
    assert len(details()['report_files']) == 2 and session.query(LeadAttachment).count() == 2
    # "Yes" again with nothing new: nothing more is done.
    before = len(calls)
    call()
    assert work() == [] and len(calls) == before
    # Five minutes later the report starts, and its result is checked for.
    checks = five_minutes_later(delayed)
    assert calls[-1] == ('conversations/conversation-1/sparks', {'sparkTemplateId': 'template', 'shareWith': ['anyone']})
    assert details()['last_spark_id'] == 'spark-1' and checks[0][0]['check_report'] == 'spark-1'
    # Its result is in the CRM: done.
    state = details()
    session.get(LeadLiveSwitch, 'l1').details = json.dumps({**state, 'last_spark_status': 'completed', 'spark_extracted_id': 'spark-1'})
    session.commit()
    assert answer(first) == {'id': first, 'status': 'completed', 'error': '', 'missing_files': 1}  # The expired one.
    # Another photo after it, then "yes": a new report of all three files; the first one is in history.
    messages.append(message('m5', 'https://fb/late.jpg'))
    second = call()
    assert status(second) == 'running'  # Not the first report's "completed".
    five_minutes_later(work())
    assert status(second) == 'running'
    state = details()
    assert calls[-1][0] == 'conversations/conversation-2/sparks'
    assert (state['last_spark_id'], len(state['report_files'])) == ('spark-2', 3)
    assert [row['last_spark_id'] for row in state['spark_history']] == ['spark-1']
    # A list of links: the report is only of those, also when the chat's other files are in the CRM already. In a message
    # with two files, only the listed one is imported. A link that is not in the lead's chat is not downloaded.
    files['https://fb/new.jpg'] = files['https://fb/unwanted.jpg'] = (b'\xff\xd8\xff\xe0' + b'n' * 100, 'image/jpeg')
    files['https://fb/elsewhere.jpg'] = files['https://fb/new.jpg']
    messages.append(message('m6', 'https://fb/unwanted.jpg', 'https://fb/new.jpg'))
    listed = call('https://fb/late.jpg', 'https://fb/new.jpg', 'https://fb/elsewhere.jpg')
    five_minutes_later(work())
    sources = {row.id: row.source_external_id for row in session.query(LeadAttachment)}
    assert {sources[file['id']] for file in details()['report_files']} == {'m5:0', 'm6:1'}
    assert sorted(sources.values()) == ['m1:0', 'm3:0', 'm5:0', 'm6:1']
    assert answer(listed)['missing_files'] == 1
    # The same list again: not made again.
    before = len(calls)
    call('https://fb/late.jpg', 'https://fb/new.jpg', 'https://fb/elsewhere.jpg')
    assert work() == [] and len(calls) == before
    # Not one file of the chat could be imported: said so, not "no files".
    session.query(PublicMoveUpload).delete()
    session.query(LeadAttachment).delete()
    session.commit()
    messages[:] = [message('gone', 'https://fb/expired.jpg')]
    third = call()
    work()
    assert answer(third) == {'id': third, 'status': 'failed', 'error': "The chat's files could not be imported.", 'missing_files': 1}
    session.close()
    engine.dispose()
