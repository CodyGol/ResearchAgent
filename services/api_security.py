"""Edge security for the public Cloud Run API: allowed CORS origins and the research gate.

``POST /research`` runs the paid LLM and search pipeline. It stays disabled unless ``RESEARCH_API_KEY``
is set, and then every call must present that key in the ``X-Research-Key`` header.
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Mapping

from fastapi import Header, HTTPException

DEFAULT_ALLOWED_ORIGINS: tuple[str, ...] = (
    "https://research-agent-swart.vercel.app",
    "http://localhost:3000",
)
ORIGINS_ENV = "ALLOWED_ORIGINS"
RESEARCH_KEY_ENV = "RESEARCH_API_KEY"
RESEARCH_KEY_HEADER = "X-Research-Key"


class OriginConfigError(ValueError):
    """``ALLOWED_ORIGINS`` is unusable. The service refuses to start rather than open CORS."""


def parse_allowed_origins(raw: str | None) -> list[str]:
    """Comma-separated origins from the environment, or the defaults when it is unset or blank.

    A wildcard is rejected: the API serves credentialed browser calls from named origins only.
    """

    if raw is None or not raw.strip():
        return list(DEFAULT_ALLOWED_ORIGINS)
    origins = [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
    if not origins:
        return list(DEFAULT_ALLOWED_ORIGINS)
    for origin in origins:
        if origin == "*" or "*" in origin:
            raise OriginConfigError(f"{ORIGINS_ENV} must list explicit origins; wildcards are not allowed")
        if not origin.startswith(("http://", "https://")):
            raise OriginConfigError(f"{ORIGINS_ENV} entry {origin!r} must start with http:// or https://")
    return list(dict.fromkeys(origins))


def allowed_origins(env: Mapping[str, str] | None = None) -> list[str]:
    return parse_allowed_origins((os.environ if env is None else env).get(ORIGINS_ENV))


def require_research_key(x_research_key: str | None = Header(default=None)) -> None:
    """FastAPI dependency. 403 when the endpoint is disabled or the key is missing or wrong.

    The configured key is read on each call so a deployment can enable or rotate it without a rebuild.
    """

    configured = os.environ.get(RESEARCH_KEY_ENV, "")
    if not configured:
        raise HTTPException(status_code=403, detail="This endpoint is disabled.")
    if x_research_key is None or not hmac.compare_digest(x_research_key.encode(), configured.encode()):
        raise HTTPException(status_code=403, detail="A valid research key is required.")
