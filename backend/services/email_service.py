"""
Email service for sending verification and password reset emails
"""
import html
import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '..', '.env'))

# Support both documented uppercase keys and the lowercase keys used in .env.
SMTP_EMAIL = os.getenv('SMTP_EMAIL') or os.getenv('smtp_email', '')
SMTP_PASSWORD = os.getenv('SMTP_PASSWORD') or os.getenv('smtp_password', '')
SMTP_HOST = os.getenv('SMTP_HOST') or os.getenv('smtp_host') or 'smtp.gmail.com'
SMTP_PORT = int(os.getenv('SMTP_PORT') or os.getenv('smtp_port') or '587')


def send_email(to_email: str, subject: str, body: str, reply_to: str = "") -> bool:
    """Send HTML email using configured SMTP settings"""
    if not SMTP_EMAIL or not SMTP_PASSWORD:
        print("SMTP credentials not configured")
        return False
    
    try:
        msg = MIMEMultipart()
        msg['From'] = SMTP_EMAIL
        msg['To'] = to_email
        msg['Subject'] = subject
        if reply_to:
            msg['Reply-To'] = reply_to
        msg.attach(MIMEText(body, 'html'))
        
        # local_hostname avoids a ~5s reverse-DNS lookup in socket.getfqdn() on macOS.
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20, local_hostname='localhost')
        server.ehlo()
        if server.has_extn('starttls'):
            server.starttls()
            server.ehlo()
        server.login(SMTP_EMAIL, SMTP_PASSWORD)
        server.sendmail(SMTP_EMAIL, to_email, msg.as_string())
        server.quit()
        return True
    except Exception as e:
        print(f"Email error: {e}")
        return False


def _brand_email_html(preheader: str, content_html: str) -> str:
    """Shared branded HTML shell for account emails."""
    return f"""\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>DisasterGuard</title>
</head>
<body style="margin:0;padding:0;background:#F4F8FD;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;">{preheader}</div>
  <div style="background:#F4F8FD;padding:28px 12px;font-family:'Segoe UI',Arial,sans-serif;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:14px;overflow:hidden;border:1px solid #E3ECF7;">
      <tr>
        <td style="background:#0A4A9C;padding:22px 28px;">
          <span style="color:#ffffff;font-size:22px;font-weight:800;letter-spacing:0.3px;">Disaster<span style="color:#7ED0A0;">Guard</span></span>
          <div style="color:#BFD6F2;font-size:12px;margin-top:4px;">AI-Based Multi-Disaster Risk Prediction &amp; Mapping System</div>
        </td>
      </tr>
      <tr>
        <td style="padding:28px 28px 8px;">
          {content_html}
        </td>
      </tr>
      <tr>
        <td style="padding:18px 28px 24px;">
          <p style="margin:0;color:#7A8CA3;font-size:12px;line-height:1.6;">
            This is an automated message from DisasterGuard. Please do not reply to this email.
          </p>
        </td>
      </tr>
      <tr>
        <td style="padding:16px 28px;background:#F7FAFE;border-top:1px solid #E8EEF7;color:#7A8CA3;font-size:11px;line-height:1.6;">
          DisasterGuard &middot; AI-based multi-disaster risk prediction and mapping for Pakistan
        </td>
      </tr>
    </table>
  </div>
</body>
</html>"""


def send_verification_email(to_email: str, name: str, verification_pin: str) -> bool:
    """Send a branded email verification PIN to a new user."""
    safe_name = html.escape(str(name or "there"))
    safe_pin = html.escape(str(verification_pin))
    content_html = f"""\
<p style="margin:0 0 18px;color:#1C2B3A;font-size:15px;">Hi {safe_name},</p>
<h1 style="margin:0 0 12px;color:#0A4A9C;font-size:22px;font-weight:700;line-height:1.3;">Verify your email address</h1>
<p style="margin:0;color:#33465F;font-size:14px;line-height:1.65;">
  Thank you for creating your DisasterGuard account. Enter the verification code below to confirm your email address and activate your account.
</p>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:24px 0;">
  <tr>
    <td align="center" style="background:#F2F7FD;border:1px solid #D6E6F7;border-radius:12px;padding:22px 12px;">
      <div style="color:#5B7089;font-size:11px;font-weight:700;letter-spacing:1.4px;text-transform:uppercase;margin-bottom:10px;">Your verification code</div>
      <div style="color:#0A4A9C;font-size:36px;font-weight:800;letter-spacing:10px;padding-left:10px;line-height:1.1;font-family:'Courier New',Courier,monospace;">{safe_pin}</div>
    </td>
  </tr>
</table>
<p style="margin:0 0 14px;color:#33465F;font-size:14px;line-height:1.65;">
  This code is valid for <strong style="color:#1C2B3A;">10 minutes</strong>. For your security, never share this code with anyone.
</p>
<p style="margin:0;color:#5B7089;font-size:13px;line-height:1.65;">
  If you did not create a DisasterGuard account, you can safely ignore this email.
</p>"""
    email_body = _brand_email_html(
        "Your DisasterGuard verification code is inside. It expires in 10 minutes.",
        content_html,
    )
    return send_email(to_email, "Your DisasterGuard verification code", email_body)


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
    """Send a single disaster alert notification to one user."""
    if not to_email:
        return False
    severity_label = str(severity or "moderate").capitalize()
    type_label = str(alert_type or "alert").capitalize()
    where = f" for {location}" if location else " for Pakistan"
    intro = f"A new {type_label.lower()} alert was issued{where}:"
    return send_email(
        to_email,
        f"[{severity_label}] DisasterGuard {type_label} Alert",
        _alert_email_html(
            name,
            [{"type": alert_type, "message": message, "severity": severity, "location": location}],
            intro,
        ),
    )


def send_test_email(to_email: str, name: str) -> bool:
    """Send a test message so a user can confirm SMTP delivery works."""
    email_body = f"""
    <h2>SMTP test - DisasterGuard</h2>
    <p>Hi {name or 'there'},</p>
    <p>This is a test email. If you can read it, email notifications are working for your account.</p>
    <p>Best regards,<br>DisasterGuard Team</p>
    """
    return send_email(to_email, "DisasterGuard email test", email_body)


def _frontend_base_url() -> str:
    return (os.getenv('FRONTEND_BASE_URL') or 'http://localhost:5000').rstrip('/')


def _alert_email_html(name: str, alerts: list, intro: str) -> str:
    """Shared branded HTML shell for alert notification emails."""
    colors = {"extreme": "#D98282", "high": "#E69A70", "moderate": "#E9BD69", "low": "#72B995"}
    rows = []
    for alert in alerts:
        severity = str(alert.get("severity") or "moderate").lower()
        color = colors.get(severity, "#0F6BC0")
        location = alert.get("location") or ""
        rows.append(
            '<tr>'
            '<td style="padding:12px 16px;border-bottom:1px solid #E8EEF7;vertical-align:top;white-space:nowrap;">'
            f'<span style="display:inline-block;padding:2px 8px;border-radius:999px;'
            f'background:{color}33;color:#33465F;font-size:11px;font-weight:700;letter-spacing:0.4px;">'
            f'{severity.upper()}</span>'
            '</td>'
            '<td style="padding:12px 16px;border-bottom:1px solid #E8EEF7;">'
            f'<strong style="color:#0A4A9C;font-size:14px;">{str(alert.get("type") or "alert").capitalize()}</strong><br>'
            f'<span style="color:#33465F;font-size:14px;line-height:1.45;">{alert.get("message") or ""}</span>'
            + (f'<br><span style="color:#7A8CA3;font-size:12px;">{location}</span>' if location else '')
            + '</td></tr>'
        )
    alerts_url = _frontend_base_url() + '/pages/alerts.html'
    return f"""\
<div style="background:#F4F8FD;padding:24px 12px;font-family:'Segoe UI',Arial,sans-serif;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:14px;overflow:hidden;border:1px solid #E3ECF7;">
    <tr>
      <td style="background:#0A4A9C;padding:20px 24px;">
        <span style="color:#ffffff;font-size:20px;font-weight:800;letter-spacing:0.3px;">Disaster<span style="color:#7ED0A0;">Guard</span></span>
        <div style="color:#BFD6F2;font-size:12px;margin-top:4px;">Pakistan Disaster Risk Alerts</div>
      </td>
    </tr>
    <tr>
      <td style="padding:24px 24px 8px;">
        <p style="margin:0 0 8px;color:#1C2B3A;font-size:16px;">Hi {name or 'there'},</p>
        <p style="margin:0 0 16px;color:#33465F;font-size:14px;line-height:1.5;">{intro}</p>
      </td>
    </tr>
    <tr>
      <td style="padding:0 24px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #E8EEF7;border-radius:10px;overflow:hidden;">
          {''.join(rows)}
        </table>
      </td>
    </tr>
    <tr>
      <td style="padding:20px 24px 24px;">
        <a href="{alerts_url}" style="display:inline-block;background:#0A4A9C;color:#ffffff;text-decoration:none;padding:10px 18px;border-radius:8px;font-size:14px;font-weight:600;">View alerts in DisasterGuard</a>
      </td>
    </tr>
    <tr>
      <td style="padding:16px 24px;background:#F7FAFE;border-top:1px solid #E8EEF7;color:#7A8CA3;font-size:11px;line-height:1.5;">
        You receive this email because you have a DisasterGuard account. Notification preferences can be managed on the Settings page.<br>
        DisasterGuard &middot; AI-based multi-disaster risk prediction for Pakistan
      </td>
    </tr>
  </table>
</div>"""


def send_alert_digest_email(to_email: str, name: str, alerts: list) -> bool:
    """Send one professional digest email listing several new risk alerts."""
    if not to_email or not alerts:
        return False
    intro = f"{len(alerts)} new risk alert(s) were detected in Pakistan from live data:"
    return send_email(
        to_email,
        f"DisasterGuard: {len(alerts)} new risk alert(s) in Pakistan",
        _alert_email_html(name, alerts, intro),
    )


def send_contact_email(name: str, from_email: str, subject: str, message: str) -> bool:
    """Send a landing-page contact form message to the project address."""
    recipient = os.getenv('CONTACT_EMAIL') or SMTP_EMAIL
    if not recipient:
        return False
    safe_subject = str(subject or 'Contact form').strip()[:120]
    body = f"""
    <h2>New contact message</h2>
    <p><strong>From:</strong> {name or 'Unknown'} &lt;{from_email}&gt;</p>
    <p><strong>Subject:</strong> {safe_subject}</p>
    <p style="white-space: pre-wrap; border-left: 3px solid #0F6BC0; padding-left: 12px; color: #33465F;">{message}</p>
    <p style="color: #7A8CA3; font-size: 12px;">Sent from the DisasterGuard landing page.</p>
    """
    return send_email(recipient, f"[Contact] {safe_subject}", body, reply_to=from_email)


def smtp_configured() -> bool:
    """Whether SMTP credentials are present in the environment."""
    return bool(SMTP_EMAIL and SMTP_PASSWORD)
