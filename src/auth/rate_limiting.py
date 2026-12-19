"""Shared request rate limiter and trusted-proxy-aware client identity."""
from __future__ import annotations

import sys
from typing import Optional

from fastapi import Request
from slowapi import Limiter

from src.config.settings import settings


_TESTING = "pytest" in sys.modules
DEFAULT_RATE_LIMIT = "100000/minute" if _TESTING else "120/minute"


def client_ip(request: Request) -> Optional[str]:
    hops = int(getattr(settings, "trusted_proxy_hops", 0) or 0)
    if hops > 0:
        forwarded_for = request.headers.get("x-forwarded-for")
        if forwarded_for:
            parts = [part.strip() for part in forwarded_for.split(",") if part.strip()]
            if parts:
                return parts[max(0, len(parts) - hops)]
    return request.client.host if request.client is not None else None


def _client_ip_for_rate_limit(request: Request) -> str:
    return f"ip:{client_ip(request) or 'unknown'}"


limiter = Limiter(
    key_func=_client_ip_for_rate_limit,
    default_limits=[DEFAULT_RATE_LIMIT],
)
