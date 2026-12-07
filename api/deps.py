"""Shared API dependencies: settings, pool, storage, auth (company_id only from the JWT)."""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any

import jwt
from fastapi import Depends, Header, HTTPException, status

from core.config import Settings, load_settings
from core.db import get_pool
from core.plan_config import PlanConfig
from core.storage import Store, make_store


@lru_cache(maxsize=1)
def settings() -> Settings:
    return load_settings("api")


def pool() -> Any:
    return get_pool("api", settings())


@lru_cache(maxsize=1)
def store() -> Store:
    s = settings()
    return make_store(s)


@lru_cache(maxsize=1)
def plan_config() -> PlanConfig:
    return PlanConfig.load()


@dataclass(frozen=True)
class User:
    user_id: str
    company_id: str
    email: str | None


@lru_cache(maxsize=1)
def _jwks() -> jwt.PyJWKClient:
    url = settings().supabase_url.rstrip("/") + "/auth/v1/.well-known/jwks.json"
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def verify_token(token: str) -> dict[str, Any]:
    """Supabase user token: asymmetric signing keys (RS256/ES256, via the project's JWKS)
    or the legacy shared secret (HS256)."""
    alg = jwt.get_unverified_header(token).get("alg", "")
    if alg == "HS256":
        secret = settings().supabase_jwt_secret
        if secret is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "HS256 tokens need SUPABASE_JWT_SECRET")
        return jwt.decode(token, secret.get_secret_value(), algorithms=["HS256"], audience="authenticated")
    if alg in ("RS256", "ES256", "EdDSA"):
        key = _jwks().get_signing_key_from_jwt(token).key
        return jwt.decode(token, key, algorithms=[alg], audience="authenticated")
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unsupported token algorithm")


# Open access. Every request is served as one company: no token is asked for and none is
# checked, so anyone who can reach this API has full read and write access to that
# company's data. Both settings come from the environment or .env, like every other
# setting -- reading them from os.environ alone silently ignored .env and served the
# wrong company. AUTH_OPEN=0 goes back to a real sign-in.


# Who the work is attributed to while access is open. It is written to created_by and
# confirmed_by columns, which are uuid, so it has to be one: a word like "public" makes
# every write that records an author fail.
PUBLIC_USER_ID = "00000000-0000-0000-0000-000000000000"


def current_user(authorization: Annotated[str | None, Header()] = None) -> User:
    s = settings()
    if s.auth_open:
        return User(user_id=PUBLIC_USER_ID, company_id=s.public_company_id, email=None)
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
    token = authorization.split(" ", 1)[1]
    try:
        claims = verify_token(token)
    except HTTPException:
        raise
    except (jwt.PyJWTError, jwt.PyJWKClientError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token") from None
    company = (claims.get("app_metadata") or {}).get("company_id")
    if not company:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "user is not linked to a company")
    return User(user_id=str(claims.get("sub")), company_id=str(company), email=claims.get("email"))


CurrentUser = Annotated[User, Depends(current_user)]


def require_job_token(x_job_token: Annotated[str | None, Header()] = None) -> None:
    expected = settings().job_token
    if expected is None or x_job_token is None or not hmac.compare_digest(
            x_job_token.encode(), expected.get_secret_value().encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid job token")
