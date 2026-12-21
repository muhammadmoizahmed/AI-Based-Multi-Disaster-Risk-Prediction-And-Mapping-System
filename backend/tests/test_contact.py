import asyncio

from httpx import ASGITransport, AsyncClient

from main import app
from services import email_service


def test_send_contact_email_uses_smtp(monkeypatch):
    captured = {}
    monkeypatch.setenv('CONTACT_EMAIL', 'inbox@example.com')

    def fake_send(to, subject, body, reply_to=''):
        captured.update({'to': to, 'subject': subject, 'body': body, 'reply_to': reply_to})
        return True

    monkeypatch.setattr(email_service, 'send_email', fake_send)
    sent = email_service.send_contact_email('Ali', 'ali@example.com', 'Flood question', 'Hello there')
    assert sent is True
    assert captured['to'] == 'inbox@example.com'
    assert captured['reply_to'] == 'ali@example.com'
    assert '[Contact]' in captured['subject']
    assert 'Hello there' in captured['body']
    assert 'ali@example.com' in captured['body']


async def _post_contact(payload):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url='http://testserver') as client:
        return await client.post('/api/contact', json=payload)


def test_api_contact_validates_input():
    response = asyncio.run(_post_contact({'name': '', 'email': 'x', 'message': ''}))
    assert response.status_code == 422
    response = asyncio.run(_post_contact({'name': 'Ali', 'email': 'not-an-email', 'message': 'hi'}))
    assert response.status_code == 422


def test_api_contact_sends_message(monkeypatch):
    monkeypatch.setattr(email_service, 'smtp_configured', lambda: True)
    monkeypatch.setattr(email_service, 'send_contact_email', lambda *args, **kwargs: True)
    response = asyncio.run(_post_contact({'name': 'Ali', 'email': 'ali@example.com', 'subject': 'Hi', 'message': 'Test message'}))
    assert response.status_code == 200
    assert response.json()['success'] is True


def test_api_contact_reports_email_failure(monkeypatch):
    monkeypatch.setattr(email_service, 'smtp_configured', lambda: True)
    monkeypatch.setattr(email_service, 'send_contact_email', lambda *args, **kwargs: False)
    response = asyncio.run(_post_contact({'name': 'Ali', 'email': 'ali@example.com', 'message': 'Test message'}))
    assert response.status_code == 502
