"""
Email service for sending verification and password reset emails
"""
import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '..', '.env'))

SMTP_EMAIL = os.getenv('SMTP_EMAIL', '')
SMTP_PASSWORD = os.getenv('SMTP_PASSWORD', '')
SMTP_HOST = os.getenv('SMTP_HOST', 'smtp.gmail.com')
SMTP_PORT = int(os.getenv('SMTP_PORT', '587'))


def send_email(to_email: str, subject: str, body: str) -> bool:
    """Send HTML email using configured SMTP settings"""
    if not SMTP_EMAIL or not SMTP_PASSWORD:
        print("SMTP credentials not configured")
        return False
    
    try:
        msg = MIMEMultipart()
        msg['From'] = SMTP_EMAIL
        msg['To'] = to_email
        msg['Subject'] = subject
        msg.attach(MIMEText(body, 'html'))
        
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT)
        server.starttls()
        server.login(SMTP_EMAIL, SMTP_PASSWORD)
        server.sendmail(SMTP_EMAIL, to_email, msg.as_string())
        server.quit()
        return True
    except Exception as e:
        print(f"Email error: {e}")
        return False


def send_verification_email(to_email: str, name: str, verification_pin: str) -> bool:
    """Send email verification pin to new user"""
    email_body = f"""
    <h2>Welcome to DisasterGuard!</h2>
    <p>Hi {name},</p>
    <p>Thank you for registering. Please verify your email with this PIN:</p>
    <h1 style="font-size: 36px; color: #00d4ff;">{verification_pin}</h1>
    <p>This PIN will expire in 24 hours.</p>
    <p>Best regards,<br>DisasterGuard Team</p>
    """
    
    return send_email(to_email, "Verify your email - DisasterGuard", email_body)


def send_password_reset_email(to_email: str, reset_link: str) -> bool:
    """Send password reset link to user"""
    email_body = f"""
    <h2>Password Reset Request</h2>
    <p>Hi there,</p>
    <p>We received a request to reset your password. Click the button below to set a new password:</p>
    <p style="margin: 24px 0;">
      <a href="{reset_link}" style="background:#0F6BC0;color:#ffffff;padding:12px 20px;border-radius:8px;text-decoration:none;display:inline-block;">
        Reset Password
      </a>
    </p>
    <p>If the button doesn't work, copy this link into your browser:</p>
    <p><a href="{reset_link}">{reset_link}</a></p>
    <p>This link will expire in 30 minutes. If you didn't request this, please ignore this email.</p>
    <p>Best regards,<br>DisasterGuard Team</p>
    """

    return send_email(to_email, "Reset your password - DisasterGuard", email_body)


def send_2fa_email(to_email: str, code: str) -> bool:
    """Send the one-time code used when 2FA is enabled."""
    email_body = f"""
    <h2>DisasterGuard Verification Code</h2>
    <p>Use this one-time code to finish signing in:</p>
    <h1 style="font-size: 36px; color: #00d4ff;">{code}</h1>
    <p>This code expires in 10 minutes. If you did not try to sign in, ignore this email.</p>
    <p>Best regards,<br>DisasterGuard Team</p>
    """
    return send_email(to_email, "Your sign-in code - DisasterGuard", email_body)


def send_alert_email(
    to_email: str,
    name: str,
    alert_type: str,
    message: str,
    severity: str = "moderate",
    location: str = "",
) -> bool:
    """Send a disaster alert notification to one user."""
    if not to_email:
        return False
    severity_label = str(severity or "moderate").capitalize()
    type_label = str(alert_type or "alert").capitalize()
    where = f" for <strong>{location}</strong>" if location else ""
    email_body = f"""
    <h2>DisasterGuard Alert</h2>
    <p>Hi {name or 'there'},</p>
    <p>A new <strong>{type_label}</strong> alert has been issued{where}:</p>
    <p style="font-size: 18px; color: #0F6BC0;"><strong>{message}</strong></p>
    <p>Severity: <strong>{severity_label}</strong></p>
    <p>Open DisasterGuard for live details and safety guidance.</p>
    <p>Best regards,<br>DisasterGuard Team</p>
    """
    return send_email(to_email, f"[{severity_label}] DisasterGuard {type_label} Alert", email_body)


def send_test_email(to_email: str, name: str) -> bool:
    """Send a test message so a user can confirm SMTP delivery works."""
    email_body = f"""
    <h2>SMTP test - DisasterGuard</h2>
    <p>Hi {name or 'there'},</p>
    <p>This is a test email. If you can read it, email notifications are working for your account.</p>
    <p>Best regards,<br>DisasterGuard Team</p>
    """
    return send_email(to_email, "DisasterGuard email test", email_body)


def send_alert_digest_email(to_email: str, name: str, alerts: list) -> bool:
    """Send one digest email listing several new risk alerts."""
    if not to_email or not alerts:
        return False
    colors = {"extreme": "#D98282", "high": "#E69A70", "moderate": "#E9BD69", "low": "#72B995"}
    rows = []
    for alert in alerts:
        severity = str(alert.get("severity") or "moderate").lower()
        color = colors.get(severity, "#0F6BC0")
        location = alert.get("location") or ""
        rows.append(
            f'<li style="margin-bottom: 10px;">'
            f'<span style="color:{color}; font-weight:700;">[{severity.upper()}]</span> '
            f'<strong>{alert.get("type", "alert").capitalize()}</strong> - {alert.get("message", "")}'
            + (f' <span style="color:#5E7691;">({location})</span>' if location else '')
            + '</li>'
        )
    email_body = f"""
    <h2>DisasterGuard risk alerts</h2>
    <p>Hi {name or 'there'},</p>
    <p>{len(alerts)} new risk alert(s) were detected from live data:</p>
    <ul>{''.join(rows)}</ul>
    <p>Open DisasterGuard for details, maps and safety guidance.</p>
    <p>Best regards,<br>DisasterGuard Team</p>
    """
    return send_email(to_email, f"DisasterGuard: {len(alerts)} new risk alert(s)", email_body)


def smtp_configured() -> bool:
    """Whether SMTP credentials are present in the environment."""
    return bool(SMTP_EMAIL and SMTP_PASSWORD)
