import datetime
import secrets
import urllib.parse
import logging

import httpx
import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, Cookie, status
from fastapi.responses import RedirectResponse

from app.config import Settings
from app.dependencies import get_current_user, get_settings
from app.rate_limit import limiter
from app.models.system_config import SystemConfig
from app.utils.encryption import decrypt_value
from app.models.user import User
from app.schemas.auth import DeleteAccountRequest, ForgotPasswordRequest, LoginRequest, RegisterRequest, ResetPasswordRequest, UpdateProfileRequest, UserResponse
from app.services import auth_service, audit_service
from app.utils.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    verify_password,
)

logger = logging.getLogger(__name__)

router = APIRouter()


def _set_tokens(response: Response, user: User, settings: Settings) -> None:
    token_version = user.token_version or 0
    access = create_access_token(user.user_id, settings, token_version)
    refresh = create_refresh_token(user.user_id, settings, token_version)
    response.set_cookie(
        "access_token",
        access,
        httponly=True,
        samesite="lax",
        secure=settings.use_secure_cookies,
        path="/",
        max_age=settings.jwt_access_expire_minutes * 60,
    )
    response.set_cookie(
        "refresh_token",
        refresh,
        httponly=True,
        samesite="lax",
        secure=settings.use_secure_cookies,
        path="/",
        max_age=settings.jwt_refresh_expire_days * 86400,
    )


async def _user_response(user: User) -> UserResponse:
    current_team_uuid = None
    if user.current_team:
        from app.models.team import Team

        team = await Team.get(user.current_team)
        if team:
            current_team_uuid = team.uuid

    # Resolve support agent status from system config
    from app.services import support_service
    is_support_agent = await support_service.is_support_user(user)

    return UserResponse(
        id=str(user.id),
        user_id=user.user_id,
        email=user.email,
        name=user.name,
        is_admin=user.is_admin,
        is_staff=user.is_staff,
        is_examiner=user.is_examiner,
        is_support_agent=is_support_agent,
        is_demo_user=user.is_demo_user,
        current_team=str(user.current_team) if user.current_team else None,
        current_team_uuid=current_team_uuid,
        sso_provider=user.sso_provider,
    )


_LOGIN_ERROR_MESSAGES = {
    auth_service.AUTH_REASON_UNKNOWN_USER: (
        "We couldn't find an account for that email. Double-check the "
        "spelling, or create a new account if you don't have one yet."
    ),
    auth_service.AUTH_REASON_SSO_ONLY: (
        "This account signs in with single sign-on. Use the SSO button on "
        "the sign-in page, or click \"Forgot password\" to set a password."
    ),
    auth_service.AUTH_REASON_WRONG_PASSWORD: (
        "That password is incorrect. Try again, or click \"Forgot "
        "password\" to reset it."
    ),
    auth_service.AUTH_REASON_TRIAL_EXPIRED: (
        "Your free trial has ended, so this account is locked. Look for "
        "the trial-feedback email we sent you, or get in touch with your "
        "Vandalizer contact if you'd like to extend access."
    ),
}


@router.post("/login", response_model=None)
@limiter.limit("5/minute")
async def login(
    request: Request,
    body: LoginRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> dict:
    user, reason = await auth_service.authenticate_with_reason(
        body.user_id, body.password
    )
    # A locked trial returns the user with a trial-expired reason. Don't issue a
    # session token (they're locked); instead return a success-shaped payload so
    # the SPA routes them to the trial-end screen rather than showing a 401 that
    # reads as "it won't let me in".
    if user and reason == auth_service.AUTH_REASON_TRIAL_EXPIRED:
        from app.models.demo import DemoApplication

        demo_app = await DemoApplication.find_one(
            DemoApplication.user_id == user.user_id
        )
        return {
            "demo_expired": True,
            "demo_uuid": demo_app.uuid if demo_app else None,
            "demo_feedback_token": (
                demo_app.post_questionnaire_token if demo_app else None
            ),
        }
    if not user:
        message = _LOGIN_ERROR_MESSAGES.get(
            reason or "", "We couldn't sign you in. Please try again."
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=message,
        )
    _set_tokens(response, user, settings)
    await audit_service.log_event(
        action="user.login",
        actor_user_id=user.user_id,
        resource_type="user",
        resource_id=user.user_id,
        ip_address=request.client.host if request.client else None,
    )
    user_resp = await _user_response(user)
    result = user_resp.model_dump()

    return result


@router.post("/register", response_model=None)
@limiter.limit("3/minute")
async def register(
    request: Request,
    body: RegisterRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> UserResponse:
    try:
        user = await auth_service.register(
            body.user_id or body.email, body.email, body.password, body.name
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration failed. Please check your details and try again.",
        )

    if settings.enable_trial_system:
        from app.services import demo_service

        # Mints an *active* DemoApplication alongside the User flags, so the
        # expiry sweep, warning emails, and trial-end renewal cover
        # self-registered users exactly like waitlist activations.
        await demo_service.begin_self_serve_trial(user, settings)

    # Capture role cohort + enroll new users in the agentic-chat drip.
    _ALLOWED_ROLES = {"research_admin", "pi", "sponsored_programs", "compliance", "it", "other"}
    if body.role_segment and body.role_segment in _ALLOWED_ROLES:
        user.role_segment = body.role_segment
    from app.services.engagement_service import start_agentic_chat_drip
    start_agentic_chat_drip(user)
    await user.save()

    # If the user was signing up to accept a team invite, auto-accept it.
    # Only accepts when the registered email matches the invite's recipient
    # email — otherwise silently ignore and let them accept manually later.
    if body.invite_token:
        from app.services import team_service

        invite = await team_service.get_invite_info(body.invite_token)
        if (
            invite
            and not invite["expired"]
            and invite["email"].strip().lower() == body.email.strip().lower()
        ):
            try:
                await team_service.accept_invite(body.invite_token, user)
            except ValueError:
                logger.warning(
                    "Auto-accept of invite %s failed for new user %s",
                    body.invite_token[:8],
                    user.user_id,
                )

    # Public join link — no email match required.
    if body.join_link_token:
        from app.services import team_service

        try:
            await team_service.accept_join_link(body.join_link_token, user)
        except ValueError:
            logger.warning(
                "Auto-accept of join link %s failed for new user %s",
                body.join_link_token[:8],
                user.user_id,
            )

    _set_tokens(response, user, settings)
    return await _user_response(user)


@router.post("/forgot-password", response_model=None)
@limiter.limit("3/minute")
async def forgot_password(
    request: Request,
    body: ForgotPasswordRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Send a password reset (or set-password, for SSO-only users) email.

    Always returns success to avoid email enumeration. SSO-only users have
    `password_hash=None`; we still send them a link, but with copy explaining
    they're setting a password for the first time.
    """
    email = body.email.strip().lower()
    user = await User.find_one(User.email == email)
    if not user:
        user = await User.find_one(User.user_id == email)
    if not user:
        logger.info("Password reset: no matching user for %s", email)
        return {"ok": True}

    # A locked trial can't be recovered with a password — login rejects locked
    # accounts regardless of the password. Sending a reset link is a dead end, so
    # steer them to the top-up screen instead. (Only clock-era accounts are ever
    # "locked"; token-metered trials go "exhausted", which stays signed-in.)
    if user.is_demo_user and user.demo_status == "locked":
        from app.models.demo import DemoApplication
        from app.services.email_service import send_email, trial_exhausted_email

        demo_app = await DemoApplication.find_one(
            DemoApplication.user_id == user.user_id
        )
        if demo_app:
            if not demo_app.post_questionnaire_token:
                demo_app.post_questionnaire_token = secrets.token_urlsafe(16)
                await demo_app.save()
            trial_end_url = (
                f"{settings.frontend_url}/demo/trial-end"
                f"?token={demo_app.post_questionnaire_token}"
            )
            subject, html = trial_exhausted_email(
                user.name or user.user_id, trial_end_url
            )
            await send_email(
                user.email or email, subject, html, settings,
                email_type="trial_exhausted",
            )
        logger.info("Password reset: routed locked trial %s to renewal", user.user_id)
        return {"ok": True}

    # Generate token, store in Redis with 1-hour TTL
    token = secrets.token_urlsafe(32)
    r = aioredis.from_url(f"redis://{settings.redis_host}:6379")
    try:
        await r.set(f"pw_reset:{token}", user.user_id, ex=3600)
    finally:
        await r.aclose()

    from app.services.email_service import send_email, password_reset_email, password_set_email

    reset_url = f"{settings.frontend_url}/reset-password?token={token}"
    is_sso_only = not user.password_hash
    if is_sso_only:
        subject, html = password_set_email(user.name or user.user_id, reset_url)
        email_type = "password_set"
    else:
        subject, html = password_reset_email(user.name or user.user_id, reset_url)
        email_type = "password_reset"
    sent = await send_email(user.email or email, subject, html, settings, email_type=email_type)
    logger.info(
        "Password %s: user=%s, email=%s, sent=%s",
        "set" if is_sso_only else "reset",
        user.user_id,
        user.email,
        sent,
    )

    return {"ok": True}


@router.post("/reset-password", response_model=None)
@limiter.limit("5/minute")
async def reset_password(
    request: Request,
    body: ResetPasswordRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Reset password using a token from the forgot-password email."""
    from app.utils.security import hash_password

    r = aioredis.from_url(f"redis://{settings.redis_host}:6379")
    try:
        user_id = await r.get(f"pw_reset:{body.token}")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired reset link. Please request a new one.",
            )
        # Consume the token (one-time use)
        await r.delete(f"pw_reset:{body.token}")
    finally:
        await r.aclose()

    user_id_str = user_id.decode() if isinstance(user_id, bytes) else user_id
    user = await User.find_one(User.user_id == user_id_str)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User not found.",
        )

    # The reset link came from their inbox, so this proves the address too.
    user.email_verified = True
    user.password_hash = hash_password(body.password)
    # Invalidate every outstanding session: a reset is the recovery path after a
    # suspected compromise, so any access/refresh token minted earlier (including
    # a stolen one) must stop working.
    user.token_version = (user.token_version or 0) + 1
    await user.save()

    await audit_service.log_event(
        action="user.password_reset",
        actor_user_id=user.user_id,
        resource_type="user",
        resource_id=user.user_id,
    )

    return {"ok": True}


@router.get("/magic-login", response_model=None)
async def magic_login(
    token: str = Query(...),
    settings: Settings = Depends(get_settings),
) -> RedirectResponse:
    """Consume a one-time magic login token and redirect to the app."""
    r = aioredis.from_url(f"redis://{settings.redis_host}:6379")
    try:
        user_id = await r.get(f"magic_login:{token}")
        if not user_id:
            return RedirectResponse(url=f"{settings.frontend_url}/landing?error=invalid_link")
        await r.delete(f"magic_login:{token}")
    finally:
        await r.aclose()

    user_id_str = user_id.decode() if isinstance(user_id, bytes) else user_id
    user = await User.find_one(User.user_id == user_id_str)
    if not user:
        return RedirectResponse(url=f"{settings.frontend_url}/landing?error=invalid_link")

    # Following an emailed one-time link proves control of the inbox — this is
    # the primary way a trial account becomes verified (see trial_budget).
    if not user.email_verified:
        user.email_verified = True
        await user.save()

    response = RedirectResponse(url=f"{settings.frontend_url}/")
    _set_tokens(response, user, settings)
    await audit_service.log_event(
        action="user.magic_login",
        actor_user_id=user.user_id,
        resource_type="user",
        resource_id=user.user_id,
    )
    return response


@router.post("/logout", response_model=None)
async def logout(response: Response) -> dict[str, object]:
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("refresh_token", path="/")
    return {"ok": True}


@router.get("/me", response_model=None)
async def me(user: User = Depends(get_current_user)) -> UserResponse:
    return await _user_response(user)


@router.put("/profile", response_model=None)
@limiter.limit("10/minute")
async def update_profile(
    request: Request,
    body: UpdateProfileRequest,
    settings: Settings = Depends(get_settings),
    user: User = Depends(get_current_user),
) -> UserResponse:
    if body.name is not None:
        user.name = body.name

    email_changed = body.email is not None and body.email != user.email
    if email_changed and body.email is not None:
        # SSO-linked accounts' email is owned by the identity provider — every
        # SSO login syncs it back from the IdP, so a local edit would silently
        # revert. That includes hybrid accounts (SSO + local password), which is
        # why this checks sso_provider and not just the absence of a password.
        # The password_hash fallback covers SSO accounts that haven't logged in
        # since sso_provider was introduced.
        if user.sso_provider or not user.password_hash:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Your email is managed by your sign-in provider and "
                "can't be changed here.",
            )
        # Re-authenticate: a valid session alone must not be enough to repoint
        # the account's email (which would enable a password-reset takeover).
        if not body.current_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Your current password is required to change your email.",
            )
        if not verify_password(body.current_password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect password.",
            )
        # Reject an email already claimed by another account — a duplicate would
        # make the forgot-password lookup ambiguous.
        existing = await User.find_one(User.email == body.email)
        if existing and existing.user_id != user.user_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="That email address is already in use.",
            )
        old_email = user.email
        user.email = body.email
        await user.save()

        await audit_service.log_event(
            action="user.email_changed",
            actor_user_id=user.user_id,
            resource_type="user",
            resource_id=user.user_id,
            detail={"old_email": old_email, "new_email": body.email},
            ip_address=request.client.host if request.client else None,
        )
        # Security heads-up to the address that was replaced, so the real owner
        # notices an unexpected change while they may still control that inbox.
        if old_email:
            try:
                from app.services.email_service import (
                    send_email,
                    email_changed_notice,
                )

                subject, html = email_changed_notice(
                    user.name or user.user_id, old_email, body.email
                )
                await send_email(
                    old_email, subject, html, settings,
                    email_type="email_changed_notice",
                )
            except Exception:
                logger.warning(
                    "Failed to send email-change notice to old address for %s",
                    user.user_id,
                    exc_info=True,
                )
        return await _user_response(user)

    await user.save()
    return await _user_response(user)


# Emails only administrators are sent, so only they are shown the choice:
# alerts that a chat reference source broke or recovered (mcp_health).
_ADMIN_EMAIL_PREFS = ("mcp_alerts",)


def _email_prefs_response(prefs: dict | None, user: User | None = None) -> dict:
    # Always return every known key so the settings UI never renders an
    # undefined checkbox; missing keys default to enabled (opt-out model).
    prefs = prefs or {}
    response = {
        "onboarding": prefs.get("onboarding", True),
        "nudges": prefs.get("nudges", True),
        "announcements": prefs.get("announcements", True),
    }
    if user is not None and user.is_admin:
        response.update({key: prefs.get(key, True) for key in _ADMIN_EMAIL_PREFS})
    return response


@router.get("/email-preferences", response_model=None)
async def get_email_preferences(user: User = Depends(get_current_user)) -> dict:
    """Get the current user's email notification preferences."""
    return _email_prefs_response(user.email_preferences, user)


@router.put("/email-preferences", response_model=None)
async def update_email_preferences(
    body: dict,
    user: User = Depends(get_current_user),
) -> dict:
    """Update email notification preferences."""
    prefs = user.email_preferences or {}
    for key in ("onboarding", "nudges", "announcements") + (_ADMIN_EMAIL_PREFS if user.is_admin else ()):
        if key in body:
            prefs[key] = bool(body[key])
    user.email_preferences = prefs
    await user.save()
    return _email_prefs_response(prefs, user)


@router.post("/account/delete/preflight", response_model=None)
async def delete_account_preflight(user: User = Depends(get_current_user)) -> dict:
    """Pre-flight check: returns data counts and blocking conditions."""
    from app.services.account_deletion_service import get_deletion_summary

    summary = await get_deletion_summary(user.user_id)
    summary["has_password"] = bool(user.password_hash)
    return summary


@router.post("/account/delete", response_model=None)
@limiter.limit("3/hour")
async def delete_account(
    request: Request,
    body: DeleteAccountRequest,
    response: Response,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Permanently delete the current user's account and all data."""
    if body.confirmation != "DELETE MY ACCOUNT":
        raise HTTPException(status_code=400, detail="Confirmation text does not match.")

    if user.password_hash:
        if not body.password:
            raise HTTPException(status_code=400, detail="Password is required.")
        verified = await auth_service.authenticate(user.user_id, body.password)
        if not verified:
            raise HTTPException(status_code=401, detail="Incorrect password.")

    from app.services.account_deletion_service import get_deletion_summary, delete_user_account

    summary = await get_deletion_summary(user.user_id)
    if not summary["can_delete"]:
        raise HTTPException(status_code=409, detail=summary["blocking_reason"])

    await audit_service.log_event(
        action="user.account_deletion_initiated",
        actor_user_id=user.user_id,
        resource_type="user",
        resource_id=user.user_id,
        ip_address=request.client.host if request.client else None,
    )

    await delete_user_account(user.user_id)

    response.delete_cookie("access_token", path="/")
    response.delete_cookie("refresh_token", path="/")
    return {"ok": True}


_API_TOKEN_EXPIRY_DAYS = 365


@router.post("/api-token/generate", response_model=None)
async def generate_api_token(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Generate a new API token for the current user (expires in 365 days)."""
    try:
        from app.utils.security import hash_api_token

        token = secrets.token_urlsafe(32)
        now = datetime.datetime.now(datetime.timezone.utc)
        user.api_token_hash = hash_api_token(token)
        user.api_token_created_at = now
        user.api_token_expires_at = now + datetime.timedelta(days=_API_TOKEN_EXPIRY_DAYS)
        await user.save()
        logger.info(f"API token generated for user: {user.user_id}")
        # Plaintext is returned exactly once; only the hash is persisted.
        return {
            "api_token": token,
            "created_at": user.api_token_created_at.isoformat(),
            "expires_at": user.api_token_expires_at.isoformat(),
        }
    except Exception as e:
        logger.error(f"Error generating API token for user {user.user_id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate API token: {str(e)}"
        )


@router.post("/api-token/revoke", response_model=None)
async def revoke_api_token(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Revoke the current user's API token."""
    try:
        user.api_token_hash = None
        user.api_token_created_at = None
        user.api_token_expires_at = None
        await user.save()
        logger.info(f"API token revoked for user: {user.user_id}")
        return {"ok": True}
    except Exception as e:
        logger.error(f"Error revoking API token for user {user.user_id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to revoke API token: {str(e)}"
        )


@router.get("/api-token/status", response_model=None)
async def api_token_status(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Check if the current user has an active API token."""
    try:
        now = datetime.datetime.now(datetime.timezone.utc)
        expires = user.api_token_expires_at
        if expires is not None and expires.tzinfo is None:
            expires = expires.replace(tzinfo=datetime.timezone.utc)
        expired = expires is not None and expires < now
        return {
            "has_token": user.api_token_hash is not None,
            "created_at": user.api_token_created_at.isoformat() if user.api_token_created_at else None,
            "expires_at": user.api_token_expires_at.isoformat() if user.api_token_expires_at else None,
            "expired": expired,
        }
    except Exception as e:
        logger.error(f"Error checking API token status for user {user.user_id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to check API token status: {str(e)}"
        )


@router.post("/refresh", response_model=None)
@limiter.limit("10/minute")
async def refresh(
    request: Request,
    response: Response,
    refresh_token: str | None = Cookie(default=None),
    settings: Settings = Depends(get_settings),
) -> UserResponse:
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="No refresh token"
        )
    payload = decode_token(refresh_token, settings)
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )
    user = await User.find_one(User.user_id == payload["sub"])
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )
    # A stolen refresh cookie must not survive a password reset / email change.
    if payload.get("ver", 0) != (user.token_version or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired"
        )
    _set_tokens(response, user, settings)
    return await _user_response(user)


# ---------------------------------------------------------------------------
# Public auth config (no auth required)
# ---------------------------------------------------------------------------


def _get_azure_provider(config: SystemConfig) -> dict | None:
    """Extract the enabled Azure provider from config, or None."""
    for p in config.oauth_providers:
        if p.get("provider") == "azure" and p.get("enabled"):
            required = ("client_id", "client_secret", "tenant_id")
            if all(p.get(k) for k in required):
                return p
    return None


def _get_saml_provider(config: SystemConfig) -> dict | None:
    """Extract the enabled, fully-configured SAML provider from config, or None."""
    for p in config.oauth_providers:
        if p.get("provider") == "saml" and p.get("enabled"):
            required = ("idp_entity_id", "idp_sso_url", "idp_x509_cert")
            if all(p.get(k) for k in required):
                return p
    return None


@router.get("/config", response_model=None)
async def auth_config() -> dict[str, object]:
    """Public endpoint  - returns which auth methods are available."""
    config = await SystemConfig.get_config()
    providers = []
    if "oauth" in config.auth_methods:
        azure = _get_azure_provider(config)
        providers.append(
            {
                "provider": "azure",
                "display_name": azure.get("display_name", "Sign in with U of I")
                if azure
                else "Azure SSO",
                "configured": azure is not None,
            }
        )

    # SAML is its own SSO method (not gated on the "oauth" auth method); expose
    # it only when a provider is enabled and has the IdP metadata it needs.
    saml = _get_saml_provider(config)
    if saml:
        providers.append(
            {
                "provider": "saml",
                "display_name": saml.get("display_name", "Sign in with SSO"),
                "configured": True,
            }
        )

    # Trial system is off by default for self-hosters
    settings = get_settings()
    demo_login_enabled = False
    if settings.enable_trial_system:
        from app.models.demo import DemoApplication

        demo_login_enabled = await DemoApplication.find(
            {"status": {"$in": ["active", "completed"]}},
        ).count() > 0

    return {
        "auth_methods": config.auth_methods,
        "oauth_providers": providers,
        "demo_login_enabled": demo_login_enabled,
        "trial_system_enabled": settings.enable_trial_system,
    }


# ---------------------------------------------------------------------------
# Azure OAuth
# ---------------------------------------------------------------------------

_AZURE_AUTHORIZE = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize"
_AZURE_TOKEN = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
_GRAPH_ME = "https://graph.microsoft.com/v1.0/me"


@router.get("/oauth/azure", response_model=None)
async def oauth_azure_login(settings: Settings = Depends(get_settings)) -> RedirectResponse:
    """Redirect the browser to Azure AD for authentication."""
    config = await SystemConfig.get_config()
    azure = _get_azure_provider(config)
    if not azure:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Azure OAuth not configured",
        )

    # Generate CSRF state token and store in Redis with 10-minute TTL
    state = secrets.token_urlsafe(32)
    r = aioredis.from_url(f"redis://{settings.redis_host}:6379")
    try:
        await r.set(f"oauth_state:{state}", "1", ex=600)
    finally:
        await r.aclose()

    redirect_uri = azure.get("redirect_uri") or f"{settings.frontend_url}/api/auth/oauth/azure/callback"
    params = {
        "client_id": azure["client_id"],
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "response_mode": "query",
        "scope": "openid profile email User.Read",
        "state": state,
    }
    url = _AZURE_AUTHORIZE.format(tenant=azure["tenant_id"])
    return RedirectResponse(f"{url}?{urllib.parse.urlencode(params)}")


@router.get("/oauth/azure/callback", response_model=None)
async def oauth_azure_callback(
    request: Request,
    code: str | None = Query(default=None),
    error: str | None = Query(default=None),
    state: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
) -> RedirectResponse:
    """Azure AD redirects here after the user authenticates."""
    landing = f"{settings.frontend_url}/landing"

    # Validate OAuth state token to prevent CSRF
    if not state:
        return RedirectResponse(f"{landing}?error=oauth_state_invalid")
    r = aioredis.from_url(f"redis://{settings.redis_host}:6379")
    try:
        stored = await r.get(f"oauth_state:{state}")
        if not stored:
            return RedirectResponse(f"{landing}?error=oauth_state_invalid")
        # Delete after validation (one-time use)
        await r.delete(f"oauth_state:{state}")
    finally:
        await r.aclose()

    if error or not code:
        return RedirectResponse(f"{landing}?error=oauth_failed")

    config = await SystemConfig.get_config()
    azure = _get_azure_provider(config)
    if not azure:
        return RedirectResponse(f"{landing}?error=oauth_failed")

    redirect_uri = azure.get("redirect_uri") or f"{settings.frontend_url}/api/auth/oauth/azure/callback"

    # Exchange code for token
    try:
        async with httpx.AsyncClient() as client:
            token_resp = await client.post(
                _AZURE_TOKEN.format(tenant=azure["tenant_id"]),
                data={
                    "client_id": azure["client_id"],
                    "client_secret": decrypt_value(azure["client_secret"]),
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            token_resp.raise_for_status()
            tokens = token_resp.json()

            # Fetch user profile from Microsoft Graph
            me_resp = await client.get(
                _GRAPH_ME,
                headers={"Authorization": f"Bearer {tokens['access_token']}"},
            )
            me_resp.raise_for_status()
            profile = me_resp.json()
    except httpx.HTTPError:
        return RedirectResponse(f"{landing}?error=oauth_failed")

    upn = profile.get("userPrincipalName", "")
    mail = profile.get("mail") or profile.get("userPrincipalName")
    display_name = profile.get("displayName")

    try:
        user = await auth_service.resolve_oauth_user(
            upn,
            mail,
            display_name,
            jit_provisioning=azure.get("jit_provisioning", True),
        )
    except auth_service.JitProvisioningDisabled:
        await audit_service.log_event(
            action="user.login_denied",
            actor_user_id=upn,
            resource_type="user",
            resource_id=upn,
            detail={"method": "oauth", "reason": "jit_provisioning_disabled"},
            ip_address=request.client.host if request.client else None,
        )
        return RedirectResponse(f"{landing}?error=sso_user_not_provisioned")

    response = RedirectResponse(f"{settings.frontend_url}/")
    _set_tokens(response, user, settings)
    return response


# ---------------------------------------------------------------------------
# SAML SSO
# ---------------------------------------------------------------------------

@router.get("/saml/login", response_model=None)
async def saml_login(request: Request, settings: Settings = Depends(get_settings)) -> RedirectResponse:
    """Initiate SAML login — redirects to IdP."""
    config = await SystemConfig.get_config()
    saml_provider = None
    for p in config.oauth_providers:
        if p.get("provider") == "saml":
            saml_provider = p
            break

    if not saml_provider:
        raise HTTPException(status_code=400, detail="SAML not configured")

    from app.services.saml_service import build_authn_request
    redirect_url = build_authn_request(saml_provider, request)
    return RedirectResponse(redirect_url)


@router.post("/saml/acs", response_model=None)
async def saml_acs(request: Request, settings: Settings = Depends(get_settings)) -> RedirectResponse:
    """SAML Assertion Consumer Service — receives IdP response."""
    config = await SystemConfig.get_config()
    saml_provider = None
    for p in config.oauth_providers:
        if p.get("provider") == "saml":
            saml_provider = p
            break

    if not saml_provider:
        raise HTTPException(status_code=400, detail="SAML not configured")

    form_data = await request.form()
    post_data = dict(form_data)

    from app.services.saml_service import process_saml_response
    try:
        attrs = process_saml_response(saml_provider, request, post_data)
    except ValueError as e:
        # Default to /landing (which renders ?error=), not /login (which
        # forwards to /landing without the query string and so swallows it).
        landing = saml_provider.get("error_redirect", settings.frontend_url + "/landing")
        # 303, not the default 307: this handler answers a POST, and a 307
        # makes the browser re-POST the SAML form to the redirect target.
        return RedirectResponse(f"{landing}?error=saml_failed&detail={e}", status_code=303)

    try:
        user = await auth_service.resolve_saml_user(
            uid=attrs["uid"],
            email=attrs["email"],
            display_name=attrs["display_name"],
            department=attrs.get("department"),
            jit_provisioning=saml_provider.get("jit_provisioning", True),
        )
    except auth_service.JitProvisioningDisabled:
        await audit_service.log_event(
            action="user.login_denied",
            actor_user_id=attrs["uid"],
            resource_type="user",
            resource_id=attrs["uid"],
            detail={"method": "saml", "reason": "jit_provisioning_disabled"},
            ip_address=request.client.host if request.client else None,
        )
        # Default to /landing (which renders ?error=), not /login (which
        # swallows it); 303 because this handler answers the SAML POST.
        landing = saml_provider.get("error_redirect", settings.frontend_url + "/landing")
        return RedirectResponse(
            f"{landing}?error=sso_user_not_provisioned", status_code=303
        )

    await audit_service.log_event(
        action="user.login",
        actor_user_id=user.user_id,
        resource_type="user",
        resource_id=user.user_id,
        detail={"method": "saml"},
        ip_address=request.client.host if request.client else None,
    )

    # 303 so the browser GETs the app instead of re-POSTing the SAML form
    # at "/" (RedirectResponse defaults to 307, which preserves the method
    # and body — the static frontend answers that POST with a 405).
    response = RedirectResponse(f"{settings.frontend_url}/", status_code=303)
    _set_tokens(response, user, settings)
    return response


@router.get("/saml/metadata", response_model=None)
async def saml_metadata(request: Request) -> Response:
    """Return SP metadata XML for IdP configuration."""
    config = await SystemConfig.get_config()
    saml_provider = None
    for p in config.oauth_providers:
        if p.get("provider") == "saml":
            saml_provider = p
            break

    if not saml_provider:
        raise HTTPException(status_code=400, detail="SAML not configured")

    from app.services.saml_service import get_sp_metadata
    metadata_xml = get_sp_metadata(saml_provider, request)
    return Response(content=metadata_xml, media_type="application/xml")
