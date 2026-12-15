import datetime
from functools import lru_cache
from typing import Callable, Coroutine

from fastapi import Cookie, Depends, Header, HTTPException, Request, status

from app.config import Settings
from app.models.api_key import ApiKey
from app.models.user import User
from app.services import audit_service
from app.utils.security import decode_token, hash_api_token

# All scopes recognized by the /api/mgmt/v1 surface. Endpoints request a
# scope via require_mgmt_scope; keys must hold it (or "*") to authorize.
MGMT_SCOPES: frozenset[str] = frozenset({
    # Read scopes
    "metrics:read",
    "users:read",
    "teams:read",
    "workflows:read",
    "documents:read",
    # Send files with a run or query (multipart). Needed in addition to the
    # run/query scope; files land in the key's "API uploads" folder.
    "documents:upload",
    "activity:read",
    "audit:read",
    "config:read",
    "validation:read",
    # Write scopes (validation setup only — no user/config mutation surface)
    "validation:write",
    # Action scopes — spend tokens / kick off work
    "validation:run",
    "workflows:run",
    "extractions:run",
    "knowledge:query",
})


@lru_cache
def get_settings() -> Settings:
    return Settings()


async def get_current_user(
    access_token: str | None = Cookie(default=None),
    settings: Settings = Depends(get_settings),
) -> User:
    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
        )
    payload = decode_token(access_token, settings)
    if not payload or payload.get("type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
        )
    user = await User.find_one(User.user_id == payload["sub"])
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )
    # Reject tokens minted before a session-invalidating event (password reset,
    # email change, account recovery). Tokens carry the token_version they were
    # issued with; a bump on the User record orphans every older token.
    if payload.get("ver", 0) != (user.token_version or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired"
        )
    # Block locked demo users from all API access. Surface the end-of-trial
    # feedback token so the frontend can route them straight to the renewal
    # screen (mid-session expiry, where login didn't supply the token).
    if user.is_demo_user and user.demo_status == "locked":
        from app.models.demo import DemoApplication

        demo_app = await DemoApplication.find_one(
            DemoApplication.user_id == user.user_id
        )
        feedback_token = demo_app.post_questionnaire_token if demo_app else None
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "DEMO_EXPIRED", "feedback_token": feedback_token},
        )
    return user


def require_mgmt_scope(
    required: str,
) -> Callable[..., Coroutine[None, None, ApiKey]]:
    """Factory: returns a FastAPI dep that authorizes a management API call.

    Verifies the X-API-Key header against an ApiKey record, checks the key
    is not revoked or expired, confirms the key holds the required scope
    (or "*"), updates last_used metadata, and writes an audit log entry.
    """
    if required not in MGMT_SCOPES:
        raise ValueError(f"Unknown mgmt scope: {required}")

    async def _dep(
        request: Request,
        x_api_key: str = Header(..., alias="X-API-Key"),
    ) -> ApiKey:
        key = await ApiKey.find_one(ApiKey.key_hash == hash_api_token(x_api_key))
        if not key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key",
            )
        now = datetime.datetime.now(tz=datetime.timezone.utc)
        if key.revoked_at is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="API key revoked",
            )
        expires = key.expires_at
        if expires is not None:
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=datetime.timezone.utc)
            if expires < now:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="API key expired",
                )
        if required not in key.scopes and "*" not in key.scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"API key missing required scope: {required}",
            )

        ip = request.client.host if request.client else None
        # Only these two fields: a whole-document save would write back this
        # request's copy of every other field (e.g. the upload folder another
        # request set a moment ago, services/mgmt_uploads.py).
        await key.set({ApiKey.last_used_at: now, ApiKey.last_used_ip: ip})

        await audit_service.log_event(
            action=f"mgmt.{required}",
            actor_user_id=str(key.id),
            actor_type="api_key",
            resource_type="mgmt_api",
            resource_id=request.url.path,
            detail={"method": request.method, "key_name": key.name},
            ip_address=ip,
        )
        return key

    return _dep


async def get_api_key_user(
    x_api_key: str = Header(...),
) -> User:
    """Authenticate via x-api-key header (for external API integrations)."""
    import datetime

    from app.utils.security import hash_api_token

    user = await User.find_one(User.api_token_hash == hash_api_token(x_api_key))
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
        )
    # Check token expiry — stored value may be naive (UTC assumed)
    expires = user.api_token_expires_at
    if expires is not None:
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=datetime.timezone.utc)
        if expires < datetime.datetime.now(datetime.timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="API key expired",
            )
    # Block locked demo users from API key access too
    if user.is_demo_user and user.demo_status == "locked":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="DEMO_EXPIRED",
        )
    return user


async def get_current_user_or_api_key(
    access_token: str | None = Cookie(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    settings: Settings = Depends(get_settings),
) -> User:
    """Authenticate a browser session *or* an external API-key integration.

    For endpoints the UI polls with its session cookie and scripts poll with
    ``x-api-key`` (workflow run status, say). The cookie wins when both are
    present so browser behavior is unchanged; the key is only consulted when
    there is no session.
    """
    if access_token:
        return await get_current_user(access_token=access_token, settings=settings)
    if x_api_key:
        return await get_api_key_user(x_api_key)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
    )
