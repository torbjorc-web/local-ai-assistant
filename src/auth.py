import hashlib
import math
import os
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

router = APIRouter(prefix="/auth", tags=["Authentication"])

_SESSION_SECONDS = 3600
_LOGIN_WINDOW_SECONDS = 900
_LOGIN_FAILURE_LIMIT = 5
_sessions: dict[str, tuple[str, float]] = {}
_sessions_lock = threading.Lock()
_login_failures: list[float] = []
_login_blocked_until = 0.0
_login_lock = threading.Lock()


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=1024)


def _now() -> float:
    return time.monotonic()


def _session_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _configured_credentials() -> tuple[str, bytes, bytes]:
    username = os.getenv("AUTH_USERNAME")
    encoded = os.getenv("AUTH_PASSWORD_HASH")
    if not username or not encoded:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured.",
        )
    try:
        algorithm, n, r, p, salt_hex, digest_hex = encoded.split(":")
        if (algorithm, n, r, p) != ("scrypt", "16384", "8", "1"):
            raise ValueError("Unsupported password hash")
        salt = bytes.fromhex(salt_hex)
        digest = bytes.fromhex(digest_hex)
        if len(salt) != 16 or len(digest) != 32:
            raise ValueError("Invalid password hash")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured.",
        ) from exc
    return username, salt, digest


@router.post("/login")
def login(credentials: LoginRequest, request: Request, response: Response):
    global _login_blocked_until

    username, salt, expected_digest = _configured_credentials()
    with _login_lock:
        now = _now()
        if now < _login_blocked_until:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts.",
                headers={"Retry-After": str(math.ceil(_login_blocked_until - now))},
            )
        actual_digest = hashlib.scrypt(
            credentials.password.encode("utf-8"),
            salt=salt,
            n=16384,
            r=8,
            p=1,
            dklen=32,
        )
        username_matches = secrets.compare_digest(
            credentials.username.encode("utf-8"),
            username.encode("utf-8"),
        )
        if not (secrets.compare_digest(actual_digest, expected_digest) and username_matches):
            failure_time = _now()
            _login_failures[:] = [
                failure
                for failure in _login_failures
                if failure > failure_time - _LOGIN_WINDOW_SECONDS
            ]
            _login_failures.append(failure_time)
            if len(_login_failures) >= _LOGIN_FAILURE_LIMIT:
                _login_blocked_until = failure_time + _LOGIN_WINDOW_SECONDS
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials.",
            )
        _login_failures.clear()
        _login_blocked_until = 0.0

    token = secrets.token_urlsafe(32)
    now = _now()
    with _sessions_lock:
        expired = [key for key, (_, expiry) in _sessions.items() if expiry <= now]
        for key in expired:
            del _sessions[key]
        _sessions[_session_key(token)] = (username, now + _SESSION_SECONDS)

    response.set_cookie(
        key="session",
        value=token,
        max_age=_SESSION_SECONDS,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
    )
    return {"username": username}


@router.get("/session")
def session(request: Request):
    username, _ = get_authenticated_session(request)
    return {"username": username}


def get_authenticated_session(
    request: Request,
) -> tuple[str, str]:
    token = request.cookies.get("session")
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    key = _session_key(token)
    with _sessions_lock:
        current = _sessions.get(key)
        if current and current[1] <= _now():
            del _sessions[key]
            current = None
    if current is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    return current[0], key


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request):
    token = request.cookies.get("session")
    if token:
        with _sessions_lock:
            _sessions.pop(_session_key(token), None)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        key="session",
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
    )
    return response
