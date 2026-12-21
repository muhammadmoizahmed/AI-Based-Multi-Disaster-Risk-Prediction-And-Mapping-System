"""Check the SMTP configuration used for email notifications.

Usage (from the backend directory):
    python check_smtp.py                  # login check only
    python check_smtp.py you@example.com  # login check + send a test email
"""
import os
import smtplib
import sys
from email.mime.text import MIMEText

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '.env'))

host = os.getenv('smtp_host') or os.getenv('SMTP_HOST') or 'smtp.gmail.com'
port = int(os.getenv('smtp_port') or os.getenv('SMTP_PORT') or '587')
sender = os.getenv('smtp_email') or os.getenv('SMTP_EMAIL', '')
password = os.getenv('smtp_password') or os.getenv('SMTP_PASSWORD', '')

if not sender or not password:
    print('SMTP not configured: set smtp_email and smtp_password in .env')
    raise SystemExit(1)

print(f'SMTP server {host}:{port} as {sender}')
try:
    server = smtplib.SMTP(host, port, timeout=20)
    server.starttls()
    server.login(sender, password)
except Exception as exc:
    print(f'FAILED: {type(exc).__name__}: {exc}')
    print('Hint: for Gmail create a fresh App Password (Google Account -> Security -> 2-Step Verification -> App passwords).')
    raise SystemExit(1)

print('Login OK - SMTP is configured correctly')
if len(sys.argv) > 1:
    recipient = sys.argv[1]
    message = MIMEText('DisasterGuard SMTP test - email notifications are working.', 'plain')
    message['Subject'] = 'DisasterGuard SMTP test'
    message['From'] = sender
    message['To'] = recipient
    server.sendmail(sender, [recipient], message.as_string())
    print(f'Test email sent to {recipient}')
server.quit()
