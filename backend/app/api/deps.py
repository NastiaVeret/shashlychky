"""Shared FastAPI dependencies: settings, the current user from the session cookie, rate limits."""

import logging
from functools import lru_cache
from typing import Annotated

from fastapi import Cookie, Depends, Request, Response

from app.core.config import Settings, get_settings
from app.core.errors import NotAuthenticatedError, RateLimitedError, SessionExpiredError
from app.db.session import DbSession
from app.models.user import User
from app.services import auth as auth_service
from app.services.rate_limit import Limit, SlidingWindowLimiter, retry_after_header

logger = logging.getLogger(__name__)

# Not configurable on purpose: Firebase Hosting forwards only the cookie named `__session` to
# Cloud Run and strips every other one.
SESSION_COOKIE = "__session"

SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionToken = Annotated[str | None, Cookie(alias=SESSION_COOKIE)]


async def get_optional_user(db: DbSession, token: SessionToken = None) -> User | None:
    """The logged-in user, or None for anonymous requests.

    A cookie that is present but no longer valid is a 401, not an anonymous request: silently
    degrading would drop the user's allergen guard without anyone noticing. The error handler
    clears the stale cookie so the next request is truly anonymous.
    """
    if token is None:
        return None
    user = await auth_service.get_user_by_token(db, token)
    if user is None:
        raise SessionExpiredError()
    return user


OptionalUser = Annotated[User | None, Depends(get_optional_user)]


async def get_current_user(user: OptionalUser) -> User:
    if user is None:
        raise NotAuthenticatedError()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        SESSION_COOKIE, httponly=True, secure=settings.session_cookie_secure, samesite="lax"
    )


def client_ip(request: Request, settings: Settings) -> str:
    """The caller's IP: `trusted_proxy_hops` entries from the right of X-Forwarded-For.

    Entries further left are whatever the client sent and must not be trusted. With fewer
    entries than expected (a direct call, local dev), the leftmost one or the socket peer.
    """
    hops = settings.trusted_proxy_hops
    forwarded = request.headers.get("x-forwarded-for", "")
    chain = [part.strip() for part in forwarded.split(",") if part.strip()]
    if hops > 0 and chain:
        return chain[max(len(chain) - hops, 0)]
    return request.client.host if request.client else "unknown"


@lru_cache
def get_recipe_limiters() -> tuple[SlidingWindowLimiter, SlidingWindowLimiter]:
    """(per-client, global) limiters for recipe generation, built once from settings."""
    s = get_settings()
    per_client = SlidingWindowLimiter(
        [Limit(s.recipe_rate_limit_per_minute, 60), Limit(s.recipe_rate_limit_per_hour, 3600)]
    )
    everyone = SlidingWindowLimiter([Limit(s.recipe_rate_limit_global_per_minute, 60)])
    return per_client, everyone


async def limit_recipe_generation(
    request: Request, user: OptionalUser, settings: SettingsDep
) -> None:
    """Rejects with 429 + Retry-After when this client, or the service as a whole, generates
    recipes too often. Checked per client first, so one noisy client does not use up the
    shared budget with requests that are rejected anyway."""
    per_client, everyone = get_recipe_limiters()
    key = f"user:{user.id}" if user is not None else f"ip:{client_ip(request, settings)}"
    wait = per_client.hit(key)
    if wait is None:
        wait = everyone.hit("*")
        if wait is not None:
            logger.warning("recipe rate limit hit scope=global")
    else:
        logger.warning("recipe rate limit hit scope=client key=%s", key)
    if wait is not None:
        raise RateLimitedError(retry_after_header(wait))


RecipeRateLimit = Depends(limit_recipe_generation)
