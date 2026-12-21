"""Public contact form endpoint for the landing page."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

router = APIRouter(tags=["Contact"])


class ContactMessage(BaseModel):
    name: str = ""
    email: str = ""
    subject: str = ""
    message: str = ""


@router.post("/api/contact")
async def send_contact(message: ContactMessage):
    name = (message.name or "").strip()[:120]
    email = (message.email or "").strip()[:200]
    subject = (message.subject or "").strip()[:120]
    body = (message.message or "").strip()
    if not name or not body:
        raise HTTPException(status_code=422, detail="Please provide your name and a message.")
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=422, detail="Please provide a valid email address.")
    if len(body) > 5000:
        raise HTTPException(status_code=422, detail="The message is too long (max 5000 characters).")

    try:
        from services.email_service import send_contact_email, smtp_configured
    except ImportError:  # pragma: no cover - package-style import
        from backend.services.email_service import send_contact_email, smtp_configured

    if not smtp_configured():
        raise HTTPException(status_code=503, detail="Email delivery is not configured on the server.")
    sent = await run_in_threadpool(send_contact_email, name, email, subject, body)
    if not sent:
        raise HTTPException(status_code=502, detail="Could not send the message. Please email us directly.")
    return {"success": True, "message": "Message sent. Thank you for reaching out!"}
