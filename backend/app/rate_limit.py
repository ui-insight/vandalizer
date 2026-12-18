from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import Request

from app.utils.security import hash_api_token

limiter = Limiter(key_func=get_remote_address)


def mgmt_key_func(request: Request) -> str:
    """Per-key bucket for the management API.

    Prefers the SHA-256 hash of the X-API-Key header so a single noisy
    consumer is throttled by *its key*, not by the (likely shared)
    client IP. Falls back to the remote address for unauthenticated
    requests so they still get rate-limited.
    """
    api_key = request.headers.get("X-API-Key")
    if api_key:
        return f"mgmt:{hash_api_token(api_key)}"
    return f"ip:{get_remote_address(request)}"


def session_key_func(request: Request) -> str:
    """Per-person bucket for a signed-in route.

    The web process sees the proxy's address for everyone (uvicorn is not
    told to trust forwarded headers), so keying by address would put every
    user in one bucket. This keys by the signed-in user named in the session
    cookie, else by a hash of the cookie, else by address.
    """
    token = request.cookies.get("access_token")
    if not token:
        return f"ip:{get_remote_address(request)}"
    try:
        from app.dependencies import get_settings
        from app.utils.security import decode_token

        payload = decode_token(token, get_settings())
    except Exception:
        payload = None
    subject = payload.get("sub") if isinstance(payload, dict) else None
    return f"user:{subject}" if subject else f"session:{hash_api_token(token)}"
