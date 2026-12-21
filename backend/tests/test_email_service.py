from services import email_service


def test_send_alert_email_uses_smtp(monkeypatch):
    captured = {}

    def fake_send(to, subject, body):
        captured.update({"to": to, "subject": subject, "body": body})
        return True

    monkeypatch.setattr(email_service, "send_email", fake_send)
    sent = email_service.send_alert_email(
        "ali@example.com", "Ali", "flood", "Elevated flood risk in Karachi", "high", "Karachi"
    )
    assert sent is True
    assert captured["to"] == "ali@example.com"
    assert "High" in captured["subject"]
    assert "Karachi" in captured["body"]
    assert "Elevated flood risk" in captured["body"]


def test_send_alert_email_requires_recipient(monkeypatch):
    monkeypatch.setattr(email_service, "send_email", lambda *args: (_ for _ in ()).throw(AssertionError("no send")))
    assert email_service.send_alert_email("", "Ali", "flood", "msg") is False


def test_send_alert_digest_lists_alerts(monkeypatch):
    captured = {}

    def fake_send(to, subject, body):
        captured.update({"to": to, "subject": subject, "body": body})
        return True

    monkeypatch.setattr(email_service, "send_email", fake_send)
    alerts = [
        {"type": "flood", "message": "Elevated flood risk in Swat (high)", "severity": "high", "location": "Swat"},
        {"type": "earthquake", "message": "M5.2 earthquake: Hindu Kush", "severity": "moderate", "location": "Hindu Kush"},
    ]
    assert email_service.send_alert_digest_email("ali@example.com", "Ali", alerts) is True
    assert captured["to"] == "ali@example.com"
    assert "2 new risk alert" in captured["subject"]
    assert "Swat" in captured["body"]
    assert "Hindu Kush" in captured["body"]
    assert "HIGH" in captured["body"]


def test_smtp_configured_reads_env(monkeypatch):
    monkeypatch.setattr(email_service, "SMTP_EMAIL", "bot@example.com")
    monkeypatch.setattr(email_service, "SMTP_PASSWORD", "secret")
    assert email_service.smtp_configured() is True
    monkeypatch.setattr(email_service, "SMTP_PASSWORD", "")
    assert email_service.smtp_configured() is False
