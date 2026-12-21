"""
Authentication routes including login, register, OAuth, and password reset
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse
import urllib.parse

from models.auth_models import LoginData, RegisterData, ForgotPasswordData
from services.email_service import send_verification_email, send_password_reset_email
from services.oauth_service import (
    get_google_auth_url,
    get_google_user_info,
    get_github_auth_url,
    get_github_user_info,
    GOOGLE_CLIENT_ID,
    GITHUB_CLIENT_ID
)
from database.db_users import (
    create_user,
    verify_user,
    update_user,
    get_user_by_email
)
from utils.security import hash_password, get_client_ip, create_access_token


router = APIRouter(prefix="/api/auth", tags=["Authentication"])

# In-memory storage for verification pins (use Redis or DB in production)
verification_pins = {}


def _oauth_callback_url(request: Request, provider: str) -> str:
    forwarded_host = request.headers.get("x-forwarded-host")
    if forwarded_host:
        host = forwarded_host.split(",")[0].strip()
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
        base_url = f"{proto}://{host}"
    else:
        base_url = str(request.base_url).rstrip("/")
    return f"{base_url}/api/auth/{provider}/callback"


def _error(message: str, status_code: int) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"success": False, "message": message})


@router.post("/login")
async def login(request: Request, data: LoginData):
    client_ip = get_client_ip(request)
    email = (data.email or "").strip()
    user = verify_user(email, data.password)
    if user:
        update_user(email=email, ip_address=client_ip)
        access_token = create_access_token(
            data={"sub": user["email"], "role": user["role"], "name": user["name"]}
        )
        return {
            "success": True, 
            "message": "Login successful", 
            "user": {"email": email, "name": user["name"], "role": user["role"]},
            "token": access_token
        }
    return _error("Invalid credentials", 401)


@router.post("/register")
async def register(request: Request, data: RegisterData):
    client_ip = get_client_ip(request)
    email = (data.email or "").strip()
    if email and data.password:
        verification_pin = str(hash_password(email))[:6]
        verification_pins[email] = verification_pin
        
        send_verification_email(email, data.name, verification_pin)
        create_user(data.name, email, data.password, 'user', '', '', client_ip, 'local', '', '')
        
        return {"success": True, "message": "Registration successful. Please check your email to verify."}
    return _error("Invalid data", 400)


@router.post("/update-location")
async def update_location(data: dict):
    email = data.get("email")
    location = data.get("location")
    if not email or not location:
        return _error("email and location are required", 400)
    try:
        update_user(email=email, location=location)
        return {"success": True, "message": "Location updated"}
    except Exception as exc:
        return _error(str(exc), 400)


@router.post("/verify-pin")
async def verify_pin(data: dict):
    email = data.get('email')
    pin = data.get('pin')
    
    if email and pin and verification_pins.get(email) == pin:
        return {"success": True, "message": "Email verified successfully"}
    return _error("Invalid PIN", 400)


@router.post("/forgot-password")
async def forgot_password(data: ForgotPasswordData):
    reset_pin = str(hash_password(data.email + "reset"))[:6]
    verification_pins[data.email] = reset_pin
    send_password_reset_email(data.email, reset_pin)
    return {"success": True, "message": "Password reset link sent"}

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
        return _error("Google OAuth not configured", 500)
    return {"auth_url": get_google_auth_url(_oauth_callback_url(request, "google"))}


@router.get("/google/callback")
async def google_callback(request: Request, code: str):
    if not code:
        return RedirectResponse(url="/oauth-callback.html?error=no_code")
    
    try:
        client_ip = get_client_ip(request)
        userinfo = get_google_user_info(code, _oauth_callback_url(request, "google"))
        
        email = userinfo.get("email")
        if not email:
            return RedirectResponse(url="/oauth-callback.html?error=no_email_from_google")
        
        name = userinfo.get("name", email.split('@')[0] if email else "Google User")
        picture = userinfo.get("picture", "")
        
        if email:
            existing_user = get_user_by_email(email)
            if existing_user:
                update_user(email=email, ip_address=client_ip)
                role = existing_user["role"]
            else:
                create_user(name, email, None, 'user', '', '', client_ip, 'google', email, picture)
                role = 'user'
        
        access_token = create_access_token(
            data={"sub": email, "role": role, "name": name}
        )
        
        return RedirectResponse(
            url=f"/oauth-callback.html?success=true&email={urllib.parse.quote(email)}&name={urllib.parse.quote(name)}&role={urllib.parse.quote(role)}&token={urllib.parse.quote(access_token)}"
        )
    except Exception as e:
        print("Google OAuth error:", str(e))
        return RedirectResponse(url=f"/oauth-callback.html?error={urllib.parse.quote(str(e))}")


@router.get("/github")
async def github_login(request: Request):
    if not GITHUB_CLIENT_ID:
        return _error("GitHub OAuth not configured", 500)
    return {"auth_url": get_github_auth_url(_oauth_callback_url(request, "github"))}


@router.get("/github/callback")
async def github_callback(request: Request, code: str):
    if not code:
        return RedirectResponse(url="/oauth-callback.html?error=no_code")
    
    try:
        client_ip = get_client_ip(request)
        user_data = get_github_user_info(code, _oauth_callback_url(request, "github"))
        
        email = user_data.get("email")
        if not email:
            return RedirectResponse(url="/oauth-callback.html?error=no_email_from_github")
        
        name = user_data.get("name", email.split('@')[0] if email else "GitHub User")
        picture = user_data.get("picture", "")
        
        if email:
            existing_user = get_user_by_email(email)
            if existing_user:
                update_user(email=email, ip_address=client_ip)
                role = existing_user["role"]
            else:
                create_user(name, email, None, 'user', '', '', client_ip, 'github', str(user_data.get('id')), picture)
                role = 'user'
        
        access_token = create_access_token(
            data={"sub": email, "role": role, "name": name}
        )
        
        return RedirectResponse(
            url=f"/oauth-callback.html?success=true&email={urllib.parse.quote(email)}&name={urllib.parse.quote(name)}&role={urllib.parse.quote(role)}&token={urllib.parse.quote(access_token)}"
        )
    except Exception as e:
        print("GitHub OAuth error:", str(e))
        return RedirectResponse(url=f"/oauth-callback.html?error={urllib.parse.quote(str(e))}")
