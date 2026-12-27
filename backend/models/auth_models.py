"""
Authentication-related Pydantic models
"""
from typing import Dict, List, Optional

from pydantic import BaseModel


class LoginData(BaseModel):
    email: str
    password: str


class RegisterData(BaseModel):
    name: str
    email: str
    password: str


class ForgotPasswordData(BaseModel):
    email: str


class VerifyPinData(BaseModel):
    email: str
    pin: Optional[str] = None
    # Older frontend builds sent the PIN as "password"; accept it as a fallback.
    password: Optional[str] = None


class ResendPinData(BaseModel):
    email: str


class ResetPasswordData(BaseModel):
    token: str
    password: str


class ChangePasswordData(BaseModel):
    current_password: str
    new_password: str


class Verify2FAData(BaseModel):
    email: str
    code: str


class ChatRequest(BaseModel):
    message: str
    history: Optional[List[Dict]] = None
    city: Optional[str] = None
    session_id: Optional[str] = None
