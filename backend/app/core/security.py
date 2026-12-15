from datetime import datetime, timedelta, timezone
import logging
from typing import Any
from urllib.parse import urlsplit

import bcrypt
import jwt
import plivo.utils
from fastapi import Request

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except Exception:
        return False


def create_access_token(subject: str, role: str = "admin") -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_expire_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm="HS256")


def decode_access_token(token: str) -> dict[str, Any] | None:
    settings = get_settings()
    try:
        return jwt.decode(token, settings.jwt_secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def reconstruct_public_url(request: Request) -> str:
    """
    Reconstruct the exact public URL Plivo called, respecting reverse proxies
    (ngrok, cloudflared, nginx) and PUBLIC_BASE_URL configuration.
    """
    settings = get_settings()
    raw_url = str(request.url)
    parsed = urlsplit(raw_url)
    path_and_query = parsed.path + (f"?{parsed.query}" if parsed.query else "")

    fwd_proto = request.headers.get("x-forwarded-proto")
    fwd_host = request.headers.get("x-forwarded-host") or request.headers.get("host")

    if fwd_proto and fwd_host:
        return f"{fwd_proto}://{fwd_host}{path_and_query}"

    if settings.normalized_public_base_url and not settings.normalized_public_base_url.startswith(
        "http://localhost"
    ):
        return f"{settings.normalized_public_base_url}{path_and_query}"

    return raw_url


def verify_plivo_webhook(request: Request, form_params: dict[str, str] | None = None) -> tuple[bool, str]:
    """
    Verify Plivo V3 (preferred) or V2 webhook signature.
    Returns (is_valid, reason).
    """
    settings = get_settings()
    if settings.allow_unsigned_dev_webhooks and not settings.is_production:
        return True, "unsigned_dev_override"

    if not settings.plivo_auth_token:
        return False, "PLIVO_AUTH_TOKEN not configured"

    method = request.method.upper()
    params = form_params if (method == "POST" and form_params is not None) else {}

    sig_v3 = request.headers.get("X-Plivo-Signature-V3") or request.headers.get(
        "X-Plivo-Signature-Ma-V3"
    )
    nonce_v3 = request.headers.get("X-Plivo-Signature-V3-Nonce")

    candidate_urls = [reconstruct_public_url(request), str(request.url)]
    # Deduplicate while preserving order
    unique_urls = list(dict.fromkeys(candidate_urls))

    if sig_v3 and nonce_v3:
        for url in unique_urls:
            try:
                if plivo.utils.validate_v3_signature(
                    method, url, nonce_v3, settings.plivo_auth_token, sig_v3, params
                ):
                    return True, "valid_v3"
            except Exception as exc:
                logger.debug("Plivo V3 validation error for %s: %s", url, exc)
        return False, "invalid_v3_signature"

    sig_v2 = request.headers.get("X-Plivo-Signature-V2")
    nonce_v2 = request.headers.get("X-Plivo-Signature-V2-Nonce")
    if sig_v2 and nonce_v2:
        for url in unique_urls:
            try:
                if plivo.utils.validate_signature(
                    url, nonce_v2, sig_v2, settings.plivo_auth_token
                ):
                    return True, "valid_v2"
            except Exception as exc:
                logger.debug("Plivo V2 validation error for %s: %s", url, exc)
        return False, "invalid_v2_signature"

    return False, "missing_plivo_signature_headers"
