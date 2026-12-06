"""Authentication & advisor identity verification for REST and WebSocket endpoints."""

from __future__ import annotations

import hmac
from dataclasses import dataclass

import jwt
from fastapi import Header, HTTPException, WebSocket

from backend.config.settings import get_settings


@dataclass(frozen=True)
class AdvisorIdentity:
    """Authenticated advisor principal recorded in the AuditLedger."""

    advisor_id: str
    auth_method: str


def _verify_jwt_token(token: str, secret: str) -> AdvisorIdentity:
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail=f"Invalid bearer token: {exc}") from exc

    advisor_id = str(payload.get("sub") or payload.get("advisor_id") or "").strip()
    if not advisor_id:
        raise HTTPException(status_code=401, detail="Token missing advisor 'sub' claim")
    return AdvisorIdentity(advisor_id=advisor_id, auth_method="jwt")


def create_advisor_jwt(advisor_id: str, secret: str | None = None) -> str:
    """Helper to mint an HS256 JWT for an advisor identity."""
    settings = get_settings()
    signing_key = secret or settings.jwt_secret
    return jwt.encode({"sub": advisor_id, "role": "advisor"}, signing_key, algorithm="HS256")


def verify_rest_advisor(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    x_advisor_id: str | None = Header(default=None),
) -> AdvisorIdentity:
    """FastAPI dependency enforcing API key or JWT Bearer authentication."""
    settings = get_settings()

    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        return _verify_jwt_token(token, settings.jwt_secret)

    if x_api_key:
        if hmac.compare_digest(x_api_key, settings.fiduciary_api_key):
            advisor = (x_advisor_id or "").strip() or "advisor-api-key"
            return AdvisorIdentity(advisor_id=advisor, auth_method="api_key")
        raise HTTPException(status_code=401, detail="Invalid X-API-Key")

    raise HTTPException(
        status_code=401,
        detail="Authentication required: provide X-API-Key or Bearer JWT",
    )


def verify_websocket_advisor(websocket: WebSocket) -> AdvisorIdentity | None:
    """Authenticate a WebSocket connection via query params or headers."""
    settings = get_settings()

    token = websocket.query_params.get("token")
    api_key = websocket.query_params.get("api_key")
    advisor_param = websocket.query_params.get("advisor_id")

    auth_header = websocket.headers.get("authorization")
    key_header = websocket.headers.get("x-api-key")
    advisor_header = websocket.headers.get("x-advisor-id")

    if auth_header and auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    if key_header and not api_key:
        api_key = key_header

    if token:
        try:
            return _verify_jwt_token(token, settings.jwt_secret)
        except HTTPException:
            return None

    if api_key and hmac.compare_digest(api_key, settings.fiduciary_api_key):
        advisor = (advisor_param or advisor_header or "").strip() or "advisor-api-key"
        return AdvisorIdentity(advisor_id=advisor, auth_method="api_key")

    return None
