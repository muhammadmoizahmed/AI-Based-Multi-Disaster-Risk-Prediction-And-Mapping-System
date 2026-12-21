"""
Authentication routes including login, register, OAuth, and password reset
"""
import logging
import os
import urllib.parse
from typing import Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse

from database.db_auth import (
    consume_2fa_code,
    consume_oauth_state,
    consume_reset_token,
    consume_verification_pin,
    issue_2fa_code,
    issue_oauth_state,
    issue_reset_token,
    issue_verification_pin,
)
from database.db_users import (
    create_user,
    get_user_by_email,
    update_user,
    verify_user,
)
from models.auth_models import (
    ChangePasswordData,
    ForgotPasswordData,
    LoginData,
    RegisterData,
    ResendPinData,
    ResetPasswordData,
    Verify2FAData,
    VerifyPinData,
)
from services.email_service import (
    send_2fa_email,
    send_password_reset_email,
    send_verification_email,
)
from services.oauth_service import (
    GITHUB_CLIENT_ID,
    GOOGLE_CLIENT_ID,
    get_github_auth_url,
    get_github_user_info,
    get_google_auth_url,
    get_google_user_info,
)
from utils.dependencies import get_current_user
from utils.security import create_access_token, get_client_ip, verify_token

logger = logging.getLogger("disasterguard.auth")
router = APIRouter(prefix="/api/auth", tags=["Authentication"])

DEFAULT_FRONTEND_BASE_URL = (os.getenv("FRONTEND_BASE_URL") or "http://localhost:5000").rstrip("/")


def _frontend_base_url(request: Request) -> str:
    forwarded_host = request.headers.get("x-forwarded-host")
    if forwarded_host:
        host = forwarded_host.split(",")[0].strip()
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
        return f"{proto}://{host}"
    # Behind a proxy the app may be on an internal address; prefer the configured public URL.
    return DEFAULT_FRONTEND_BASE_URL or str(request.base_url).rstrip("/")


def _oauth_callback_url(request: Request, provider: str) -> str:
    return f"{_frontend_base_url(request)}/api/auth/{provider}/callback"


def _auth_error(message: str, status_code: int = 400):
    return JSONResponse(status_code=status_code, content={"success": False, "message": message})


def _set_auth_cookie(response, token: str, request: Request):
    """Keep the JWT out of redirect URLs by delivering it as an HttpOnly cookie."""
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip().lower()
    response.set_cookie(
        key="dg_token",
        value=token,
        httponly=True,
        secure=proto == "https",
        samesite="lax",
        max_age=60 * 60 * 24,
        path="/",
    )
    return response


@router.get("/session")
async def get_session(request: Request):
    """Exchange the HttpOnly OAuth session cookie for the app session data."""
    token = request.cookies.get("dg_token")
    payload = verify_token(token) if token else None
    if not payload:
        return _auth_error("No active session", 401)
    email = payload.get("sub")
    user = get_user_by_email(email) if email else None
    if not user:
        return _auth_error("No active session", 401)
    return {
        "success": True,
        "token": token,
        "user": {"email": user["email"], "name": user["name"], "role": user["role"]},
    }


def _password_strength_error(password: str) -> Optional[str]:
    if len(password) < 8:
        return "Password must be at least 8 characters long"
    if not any(ch.isupper() for ch in password):
        return "Password must include at least one uppercase letter"
    if not any(ch.isdigit() for ch in password):
        return "Password must include at least one number"
    if not any(not ch.isalnum() for ch in password):
        return "Password must include at least one special character"
    return None


def _token_response(user: dict) -> dict:
    """Build the standard login response after all auth checks pass."""
    access_token = create_access_token(
        data={"sub": user["email"], "role": user["role"], "name": user["name"]}
    )
    return {
        "success": True,
        "message": "Login successful",
        "user": {"email": user["email"], "name": user["name"], "role": user["role"]},
        "token": access_token,
    }


@router.post("/login")
async def login(request: Request, data: LoginData):
    client_ip = get_client_ip(request)
    email = (data.email or "").strip().lower()
    existing = get_user_by_email(email)
    if existing and not existing.get("password"):
        return _auth_error("This account uses Google/GitHub sign-in. Please continue with that provider.", 400)
    if existing and str(existing.get("status") or "active").lower() == "pending":
        return _auth_error("Please verify your email before signing in.", 403)

    user = verify_user(email, data.password)
    if not user:
        return _auth_error("Invalid email or password", 401)

    update_user(email=email, ip_address=client_ip)
    if bool(user.get("two_factor_enabled")):
        code = issue_2fa_code(email)
        if not send_2fa_email(email, code):
            return _auth_error("Could not send your sign-in code. Please try again.", 500)
        return {
            "success": True,
            "two_factor_required": True,
            "message": "A one-time sign-in code was sent to your email.",
        }
    return _token_response(user)


@router.post("/verify-2fa")
async def verify_2fa(data: Verify2FAData):
    """Complete a password login when the account has 2FA enabled."""
    email = (data.email or "").strip().lower()
    if not consume_2fa_code(email, data.code):
        return _auth_error("Invalid or expired verification code", 400)
    user = get_user_by_email(email)
    if not user or str(user.get("status") or "active").lower() != "active":
        return _auth_error("This account is no longer active", 403)
    return _token_response(user)


@router.post("/register")
async def register(request: Request, data: RegisterData):
    client_ip = get_client_ip(request)
    if not data.email or not data.password or not data.name:
        return _auth_error("Name, email and password are required", 400)

    strength_error = _password_strength_error(data.password)
    if strength_error:
        return _auth_error(strength_error, 400)

    existing = get_user_by_email(data.email)
    if existing and str(existing.get("status") or "active").lower() != "pending":
        return _auth_error("An account with this email already exists.", 409)

    # New users start as pending and are activated only after PIN verification.
    created = create_user(
        name=data.name,
        email=data.email,
        password=data.password,
        role="user",
        ip_address=client_ip,
        provider="local",
        status="pending",
    )
    if not created:
        return _auth_error("Could not create your account right now. Please try again.", 500)

    pin = issue_verification_pin(data.email)
    email_sent = send_verification_email(data.email, data.name, pin)
    if not email_sent:
        logger.warning("Verification email could not be sent for %s", data.email)
        return {
            "success": True,
            "message": "Account created, but the verification email could not be sent. Use 'Resend PIN' on the verification page.",
            "email_sent": False,
        }

    return {
        "success": True,
        "message": "Registration successful. Please check your email for the verification PIN.",
        "email_sent": True,
    }


@router.post("/update-location")
async def update_location(data: dict, current_user: dict = Depends(get_current_user)):
    """Update the signed-in user's default location (never another user's)."""
    location = data.get("location")
    if not location:
        return _auth_error("location is required", 400)
    try:
        update_user(email=current_user["email"], location=location)
        return {"success": True, "message": "Location updated"}
    except Exception as exc:
        logger.exception("Failed to update location")
        return _auth_error(str(exc), 400)


@router.post("/verify-pin")
async def verify_pin(data: VerifyPinData):
    email = data.email
    pin = data.pin or data.password  # backward compat with older frontend payload
    if not email or not pin:
        return _auth_error("Email and PIN are required", 400)

    if not consume_verification_pin(email, pin):
        return _auth_error("Invalid or expired PIN", 400)

    update_user(email=email, status="active")
    return {"success": True, "message": "Email verified successfully"}


@router.post("/resend-pin")
async def resend_pin(data: ResendPinData):
    email = data.email
    if not email:
        return _auth_error("Email is required", 400)

    user = get_user_by_email(email)
    # Do not reveal whether the email exists.
    if not user:
        return {"success": True, "message": "If that account exists, a new PIN was sent."}
    if str(user.get("status") or "active").lower() != "pending":
        return _auth_error("This account is already verified. Please sign in.", 400)

    pin = issue_verification_pin(email)
    email_sent = send_verification_email(email, user.get("name") or "User", pin)
    if not email_sent:
        return _auth_error("Could not send verification email right now. Please try again.", 500)
    return {"success": True, "message": "A new PIN was sent to your email."}


@router.post("/forgot-password")
async def forgot_password(request: Request, data: ForgotPasswordData):
    email = data.email
    user = get_user_by_email(email)
    # Always respond the same way to avoid account enumeration.
    if user and user.get("password"):
        token = issue_reset_token(email)
        reset_link = f"{_frontend_base_url(request)}/forgot-password.html?token={urllib.parse.quote(token)}"
        email_sent = send_password_reset_email(email, reset_link)
        if not email_sent:
            logger.warning("Password reset email could not be sent for %s", email)
    return {"success": True, "message": "If that email is registered, a password reset link has been sent."}


@router.post("/reset-password")
async def reset_password(data: ResetPasswordData):
    strength_error = _password_strength_error(data.password)
    if strength_error:
        return _auth_error(strength_error, 400)

    email = consume_reset_token(data.token)
    if not email:
        return _auth_error("Invalid or expired reset link. Please request a new one.", 400)

    updated = update_user(email=email, password=data.password, status="active")
    if not updated:
        return _auth_error("Could not reset password. Please try again.", 500)
    return {"success": True, "message": "Password reset successfully. You can now sign in."}

@router.post("/resend-pin")
async def resend_pin(data: dict):
    email = (data.get("email") or "").strip()
    if not email:
        return _error("Email is required", 400)
    verification_pin = str(hash_password(email))[:6]
    verification_pins[email] = verification_pin
    try:
        send_verification_email(email, email.split('@')[0], verification_pin)
    except Exception:
        pass
    return {"success": True, "message": "Verification code resent"}


@router.get("/google")
async def google_login(request: Request):
    if not GOOGLE_CLIENT_ID:
        return _auth_error("Google OAuth not configured", 500)
    state = issue_oauth_state()
    return {"auth_url": get_google_auth_url(_oauth_callback_url(request, "google"), state=state)}


@router.get("/google/callback")
async def google_callback(request: Request, code: str, state: Optional[str] = None):
    if not code:
        return RedirectResponse(url="/oauth-callback.html?error=no_code")
    if not state or not consume_oauth_state(state):
        return RedirectResponse(url="/oauth-callback.html?error=invalid_state")

    try:
        client_ip = get_client_ip(request)
        userinfo = get_google_user_info(code, _oauth_callback_url(request, "google"))

        email = userinfo.get("email")
        if not email:
            return RedirectResponse(url="/oauth-callback.html?error=no_email_from_google")

        name = userinfo.get("name", email.split("@")[0] if email else "Google User")
        picture = userinfo.get("picture", "")

        existing_user = get_user_by_email(email)
        if existing_user:
            update_user(email=email, ip_address=client_ip)
            role = existing_user["role"]
        else:
            create_user(name, email, None, "user", "", "", client_ip, "google", email, picture)
            role = "user"

        access_token = create_access_token(
            data={"sub": email, "role": role, "name": name}
        )

        redirect = RedirectResponse(url="/oauth-callback.html?success=true&provider=google")
        return _set_auth_cookie(redirect, access_token, request)
    except Exception as e:
        logger.exception("Google OAuth error")
        return RedirectResponse(url=f"/oauth-callback.html?error={urllib.parse.quote(str(e))}")


@router.get("/github")
async def github_login(request: Request):
    if not GITHUB_CLIENT_ID:
        return _auth_error("GitHub OAuth not configured", 500)
    state = issue_oauth_state()
    return {"auth_url": get_github_auth_url(_oauth_callback_url(request, "github"), state=state)}


@router.get("/github/callback")
async def github_callback(request: Request, code: str, state: Optional[str] = None):
    if not code:
        return RedirectResponse(url="/oauth-callback.html?error=no_code")
    if not state or not consume_oauth_state(state):
        return RedirectResponse(url="/oauth-callback.html?error=invalid_state")

    try:
        client_ip = get_client_ip(request)
        user_data = get_github_user_info(code, _oauth_callback_url(request, "github"))

        email = user_data.get("email")
        if not email:
            return RedirectResponse(url="/oauth-callback.html?error=no_email_from_github")

        name = user_data.get("name", email.split("@")[0] if email else "GitHub User")
        picture = user_data.get("picture", "")

        existing_user = get_user_by_email(email)
        if existing_user:
            update_user(email=email, ip_address=client_ip)
            role = existing_user["role"]
        else:
            create_user(name, email, None, "user", "", "", client_ip, "github", str(user_data.get("id")), picture)
            role = "user"

        access_token = create_access_token(
            data={"sub": email, "role": role, "name": name}
        )

        redirect = RedirectResponse(url="/oauth-callback.html?success=true&provider=github")
        return _set_auth_cookie(redirect, access_token, request)
    except Exception as e:
        logger.exception("GitHub OAuth error")
        return RedirectResponse(url=f"/oauth-callback.html?error={urllib.parse.quote(str(e))}")
