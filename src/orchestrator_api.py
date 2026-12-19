"""
FastAPI wrapper for ERP Orchestrator with hybrid LLM support

"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid as uuid_lib
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote

# ---------------------------------------------------------------------------
# Frontend bundle location, anchored to the repository root
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parent.parent
_FRONTEND_DIST = _REPO_ROOT / "frontend" / "dist"
_FRONTEND_INDEX = _FRONTEND_DIST / "index.html"

import structlog
import uvicorn
from fastapi import (
    Depends,
    FastAPI,
    File,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from src.orchestrator import orchestrator
from src.config.settings import settings
import src.utils.llm as llm_mod
from src.agents import requirements_agent, training_agent
from src.memory import agent_memory
from src.tools.info_retriever import info_retriever
from src.utils.logger import (
    get_logger,
    metrics_collector,
    bind_log_context,
    unbind_log_context,
    log_context,
)
from src.utils.prompts import get_synthesis_prompt
from src.models.chat_intent_schema import ChatIntent, ChatIntentDecision
from src.auth import flows
from src.auth.dependencies import (
    generate_csrf_token,
    get_current_user,
    get_db,
    verify_csrf,
)
from src.auth.rate_limiting import (
    DEFAULT_RATE_LIMIT,
    client_ip as _client_ip,
    _client_ip_for_rate_limit,
    limiter,
)
from src.auth.guards import require_permission
from src.auth.organization_audit import record_project_document_action
from src.auth.permissions import (
    ORG_ROLE_PRIVILEGES,
    Permission,
    effective_permissions,
)
from src.auth.rbac import (
    get_membership,
    get_membership_role,
    get_user_roles,
    list_organizations_for_user,
)
from src.auth.project_access import (
    ArtifactType,
    is_project_member,
    user_has_artifact_access,
)
from src.auth.schemas import (
    LoginRequest, LoginResponse, MessageResponse,
    OrganizationSummary, PasswordChangeRequest,
    PasswordResetCompleteSchema, PasswordResetRequestSchema,
    ProfileUpdateRequest, ResendOtpRequest, ResendVerificationRequest,
    SignupRequest, TokenResponse, UserOut,
    VerifyEmailRequest, VerifyOtpRequest,
)
from src.auth import service as auth_service
from src.db.base import engine as db_engine, SessionLocal
from src.db.models import (
    User, Feedback, SessionRecord, ProjectDocument, Organization,
)
from src.utils.model_selection import TaskCategory
from src.storage import object_storage
from src.tools.document_extractor import (
    extract_text as extract_document_text,
    validate_upload as validate_document_upload,
    UnsupportedFileType,
    SUPPORTED_EXTENSIONS,
)
from src.tools.document_generator import doc_generator
from src.storage.object_storage import ObjectStorageNotConfigured, ObjectStorageError

# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.init_directories()

    startup_logger = get_logger(__name__)

    startup_logger.info(
        "Starting ERP Orchestrator API",
        environment=getattr(settings, "environment", "unknown"),
        log_level=settings.log_level,
        log_format=settings.log_format,
    )

    try:
        summary = settings.describe_llm_configuration()
        startup_logger.info("LLM routing configured", **summary)
    except Exception as e:  # noqa: BLE001
        startup_logger.warning("Could not summarize LLM configuration", error=str(e))

    try:
        from src.utils.text_sanitize import is_ftfy_available
        if not is_ftfy_available():
            startup_logger.warning(
                "ftfy is not installed; Unicode mojibake repair is disabled. "
                "Install ftfy to enable."
            )
    except Exception:  # noqa: BLE001
        startup_logger.warning("text_sanitize module unavailable")

    try:
        if not getattr(settings, "object_storage_configured", False):
            startup_logger.warning(
                "Object storage is not configured; file uploads will return 503."
            )
    except Exception:  # noqa: BLE001
        pass

    yield

    try:
        from src.utils.resilience import shutdown_executor
        shutdown_executor(wait=False)
    except Exception as e:  # noqa: BLE001
        startup_logger.warning("Executor shutdown failed", error=str(e))
    startup_logger.info("ERP Orchestrator API shutting down")


app = FastAPI(
    title="Tarzyna",
    description="Tarzyna ERP consulting workflow API.",
    lifespan=lifespan,
)

from src.api import (  # noqa: E402
    erp_user_api, grants_api, attention_api, opportunity_api,
    organization_api,
)
# Both imports below are side-effect-only: importing each module runs
# its module-level `register_source_adapter(...)` calls so the unified
# inbox can render those source types. Without them the attention API
# falls back to a stub with no context_url, which breaks the "route the
# user into the source workflow" contract.
from src.services import opportunity_attention  # noqa: E402, F401
from src.services import developer_completion  # noqa: E402, F401
app.include_router(erp_user_api.router)
app.include_router(grants_api.router)
app.include_router(attention_api.router)
app.include_router(opportunity_api.router)
app.include_router(organization_api.router)

logger = get_logger(__name__)

_TESTING = "pytest" in sys.modules

# ---------------------------------------------------------------------------
# Rate limits
# ---------------------------------------------------------------------------
# Auth endpoints get one limit per abuse profile rather than a single
# shared value. Categories, and the limit chosen for each:
#
#   signup                5/min   Account-farming bound. Shared with
#                                 AUTH_RATE_LIMIT to preserve the
#                                 existing convention.
#   password auth        20/min   Bounds credential stuffing from a single
#                                 source. The account-level progressive
#                                 lockout in flows.py is the primary
#                                 brute-force control; this is secondary.
#   OTP verification     20/min   Bounds OTP guessing. The per-OTP attempt
#                                 counter and the one-active-OTP-per-user
#                                 invariant are the primary controls.
#   OTP email send        3/min   Outbound-email abuse bound. The per-user
#                                 resend interval in flows.py also
#                                 applies; this limit bounds sends to
#                                 different targets from one source.
#   verification email    3/min   Outbound-email abuse bound, same
#                                 reasoning as OTP email.
#   reset email           3/min   Outbound-email abuse bound, same
#                                 reasoning.
#   token refresh        30/min   Legitimate clients refresh roughly once
#                                 per access-token lifetime (15 min); this
#                                 is a generous ceiling that still bounds
#                                 rotation spam.
#   token redemption     20/min   Verification/reset token redemptions.
#                                 Tokens are 256-bit CSPRNG values, so
#                                 guessing is infeasible; this bounds
#                                 request volume.
#
# Key strategy: per-client-IP only. Email and pending-auth reference are
# never used as keys because both are attacker-controlled on the
# endpoints where the limit matters — an attacker can rotate emails to
# exhaust a per-email bucket and can generate many pending-auth
# references by repeatedly calling /login. Per-IP is the outer bound;
# the flow layer provides the per-target inner bound.
AUTH_RATE_LIMIT = "10000/minute" if _TESTING else "5/minute"          # signup
LOGIN_RATE_LIMIT = "10000/minute" if _TESTING else "20/minute"
VERIFY_EMAIL_RATE_LIMIT = "10000/minute" if _TESTING else "20/minute"
RESEND_VERIFICATION_RATE_LIMIT = "10000/minute" if _TESTING else "3/minute"
VERIFY_OTP_RATE_LIMIT = "10000/minute" if _TESTING else "20/minute"
RESEND_OTP_RATE_LIMIT = "10000/minute" if _TESTING else "3/minute"
REFRESH_RATE_LIMIT = "10000/minute" if _TESTING else "30/minute"
PASSWORD_RESET_REQUEST_RATE_LIMIT = "10000/minute" if _TESTING else "3/minute"
PASSWORD_RESET_COMPLETE_RATE_LIMIT = "10000/minute" if _TESTING else "20/minute"

CHAT_RATE_LIMIT = "100000/minute" if _TESTING else "30/minute"
PHASE_RATE_LIMIT = "100000/minute" if _TESTING else "10/minute"
UPLOAD_RATE_LIMIT = "100000/minute" if _TESTING else "15/minute"
REPORT_RATE_LIMIT = "100000/minute" if _TESTING else "10/minute"


app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded):
    """Return 429 in the application's standard error envelope.

    The default slowapi handler returns
    {"error": "Rate limit exceeded: 5 per 1 minute"}, which (a) does not
    match the application envelope every other error uses, and (b) echoes
    the internal limit string. This handler emits the same shape as every
    other error and never includes the limit value, the rate-limit key,
    or any account-identifying field.

    `Retry-After: 60` is a conservative fixed bound rather than a
    computed reset, because the exact reset window is not exposed on the
    exception. Clients honoring Retry-After will back off for at most 60
    seconds; the true reset is usually shorter.
    """
    response = JSONResponse(
        status_code=429,
        content=_error_envelope(
            request, 429, "Too many requests. Please try again later."
        ),
    )
    response.headers["Retry-After"] = "60"
    return response


app.add_middleware(SlowAPIMiddleware)

# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------
# The refresh cookie is delivered cross-origin to the SPA, so the CORS
# layer must explicitly allow credentials. Without
# `allow_credentials=True`, browsers silently discard Set-Cookie headers
# on cross-origin responses and refuse to send the cookie on subsequent
# requests to /api/auth/refresh — the cookie flow breaks even though the
# server sets the header.
#
# `allow_origins` is the configured list from settings. Starlette raises
# at startup if `allow_origins=["*"]` is combined with
# `allow_credentials=True`, so the locked "no wildcard CORS with
# credentials" rule is enforced structurally.
#
# `allow_headers` is an explicit list rather than `*` because:
#   * `Authorization` is not covered by `*` in some browsers.
#   * `X-CSRF-Token` is the double-submit cookie header required by the
#     refresh and logout endpoints (Step 6).
#   * An explicit list is auditable; `*` is a blind allow.
#
# `expose_headers=["X-Request-ID"]` lets the SPA read the correlation ID
# off responses (for support tickets). That header is not in the CORS
# safelist, so it must be exposed explicitly.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-CSRF-Token",
        "X-Request-ID",
    ],
    expose_headers=["X-Request-ID"],
    max_age=600,
)


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", str(uuid_lib.uuid4()))
    request.state.request_id = request_id

    start = time.time()
    with log_context(request_id=request_id):
        response = await call_next(request)
        duration_ms = round((time.time() - start) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "Request completed",
            path=request.url.path,
            method=request.method,
            status_code=response.status_code,
            duration_ms=duration_ms,
        )
        return response


@app.middleware("http")
async def body_size_limit_middleware(request: Request, call_next):
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            size = int(content_length)
        except ValueError:
            size = 0
        max_mb = int(getattr(settings, "max_request_body_mb", 25) or 25)
        max_bytes = max_mb * 1024 * 1024
        if size > max_bytes:
            return JSONResponse(
                status_code=413,
                content=_error_envelope(
                    request, 413, f"Request body exceeds the {max_mb}MB limit.",
                ),
            )
    return await call_next(request)


# Content-Security-Policy for HTML responses.
#
# Applied only to text/html responses. JSON API responses ignore CSP;
# adding it universally would be pure header overhead on every API call.
#
# Directive rationale:
#   default-src 'self'      deny-by-default.
#   script-src 'self'       Vite emits a single hashed module script
#                           under /assets/; no inline scripts exist.
#   style-src 'self' 'unsafe-inline' https://fonts.googleapis.com
#                           'unsafe-inline' is required because React
#                           components use inline style attributes
#                           (style={{}}); removing it needs a nonce
#                           pipeline through every component. The Google
#                           Fonts origin is where the stylesheet <link>
#                           in index.html is fetched from.
#   img-src 'self' data: blob:
#                           profile pictures are same-origin
#                           (/api/auth/profile-picture/*); data: and
#                           blob: cover icon and image-preview paths.
#   font-src 'self' https://fonts.gstatic.com data:
#                           Google Fonts serves the actual font files
#                           from gstatic.com.
#   connect-src 'self'      no XHR/fetch to a third-party origin.
#   frame-ancestors 'none'  modern replacement for X-Frame-Options.
#   base-uri 'self'         prevent <base href> injection.
#   form-action 'self'      prevent form submission to a third party.
#   object-src 'none'       no plugin content.
_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "img-src 'self' data: blob:; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "object-src 'none'"
)

# Paths that render HTML but should NOT receive the SPA CSP. Swagger UI
# and ReDoc load inline scripts and third-party assets that a strict
# policy would break, and they are developer tools rather than
# user-facing surfaces.
_CSP_EXEMPT_PATHS = frozenset({"/docs", "/redoc", "/openapi.json"})


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"

    # CSP applies to HTML documents only. Conditional on the response
    # content type so JSON API responses carry no dead header, and
    # exempting the auto-generated docs routes so their UIs keep working.
    content_type = response.headers.get("content-type", "")
    if (
        "text/html" in content_type
        and request.url.path not in _CSP_EXEMPT_PATHS
    ):
        response.headers["Content-Security-Policy"] = _CSP_POLICY

    # Auth responses carry access tokens in the body, refresh Set-Cookie
    # headers, and other session state. Nothing on the request path
    # should be cached — not by the browser's bfcache, not by an
    # intermediate proxy, not by a corporate TLS-inspecting gateway.
    #
    # One path under /api/auth/ is deliberately excluded: the GET on a
    # profile picture. That endpoint mints a fresh UUID filename on
    # every upload, so the URL is content-addressed and immutable; it
    # sets its own long-lived Cache-Control header intentionally. The
    # blanket no-store would overwrite that header (middleware runs
    # after the route), defeating caching for the exact asset that most
    # benefits from it. The matching POST on the same prefix is not
    # affected by this exclusion — the exclusion only matches paths with
    # a filename segment after the trailing slash.
    _profile_picture_get_prefix = "/api/auth/profile-picture/"
    is_profile_picture_get = (
        request.method == "GET"
        and request.url.path.startswith(_profile_picture_get_prefix)
        and len(request.url.path) > len(_profile_picture_get_prefix)
    )
    if (
        request.url.path.startswith("/api/auth/")
        and not is_profile_picture_get
    ):
        response.headers["Cache-Control"] = "no-store"

    forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
    is_https = request.url.scheme == "https" or forwarded_proto == "https"
    if is_https:
        response.headers["Strict-Transport-Security"] = (
            "max-age=63072000; includeSubDomains"
        )
    return response


def _error_envelope(request: Request, status_code: int, message: str) -> Dict[str, Any]:
    return {
        "error": {
            "code": status_code,
            "message": message,
            "request_id": getattr(request.state, "request_id", None),
        }
    }


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_envelope(request, exc.status_code, str(exc.detail)),
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled exception", error=str(exc), exc_info=True)
    return JSONResponse(
        status_code=500,
        content=_error_envelope(
            request, 500,
            "Internal server error. If this persists, please contact support "
            "with the request ID above.",
        ),
    )


if (_FRONTEND_DIST / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=str(_FRONTEND_DIST / "assets")),
        name="frontend_assets",
    )


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------
_MAX_MESSAGE_CHARS = 50_000
_MAX_NAME_CHARS = 200
_MAX_COMMENT_CHARS = 5_000
_MAX_SESSION_ID_CHARS = 128
_MAX_ROLES = 50
_MAX_ROLE_CHARS = 100


class ProjectStart(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=_MAX_NAME_CHARS)
    module: str = Field(..., min_length=1, max_length=32)
    erp_system: Optional[str] = Field("SAP S/4HANA", max_length=64)
    initial_input: Optional[str] = Field(None, max_length=_MAX_MESSAGE_CHARS)
    organization_id: Optional[str] = Field(None, max_length=_MAX_SESSION_ID_CHARS)


class ProjectRename(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=_MAX_NAME_CHARS)


class FeedbackRequest(BaseModel):
    session_id: Optional[str] = Field(None, max_length=_MAX_SESSION_ID_CHARS)
    rating: Optional[int] = Field(None, ge=1, le=5)
    comment: Optional[str] = Field(None, max_length=_MAX_COMMENT_CHARS)


class ChatRequest(BaseModel):
    session_id: Optional[str] = Field(None, max_length=_MAX_SESSION_ID_CHARS)
    message: str = Field(..., min_length=1, max_length=_MAX_MESSAGE_CHARS)
    agent_hint: Optional[str] = Field(None, max_length=64)
    prefer_web: Optional[bool] = False


class SolutionActualRequest(BaseModel):
    description: str = Field(..., min_length=1, max_length=10_000)
    component: Optional[str] = Field(None, max_length=256)
    rationale: Optional[str] = Field(None, max_length=10_000)


class ProcessStepReviseRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=500)
    description: Optional[str] = Field(None, max_length=10_000)
    responsible_role: Optional[str] = Field(None, max_length=256)
    step_number: Optional[int] = Field(None, ge=1, le=10_000)


class ReviewActionRequest(BaseModel):
    object_type: str = Field(..., max_length=64)
    object_id: str = Field(..., max_length=_MAX_SESSION_ID_CHARS)
    action: str = Field(..., max_length=32)
    note: Optional[str] = Field(None, max_length=2_000)


class RequirementReviseRequest(BaseModel):
    description: Optional[str] = Field(None, max_length=20_000)
    priority: Optional[str] = Field(None, max_length=32)
    category: Optional[str] = Field(None, max_length=128)
    acceptance_criteria: Optional[str] = Field(None, max_length=10_000)


class TestFailureRequest(BaseModel):
    classification: str = Field(..., max_length=64)
    description: str = Field(..., min_length=1, max_length=10_000)


class BaselineCreateRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=200)
    notes: Optional[str] = Field(None, max_length=5_000)
    decision_ids: Optional[List[str]] = Field(None, max_length=2_000)


class PhaseExecuteRequest(BaseModel):
    stakeholder_input: Optional[str] = Field(None, max_length=_MAX_MESSAGE_CHARS)
    process_name: Optional[str] = Field(None, max_length=_MAX_NAME_CHARS)
    current_state: Optional[str] = Field(None, max_length=_MAX_MESSAGE_CHARS)
    user_roles: Optional[List[str]] = Field(None, max_length=_MAX_ROLES)
    scope: Optional[str] = Field("comprehensive", max_length=32)


# ---------------------------------------------------------------------------
# Endpoint helpers
# ---------------------------------------------------------------------------
def extract_text(response: Any) -> str:
    if response is None:
        return "No response from LLM."
    if hasattr(response, "text"):
        return response.text
    if isinstance(response, dict):
        for key in ("text", "output_text", "answer"):
            if key in response:
                return str(response[key])
        return str(response)
    if isinstance(response, str):
        return response
    return str(response)


def _build_user_out(db: Session, user: User) -> UserOut:
    """Assemble the extended /me payload from the user row plus the
    separate roles and organization_memberships tables.

    Roles are sorted for stable output. Organizations are ordered by
    name (that ordering is established in list_organizations_for_user).

    Two additional fields are computed here so the frontend never has
    to duplicate the role→permission mapping:

      * `permissions` — the caller's effective application permissions,
        computed from the union of ROLE_PERMISSIONS over their
        application roles. `effective_permissions` is the same helper
        the backend guards use, so the client-visible set is guaranteed
        to match the set the guards enforce against.

      * `organization_privileges` — per-organization privileges derived
        from ORG_ROLE_PRIVILEGES, keyed by organization id. Every
        organization the caller is a member of appears, even if its
        privilege list is empty, so `isInOrganization` can be evaluated
        from this map alone without a second lookup.

    Both maps are sorted for stable output and diff-friendly tests.
    """
    roles_enum = get_user_roles(db, user.id)
    roles = sorted(r.value for r in roles_enum)
    permissions = sorted(p.value for p in effective_permissions(roles_enum))

    org_pairs = list_organizations_for_user(db, user.id)
    organizations = []
    organization_privileges: Dict[str, List[str]] = {}
    for org, membership in org_pairs:
        organizations.append(
            OrganizationSummary(id=org.id, name=org.name, role=membership.role)
        )
        org_role = get_membership_role(membership)
        organization_privileges[org.id] = sorted(
            p.value for p in ORG_ROLE_PRIVILEGES.get(org_role, frozenset())
        )

    return UserOut(
        id=user.id,
        email=user.email,
        name=user.name,
        profile_picture_url=user.profile_picture_url,
        created_at=user.created_at,
        roles=roles,
        organizations=organizations,
        permissions=permissions,
        organization_privileges=organization_privileges,
    )


_REFERENCE_FALLBACK_HEADER = (
    "Here is the reference material retrieved for your question:"
)

_NO_REFERENCE_FAILURE_MESSAGE = (
    "I wasn't able to generate a response right now. Please try again shortly."
)


def _reference_data_fallback(data: Optional[Dict[str, Any]]) -> Optional[str]:
    if not isinstance(data, dict):
        return None

    def _as_text(item: Any) -> Optional[str]:
        if item is None:
            return None
        if isinstance(item, str):
            stripped = item.strip()
            return stripped or None
        if isinstance(item, dict):
            for key in (
                "content", "text", "snippet", "answer", "summary",
                "body", "page_content",
            ):
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    title = (
                        item.get("title")
                        or item.get("source")
                        or item.get("url")
                    )
                    if not title and isinstance(item.get("metadata"), dict):
                        md = item["metadata"]
                        title = (
                            md.get("title")
                            or md.get("source")
                            or md.get("url")
                        )
                    if isinstance(title, str) and title.strip():
                        return f"{title.strip()}: {value.strip()}"
                    return value.strip()
            return None
        try:
            return str(item).strip() or None
        except Exception:  # noqa: BLE001
            return None

    def _iter_bucket(bucket: Any) -> List[Any]:
        if bucket is None:
            return []
        if isinstance(bucket, dict):
            return list(bucket.values())
        if isinstance(bucket, (list, tuple)):
            return list(bucket)
        return [bucket]

    parts: List[str] = []
    for key in ("kb_results", "web_results"):
        for entry in _iter_bucket(data.get(key)):
            text = _as_text(entry)
            if text:
                parts.append(text)

    if not parts:
        return None

    source_labels: List[str] = []
    for entry in _iter_bucket(data.get("sources")):
        if isinstance(entry, str) and entry.strip():
            source_labels.append(entry.strip())
        elif isinstance(entry, dict):
            label = (
                entry.get("title")
                or entry.get("url")
                or entry.get("source")
            )
            if isinstance(label, str) and label.strip():
                source_labels.append(label.strip())

    body = "\n\n".join(parts)
    if source_labels:
        body = body + "\n\nSources: " + "; ".join(source_labels)
    return _REFERENCE_FALLBACK_HEADER + "\n\n" + body


def _fallback_kind(data: Optional[Dict[str, Any]]) -> str:
    if isinstance(data, dict) and data.get("kb_results"):
        return "knowledge_base"
    return "reference_material"


def _fallback_reason_for(
    data: Optional[Dict[str, Any]], retrieval_failed: bool,
) -> str:
    if retrieval_failed:
        return "retrieval_failed"
    return "llm_unavailable_no_reference_material"


def _derive_chat_title(message: str) -> str:
    words = message.strip().split()
    if not words:
        return "New chat"
    title = " ".join(words[:6])
    if len(title) > 60:
        title = title[:57].rstrip() + "..."
    return title[0].upper() + title[1:]


def _attachment_headers(filename: str) -> Dict[str, str]:
    raw = filename or "document"
    ascii_name = "".join(c if 32 <= ord(c) < 127 and c != '"' else "_" for c in raw)
    if not ascii_name:
        ascii_name = "document"
    encoded = quote(raw, safe="")
    return {
        "Content-Disposition": (
            f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded}'
        ),
    }


async def _read_upload_bounded(file: UploadFile, max_bytes: int) -> bytes:
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"File exceeds the {max_bytes // (1024 * 1024)}MB limit."
                ),
            )
        chunks.append(chunk)
    return b"".join(chunks)


PHASE_ORDER = [
    'requirements_gathering', 'process_mapping', 'solution_design',
    'qa_testing', 'uat_testing', 'training', 'completed',
]

PHASE_LABELS = {
    'process_mapping': 'Map the business process',
    'solution_design': 'Design the ERP solution',
    'qa_testing': 'Generate QA test cases',
    'uat_testing': 'Prepare UAT scenarios',
    'training': 'Create training material',
}

_PHASE_EXECUTORS: Dict[str, Callable[..., Dict[str, Any]]] = {
    'requirements': orchestrator.execute_requirements_phase,
    'process_mapping': orchestrator.execute_process_mapping_phase,
    'solution_design': orchestrator.execute_solution_design_phase,
    'qa_testing': orchestrator.execute_qa_testing_phase,
    'uat_testing': orchestrator.execute_uat_testing_phase,
    'training': orchestrator.execute_training_phase,
}

_PHASE_REQUIRED_PARAMS: Dict[str, List[str]] = {
    'requirements': ['stakeholder_input'],
}


def _map_phase_error_to_status(error_text: str) -> int:
    lower = (error_text or "").lower()
    if "took longer than expected" in lower or "timed out" in lower:
        return 504
    if (
        "required upstream" in lower
        or "run that phase first" in lower
        or "not found" in lower
    ):
        return 409
    if "unknown phase" in lower or "is not one of" in lower:
        return 400
    return 500


# ---------------------------------------------------------------------------
# Requirements intake - plain per-session state
# ---------------------------------------------------------------------------
INTAKE_QUESTIONS = [
    {"key": "industry", "text": "What industry is the client in?"},
    {"key": "company_size", "text": "Roughly how large is the organization (employee count or revenue range)?"},
    {"key": "primary_goal", "text": "What's the primary business problem or goal driving this ERP initiative?"},
    {"key": "scope_areas", "text": "Which business areas are in scope for this phase (e.g. Finance, Supply Chain, HR)?"},
]

MIN_STAKEHOLDER_ANSWER_LENGTH = 40


def _get_intake_state(session) -> dict:
    metadata = session.metadata or {}
    return dict(metadata.get("intake") or {"stage": "not_started", "answers": {}})


def _save_intake_state(session_id: str, intake_state: dict) -> None:
    session = agent_memory.session_service.get_session(session_id)
    if not session:
        return
    metadata = dict(session.metadata or {})
    metadata["intake"] = intake_state
    agent_memory.session_service.update_session(session_id, {"metadata": metadata})


def _next_action_for(session) -> Optional[Dict[str, Any]]:
    if session is None or session.is_casual:
        return None

    has_requirements = bool(
        agent_memory.get_phase_output(session.session_id, 'requirements_gathering')
    )

    if session.current_phase == 'requirements_gathering' and not has_requirements:
        if _intake_is_pending(session.session_id):
            return None
        if not _intake_is_complete(session.session_id):
            return {'label': 'Start requirements intake', 'agent_hint': 'start_intake'}
        return None

    if session.current_phase in PHASE_LABELS:
        return {
            'label': PHASE_LABELS[session.current_phase],
            'agent_hint': session.current_phase,
        }

    return None


def _intake_is_pending(session_id: str) -> bool:
    session = agent_memory.session_service.get_session(session_id)
    if not session:
        return False
    state = _get_intake_state(session)
    return state.get("stage") in ("collecting", "awaiting_stakeholder_answers")


def _intake_is_complete(session_id: str) -> bool:
    session = agent_memory.session_service.get_session(session_id)
    if not session:
        return False
    state = _get_intake_state(session)
    return state.get("stage") == "complete"


def _run_intake_step(session_id: str, user_input: Optional[str], resume: bool) -> Dict[str, Any]:
    session = agent_memory.session_service.get_session(session_id)
    if not session:
        return {'success': False, 'error': 'Session not found.'}

    if not resume:
        state = {"stage": "collecting", "answers": {}}
        _save_intake_state(session_id, state)
        return {'success': True, 'answer': INTAKE_QUESTIONS[0]['text']}

    state = _get_intake_state(session)
    stage = state.get("stage")

    if stage == "collecting":
        answers = dict(state.get("answers") or {})
        pending_question = next(
            (q for q in INTAKE_QUESTIONS if q["key"] not in answers), None,
        )
        if pending_question is None:
            return {
                'success': False,
                'error': 'Intake questions already answered; unexpected state.',
            }

        answers[pending_question["key"]] = user_input
        state["answers"] = answers

        next_question = next(
            (q for q in INTAKE_QUESTIONS if q["key"] not in answers), None,
        )
        if next_question is not None:
            _save_intake_state(session_id, state)
            return {'success': True, 'answer': next_question['text']}

        result = requirements_agent.generate_requirements_template(
            project_name=session.project_name,
            module=session.module,
            erp_system=session.erp_system,
            context=answers,
            session_id=session_id,
        )
        if not result.get("success"):
            return {
                'success': False,
                'error': result.get('error', 'Failed to generate requirements template'),
            }

        state["stage"] = "awaiting_stakeholder_answers"
        _save_intake_state(session_id, state)
        return {
            'success': True,
            'answer': (
                "Thanks - I've put together a requirements questionnaire based "
                "on your answers. Download it, work through it with your "
                "stakeholders, then come back and paste their answers in so I "
                "can turn them into a formal requirements document."
            ),
            'document_path': result['document_path'],
        }

    if stage == "awaiting_stakeholder_answers":
        if not user_input or len(user_input.strip()) < MIN_STAKEHOLDER_ANSWER_LENGTH:
            return {
                'success': True,
                'answer': (
                    "I don't see enough stakeholder input to work with yet. "
                    "Please paste the completed questionnaire answers as a "
                    "message, and I'll take it from there."
                ),
            }

        result = requirements_agent.gather_requirements(
            session_id=session_id,
            project_name=session.project_name,
            module=session.module,
            stakeholder_input=user_input,
            erp_system=session.erp_system,
        )
        if not result.get("success"):
            return {
                'success': False,
                'error': result.get('error', 'Failed to structure requirements'),
            }

        agent_memory.advance_phase(session_id, "process_mapping")
        state["stage"] = "complete"
        _save_intake_state(session_id, state)
        summary = (
            result.get('requirements', {}).get('executive_summary')
            or 'Requirements captured.'
        )
        return {
            'success': True,
            'answer': f"Requirements structured and saved: {summary}",
            'document_path': result.get('document_path'),
        }

    return {
        'success': False,
        'error': f"Intake already complete or in an unexpected stage: {stage}",
    }


def _get_owned_session(session_id: str, current_user: User):
    """Return the session if the current user is authorized to access it,
    or raise 404 otherwise.

    Authorization rule (two cases):

      * Personal project (organization_id IS NULL): existing rule
        preserved byte-for-byte - the session belongs to current_user
        if session.user_id == current_user.id.

      * Organization-owned project (organization_id IS NOT NULL): the
        current user must have an active OrganizationMembership for the
        owning organization. session.user_id is NOT consulted for the
        access decision.

    Failure returns 404 in both cases, preserving the property that an
    unauthorized caller cannot distinguish 'session does not exist' from
    'session exists but you do not have access'.

    This function is the tenant boundary. Every project-scoped route in
    this module calls it; feature-level authorization is enforced
    separately via require_permission guards on the route signatures.
    """
    session = agent_memory.session_service.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    organization_id = getattr(session, "organization_id", None)

    if organization_id is None:
        if session.user_id != current_user.id:
            raise HTTPException(status_code=404, detail="Session not found")
    else:
        db = SessionLocal()
        try:
            membership = get_membership(db, current_user.id, organization_id)
        finally:
            db.close()
        if membership is None:
            raise HTTPException(status_code=404, detail="Session not found")

    bind_log_context(session_id=session_id, user_id=current_user.id)
    return session


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
_GENERIC_LOGIN_FAILURE = "Invalid email or password."
_GENERIC_OTP_FAILURE = "Invalid or expired code."
_GENERIC_SESSION_FAILURE = "Session expired. Please sign in again."
_GENERIC_TOKEN_FAILURE = "This link is invalid or has expired."
_GENERIC_SIGNUP_MESSAGE = (
    "If this email address can be registered, a verification email has "
    "been sent. Please check your inbox to continue."
)
_GENERIC_RESEND_VERIFICATION_MESSAGE = (
    "If an account with that email address exists and requires "
    "verification, a verification email has been sent."
)
_GENERIC_RESET_REQUEST_MESSAGE = (
    "If an account with that email address exists, a password reset "
    "email has been sent."
)
_GENERIC_RESET_COMPLETE_MESSAGE = (
    "Password updated. Please sign in with your new password."
)
_GENERIC_VERIFY_EMAIL_MESSAGE = "Email verified."
_GENERIC_OTP_RESEND_MESSAGE = (
    "If this sign-in is still pending, a new code has been sent."
)
_GENERIC_LOGOUT_MESSAGE = "Signed out."
_GENERIC_LOGOUT_ALL_MESSAGE = "Signed out of all devices."



def _user_agent(request: Request) -> Optional[str]:
    return request.headers.get("user-agent")


# ---------------------------------------------------------------------------
# Session cookie management
# ---------------------------------------------------------------------------
# Two cookies are issued together by every flow that grants or rotates a
# session:
#
#   * the refresh cookie — HttpOnly, holds the raw refresh token. Not
#     readable by JavaScript.
#   * the CSRF cookie    — NOT HttpOnly, holds a random double-submit
#     value the SPA reads and echoes in a header.
#
# Both share the refresh-token lifetime so they expire together.
# HttpOnly is hardcoded True for the refresh cookie and False for the
# CSRF cookie — neither is a setting, because a mistake in either
# direction is a security defect, not a deployment choice.
#
# The access token is NEVER placed in a cookie. It is returned in the
# JSON response body only.

def _refresh_cookie_max_age() -> int:
    return int(settings.refresh_token_expire_days) * 24 * 3600


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=settings.auth_refresh_cookie_name,
        value=raw_token,
        max_age=_refresh_cookie_max_age(),
        httponly=True,
        secure=bool(settings.auth_cookie_secure),
        samesite=settings.auth_cookie_samesite,
        domain=settings.auth_cookie_domain,
        path=settings.auth_cookie_path or "/",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.auth_refresh_cookie_name,
        domain=settings.auth_cookie_domain,
        path=settings.auth_cookie_path or "/",
    )


def _set_csrf_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.auth_csrf_cookie_name,
        value=token,
        max_age=_refresh_cookie_max_age(),
        httponly=False,  # the SPA reads this from document.cookie
        secure=bool(settings.auth_cookie_secure),
        samesite=settings.auth_cookie_samesite,
        domain=settings.auth_cookie_domain,
        path=settings.auth_cookie_path or "/",
    )


def _clear_csrf_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.auth_csrf_cookie_name,
        domain=settings.auth_cookie_domain,
        path=settings.auth_cookie_path or "/",
    )


def _issue_session_cookies(response: Response, tokens: "flows.IssuedTokens") -> None:
    """Set both the refresh cookie and a fresh CSRF cookie. Called by
    every flow that grants or rotates a session."""
    _set_refresh_cookie(response, tokens.refresh_token)
    _set_csrf_cookie(response, generate_csrf_token())


def _clear_session_cookies(response: Response) -> None:
    """Clear both cookies. Called by logout, logout-all, and every
    refresh failure path."""
    _clear_refresh_cookie(response)
    _clear_csrf_cookie(response)

def _session_failure_response(request: Request) -> Response:
    """Build a 401 response for the refresh endpoint with the session
    cookies cleared.

    Returned directly instead of raising HTTPException. When a route
    raises, FastAPI's exception handler constructs its own response and
    discards headers set on the FastAPI-injected `Response`, so a
    cookie-deletion applied to that injected object would never reach
    the client. Building the JSONResponse here is the only way the
    Set-Cookie headers survive onto the failure response.

    The error envelope matches every other endpoint's shape.
    """
    resp = JSONResponse(
        status_code=401,
        content=_error_envelope(request, 401, _GENERIC_SESSION_FAILURE),
    )
    _clear_session_cookies(resp)
    return resp

# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.post("/api/auth/signup", response_model=MessageResponse)
@limiter.limit(AUTH_RATE_LIMIT)
def signup(request: Request, req: SignupRequest, db: Session = Depends(get_db)):
    """Create an account.

    The response is identical whether the email was newly registered or
    already existed (enumeration resistance). A verification email is
    sent only for genuinely new accounts; the response never reveals
    which case occurred.

    No access or refresh token is issued here. The user must sign in
    via the password + OTP flow.
    """
    flows.signup(
        db,
        email=str(req.email),
        password=req.password,
        account_type=req.account_type,
        organization_name=req.organization_name,
        ip_address=_client_ip(request),
        user_agent=_user_agent(request),
    )
    return MessageResponse(message=_GENERIC_SIGNUP_MESSAGE)


@app.post("/api/auth/verify-email", response_model=MessageResponse)
@limiter.limit(AUTH_RATE_LIMIT)
def verify_email(
    request: Request,
    req: VerifyEmailRequest,
    db: Session = Depends(get_db),
):
    """Consume an email-verification token.

    The token is presented by the user (from the emailed link). A
    specific "invalid or expired" error does not reveal account
    existence — the token itself is a random credential, not an email
    address.
    """
    try:
        flows.verify_email(
            db,
            raw_token=req.token,
            ip_address=_client_ip(request),
            user_agent=_user_agent(request),
        )
    except flows.InvalidOrExpiredToken:
        raise HTTPException(status_code=400, detail=_GENERIC_TOKEN_FAILURE)
    return MessageResponse(message=_GENERIC_VERIFY_EMAIL_MESSAGE)


@app.post("/api/auth/resend-verification", response_model=MessageResponse)
@limiter.limit(AUTH_RATE_LIMIT)
def resend_verification(
    request: Request,
    req: ResendVerificationRequest,
    db: Session = Depends(get_db),
):
    """Request a new verification email.

    Enumeration-resistant: identical response whether the email is
    unknown, already verified, or newly (re)sent. The flow layer
    enforces the resend interval; a request inside the interval is a
    no-op that returns the same message.
    """
    flows.resend_verification_email(
        db,
        email=str(req.email),
        ip_address=_client_ip(request),
        user_agent=_user_agent(request),
    )
    return MessageResponse(message=_GENERIC_RESEND_VERIFICATION_MESSAGE)


@app.post("/api/auth/login", response_model=LoginResponse)
@limiter.limit(AUTH_RATE_LIMIT)
def login(
    request: Request,
    req: LoginRequest,
    db: Session = Depends(get_db),
):
    """Stage 1 of login: verify email + password, issue an OTP.

    No access or refresh token is issued here. The response contains an
    opaque pending-auth reference that only /api/auth/login/verify-otp
    accepts. All failure modes — unknown email, wrong password, locked
    account — return the same generic 401.
    """
    try:
        pending = flows.initiate_login(
            db,
            email=str(req.email),
            password=req.password,
            ip_address=_client_ip(request),
            user_agent=_user_agent(request),
        )
    except flows.LoginFailed:
        raise HTTPException(status_code=401, detail=_GENERIC_LOGIN_FAILURE)
    return LoginResponse(
        pending_auth_ref=pending.pending_auth_ref,
        expires_in_minutes=pending.expires_in_minutes,
        message="A sign-in code has been sent to your email address.",
    )


@app.post("/api/auth/login/verify-otp", response_model=TokenResponse)
@limiter.limit(AUTH_RATE_LIMIT)
def verify_login_otp(
    request: Request,
    response: Response,
    req: VerifyOtpRequest,
    db: Session = Depends(get_db),
):
    """Stage 2 of login: verify the OTP and issue session credentials.

    On success: the access token is returned in the response body and
    the refresh token is set as an HttpOnly cookie (never in the body).
    A CSRF cookie is issued alongside the refresh cookie.

    All failure modes (unknown ref, wrong code, expired, attempts
    exceeded) return the same generic 400. The pending_auth_ref is a
    credential the client holds, so a specific error reveals nothing
    about account existence.
    """
    try:
        tokens = flows.verify_login_otp(
            db,
            pending_auth_ref=req.pending_auth_ref,
            code=req.code,
            ip_address=_client_ip(request),
            user_agent=_user_agent(request),
        )
    except flows.OtpVerificationFailed:
        raise HTTPException(status_code=400, detail=_GENERIC_OTP_FAILURE)

    _issue_session_cookies(response, tokens)
    return TokenResponse(
        access_token=tokens.access_token,
        token_type="bearer",
        expires_in_minutes=tokens.access_expires_in_minutes,
    )


@app.post("/api/auth/login/resend-otp", response_model=LoginResponse)
@limiter.limit(AUTH_RATE_LIMIT)
def resend_login_otp(
    request: Request,
    req: ResendOtpRequest,
    db: Session = Depends(get_db),
):
    """Re-issue the OTP for an existing pending-auth flow.

    Enumeration-resistant at the flow layer: an unknown ref and a valid
    ref produce the same response shape. Any new code is delivered by
    email; the response only carries the same pending-ref the client
    already has.
    """
    pending = flows.resend_login_otp(
        db,
        pending_auth_ref=req.pending_auth_ref,
        ip_address=_client_ip(request),
        user_agent=_user_agent(request),
    )
    return LoginResponse(
        pending_auth_ref=pending.pending_auth_ref,
        expires_in_minutes=pending.expires_in_minutes,
        message=_GENERIC_OTP_RESEND_MESSAGE,
    )


@app.post("/api/auth/refresh", response_model=TokenResponse)
@limiter.limit(REFRESH_RATE_LIMIT)
def refresh(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Rotate the refresh token and issue a new access token.

    The refresh token is read exclusively from the HttpOnly cookie.
    Failure paths return the JSONResponse built by
    `_session_failure_response` so the session cookies are cleared in
    the actual HTTP response (see the helper's docstring for why raising
    HTTPException would lose those headers).
    """
    raw_refresh = request.cookies.get(settings.auth_refresh_cookie_name)
    if not raw_refresh:
        return _session_failure_response(request)

    # CSRF runs only after a session is claimed, so an unauthenticated
    # client gets 401 (no session) rather than 403.
    verify_csrf(request)

    try:
        tokens = flows.refresh_tokens(
            db,
            raw_refresh_token=raw_refresh,
            ip_address=_client_ip(request),
            user_agent=_user_agent(request),
        )
    except flows.SessionExpired:
        return _session_failure_response(request)

    _issue_session_cookies(response, tokens)
    return TokenResponse(
        access_token=tokens.access_token,
        token_type="bearer",
        expires_in_minutes=tokens.access_expires_in_minutes,
    )


@app.post("/api/auth/logout", response_model=MessageResponse)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Revoke the presented refresh token and clear the session cookies.

    Idempotent from the client's perspective: whether or not a valid
    refresh cookie was present, the response clears both cookies and
    returns success. When a cookie IS present, the server-side row is
    revoked before the response is built.

    The CSRF check is enforced only when a session cookie is present —
    a client with no session gets a clean success response rather than
    a CSRF error.
    """
    raw_refresh = request.cookies.get(settings.auth_refresh_cookie_name)
    if raw_refresh:
        verify_csrf(request)
        flows.logout(db, raw_refresh_token=raw_refresh)
    _clear_session_cookies(response)
    return MessageResponse(message=_GENERIC_LOGOUT_MESSAGE)


@app.post("/api/auth/logout-all", response_model=MessageResponse)
def logout_all(
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Revoke every active refresh session for the authenticated user.

    Requires a valid access token. Access tokens themselves remain
    valid until expiry — the locked architecture is short-lived access
    plus a server-side revocable refresh layer, not a global
    access-token denylist. The current refresh cookie is cleared as
    part of the response.
    """
    flows.logout_all_devices(db, user=current_user)
    _clear_session_cookies(response)
    return MessageResponse(message=_GENERIC_LOGOUT_ALL_MESSAGE)


@app.post("/api/auth/password-reset/request", response_model=MessageResponse)
@limiter.limit(AUTH_RATE_LIMIT)
def password_reset_request(
    request: Request,
    req: PasswordResetRequestSchema,
    db: Session = Depends(get_db),
):
    """Request a password-reset email.

    Enumeration-resistant: identical response whether the email exists
    or not. No email is sent for unknown addresses (handled inside the
    flow layer). The reset token is never returned in the response.
    """
    flows.request_password_reset(
        db,
        email=str(req.email),
        ip_address=_client_ip(request),
        user_agent=_user_agent(request),
    )
    return MessageResponse(message=_GENERIC_RESET_REQUEST_MESSAGE)


@app.post("/api/auth/password-reset/complete", response_model=MessageResponse)
@limiter.limit(AUTH_RATE_LIMIT)
def password_reset_complete(
    request: Request,
    req: PasswordResetCompleteSchema,
    db: Session = Depends(get_db),
):
    """Complete a password reset with the token from the reset email.

    On success: the password is updated via the existing bcrypt path,
    every refresh session for the user is revoked, and the failed-login
    / lockout state is cleared. The user must sign in again.

    The token is presented by the user, so a specific "invalid or
    expired" error does not reveal account existence.
    """
    try:
        flows.complete_password_reset(
            db,
            raw_token=req.token,
            new_password=req.new_password,
            ip_address=_client_ip(request),
            user_agent=_user_agent(request),
        )
    except flows.InvalidOrExpiredToken:
        raise HTTPException(status_code=400, detail=_GENERIC_TOKEN_FAILURE)
    return MessageResponse(message=_GENERIC_RESET_COMPLETE_MESSAGE)


# ---------------------------------------------------------------------------
# Current user context (unchanged behaviour, unchanged dependency)
# ---------------------------------------------------------------------------
@app.get("/api/auth/me", response_model=UserOut)
def me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the authenticated user's context: identity, application
    roles, and organization memberships.

    Uses the existing JWT dependency. A pending-auth reference is not a
    JWT and will fail decoding here — the pending-auth credential cannot
    be used to authenticate any authenticated endpoint.
    """
    return _build_user_out(db, current_user)


@app.get("/api/auth/settings", response_model=UserOut)
def account_settings(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _build_user_out(db, current_user)


@app.patch("/api/auth/settings", response_model=UserOut)
def update_account_settings(
    req: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    updated = auth_service.update_profile(
        db, current_user, req.name, current_user.profile_picture_url,
    )
    return _build_user_out(db, updated)

# ---------------------------------------------------------------------------
# Profile picture handling
# ---------------------------------------------------------------------------
_PROFILE_PICTURE_MAX_BYTES = 5 * 1024 * 1024
_PROFILE_PICTURE_ALLOWED_CONTENT_TYPES = frozenset({
    "image/jpeg", "image/png", "image/gif", "image/webp",
})
_PROFILE_PICTURE_ALLOWED_SUFFIXES = frozenset({
    ".jpg", ".jpeg", ".png", ".gif", ".webp",
})
_PROFILE_PICTURE_CONTENT_TYPE_BY_SUFFIX = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def _extract_profile_picture_filename(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    filename = url.rsplit("/", 1)[-1]
    return filename or None


@app.post("/api/auth/profile-picture", response_model=UserOut)
def upload_profile_picture(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not settings.object_storage_configured:
        raise HTTPException(
            status_code=503,
            detail=(
                "Profile picture upload isn't available - object storage "
                "isn't configured on this server."
            ),
        )

    if file.content_type not in _PROFILE_PICTURE_ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=415,
            detail="Profile picture must be a supported image",
        )

    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in _PROFILE_PICTURE_ALLOWED_SUFFIXES:
        raise HTTPException(
            status_code=415,
            detail="Profile picture must be a supported image",
        )

    content = file.file.read(_PROFILE_PICTURE_MAX_BYTES + 1)
    if len(content) > _PROFILE_PICTURE_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Profile picture exceeds the 5MB limit",
        )

    old_filename = _extract_profile_picture_filename(
        current_user.profile_picture_url
    )

    filename = f"{uuid_lib.uuid4().hex}{suffix}"
    storage_key = object_storage.make_profile_picture_key(filename)
    content_type = (
        _PROFILE_PICTURE_CONTENT_TYPE_BY_SUFFIX.get(suffix)
        or file.content_type
        or "application/octet-stream"
    )

    try:
        object_storage.upload_bytes(storage_key, content, content_type)
    except ObjectStorageError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Upload to storage failed: {e}",
        )

    try:
        user = auth_service.update_profile(
            db,
            current_user,
            current_user.name,
            f"/api/auth/profile-picture/{filename}",
        )
    except Exception:
        try:
            object_storage.delete_object(storage_key)
        except Exception:  # noqa: BLE001
            logger.warning(
                "Failed to roll back profile picture object after DB failure",
                storage_key=storage_key,
            )
        raise

    if old_filename:
        try:
            object_storage.delete_object(
                object_storage.make_profile_picture_key(old_filename)
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "Failed to delete previous profile picture from storage",
                storage_key=old_filename,
                error=str(e),
            )

    return _build_user_out(db, user)


@app.get("/api/auth/profile-picture/{filename}")
def get_profile_picture(filename: str):
    if (
        not filename
        or Path(filename).name != filename
        or "/" in filename
        or "\\" in filename
    ):
        raise HTTPException(status_code=404, detail="Profile picture not found")

    if not settings.object_storage_configured:
        raise HTTPException(status_code=404, detail="Profile picture not found")

    try:
        content = object_storage.download_bytes(
            object_storage.make_profile_picture_key(filename)
        )
    except ObjectStorageError:
        raise HTTPException(status_code=404, detail="Profile picture not found")

    suffix = Path(filename).suffix.lower()
    media_type = _PROFILE_PICTURE_CONTENT_TYPE_BY_SUFFIX.get(
        suffix, "application/octet-stream"
    )

    return Response(
        content=content,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@app.post("/api/auth/password")
def change_account_password(
    req: PasswordChangeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not auth_service.change_password(
        db, current_user, req.current_password, req.new_password,
    ):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    return {"success": True}


@app.delete("/api/auth/account")
def delete_account(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    owned_session_ids = agent_memory.session_service.list_sessions_for_user(
        current_user.id, include_archived=True,
    )
    for session_id in owned_session_ids:
        try:
            agent_memory.session_service.delete_session(session_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "Failed to fully clean up session during account deletion",
                session_id=session_id, error=str(e),
            )

    pic_filename = _extract_profile_picture_filename(
        current_user.profile_picture_url
    )
    if pic_filename and settings.object_storage_configured:
        try:
            object_storage.delete_object(
                object_storage.make_profile_picture_key(pic_filename)
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "Failed to delete profile picture from object storage "
                "during account deletion",
                error=str(e),
            )

    db.query(Feedback).filter(Feedback.user_id == current_user.id).delete(
        synchronize_session=False,
    )
    db.delete(current_user)
    db.commit()

    return {"deleted": True}


# ---------------------------------------------------------------------------
# Health & readiness (not project-scoped)
# ---------------------------------------------------------------------------
@app.get("/health")
async def health():
    serpapi_installed = True
    try:
        import serpapi  # type: ignore
    except ImportError:
        serpapi_installed = False

    providers: List[str] = []
    try:
        llm_instance = llm_mod.get_llm()
        if getattr(llm_instance, "use_gemini", False):
            providers.append("gemini")
        if getattr(llm_instance, "groq_client", None):
            providers.append("groq")
        if getattr(llm_instance, "openai_client", None):
            providers.append("openai")
        if getattr(llm_instance, "anthropic_client", None):
            providers.append("anthropic")
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not inspect LLM providers in /health", error=str(e))

    return {
        "status": "ok",
        "llm_providers_configured": providers,
        "llm_mode": "+".join(providers) if providers else "none",
        "serpapi_installed": serpapi_installed,
        "gemini_key_present": bool(settings.gemini_api_key),
        "serpapi_key_present": bool(settings.serpapi_api_key),
    }


@app.get("/ready")
def ready():
    try:
        with db_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # noqa: BLE001
        logger.error("Readiness check failed", error=str(e))
        raise HTTPException(status_code=503, detail="Database is not reachable")
    return {"status": "ready"}


@app.get("/metrics")
def metrics(current_user: User = Depends(get_current_user)):
    return metrics_collector.get_summary()


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------
@app.get("/api/projects")
def list_projects(
    include_archived: bool = False,
    current_user: User = Depends(require_permission(Permission.PROJECT_READ)),
):
    summaries = agent_memory.session_service.list_project_summaries_for_user(
        current_user.id, include_archived=include_archived,
    )
    return {"projects": summaries}


@app.post("/api/projects/start")
def start_project(
    req: ProjectStart,
    current_user: User = Depends(require_permission(Permission.PROJECT_CREATE)),
    db: Session = Depends(get_db),
):
    if req.organization_id is not None:
        if get_membership(db, current_user.id, req.organization_id) is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        organization = (
            db.query(Organization)
            .filter(Organization.id == req.organization_id)
            .with_for_update()
            .first()
        )
        if organization is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        if organization.project_limit is not None:
            project_count = (
                db.query(SessionRecord)
                .filter(SessionRecord.organization_id == organization.id)
                .count()
            )
            if project_count >= organization.project_limit:
                raise HTTPException(
                    status_code=409,
                    detail="The organization has reached its project limit.",
                )

    result = orchestrator.start_project(
        project_name=req.project_name,
        module=req.module,
        erp_system=req.erp_system,
        initial_input=req.initial_input,
        user_id=current_user.id,
        organization_id=req.organization_id,
    )
    if not result.get('success'):
        raise HTTPException(
            status_code=500, detail=result.get('error', 'Unknown error'),
        )
    session = agent_memory.session_service.get_session(result['session_id'])
    result['next_action'] = _next_action_for(session) if session else None
    return result


@app.patch("/api/projects/{session_id}")
def rename_project(
    session_id: str,
    req: ProjectRename,
    current_user: User = Depends(require_permission(Permission.PROJECT_EDIT)),
):
    _get_owned_session(session_id, current_user)
    session = agent_memory.session_service.rename_session(session_id, req.project_name)
    return {"session_id": session_id, "project_name": session.project_name}


@app.delete("/api/projects/{session_id}")
def archive_project(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.PROJECT_EDIT)),
):
    _get_owned_session(session_id, current_user)
    archived = agent_memory.session_service.archive_session(session_id)
    if not archived:
        raise HTTPException(status_code=409, detail="Project is already archived")
    return {"session_id": session_id, "archived": True}


@app.delete("/api/projects/{session_id}/permanent")
def delete_project_permanently(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.PROJECT_DELETE)),
):
    _get_owned_session(session_id, current_user)
    deleted = agent_memory.session_service.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"session_id": session_id, "deleted": True}


from src.services import project_intelligence
from src.services import consistency_checker


# ---------------------------------------------------------------------------
# Requirements / issues / review
# ---------------------------------------------------------------------------
@app.get("/api/projects/{session_id}/requirements")
def list_requirements(
    session_id: str,
    include_history: bool = False,
    current_user: User = Depends(require_permission(Permission.REQUIREMENTS_READ)),
):
    _get_owned_session(session_id, current_user)
    return {
        "session_id": session_id,
        "requirements": project_intelligence.get_requirements(
            session_id, include_history=include_history,
        ),
    }


@app.post("/api/projects/{session_id}/review")
def submit_review_action(
    session_id: str,
    req: ReviewActionRequest,
    current_user: User = Depends(require_permission(Permission.REVIEWS_SUBMIT)),
):
    _get_owned_session(session_id, current_user)
    action_id = project_intelligence.record_review_action(
        session_id, current_user.id, req.object_type, req.object_id,
        req.action, req.note,
    )
    return {"action_id": action_id, "success": True}


@app.get("/api/projects/{session_id}/issues")
def list_issues(
    session_id: str,
    status: Optional[str] = "open",
    current_user: User = Depends(require_permission(Permission.ISSUES_READ)),
):
    _get_owned_session(session_id, current_user)
    status_arg: Any = status
    if status and "," in status:
        status_arg = [s.strip() for s in status.split(",") if s.strip()]
    return {
        "session_id": session_id,
        "issues": project_intelligence.get_issues(session_id, status_arg),
    }


@app.get("/api/projects/{session_id}/health")
def project_health(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.HEALTH_READ)),
):
    _get_owned_session(session_id, current_user)
    return project_intelligence.get_project_health(session_id)


@app.post("/api/projects/{session_id}/consistency-check")
def run_consistency_check(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.CONSISTENCY_RUN)),
):
    _get_owned_session(session_id, current_user)
    findings = consistency_checker.run_consistency_checks(session_id)
    return {
        "session_id": session_id,
        "findings_count": len(findings),
        "findings": findings,
    }


@app.post("/api/feedback")
def submit_feedback(
    req: FeedbackRequest,
    current_user: User = Depends(require_permission(Permission.FEEDBACK_SUBMIT)),
    db: Session = Depends(get_db),
):
    if req.session_id:
        _get_owned_session(req.session_id, current_user)

    feedback = Feedback(
        id=uuid_lib.uuid4().hex,
        user_id=current_user.id,
        session_id=req.session_id,
        rating=req.rating,
        comment=req.comment,
    )
    db.add(feedback)
    db.commit()
    return {"success": True, "feedback_id": feedback.id}


# ---------------------------------------------------------------------------
# Phase execution
# ---------------------------------------------------------------------------
@app.post("/api/projects/{session_id}/phase/{phase_name}/execute")
@limiter.limit(PHASE_RATE_LIMIT)
def execute_phase(
    request: Request,
    session_id: str,
    phase_name: str,
    body: Optional[PhaseExecuteRequest] = None,
    current_user: User = Depends(require_permission(Permission.PHASE_EXECUTE)),
):
    _get_owned_session(session_id, current_user)

    if phase_name not in _PHASE_EXECUTORS:
        raise HTTPException(status_code=400, detail=f"Unknown phase: {phase_name}")

    body = body or PhaseExecuteRequest()

    required = _PHASE_REQUIRED_PARAMS.get(phase_name, [])
    for field_name in required:
        value = getattr(body, field_name, None)
        if not value or (isinstance(value, str) and not value.strip()):
            raise HTTPException(
                status_code=422,
                detail=f"'{field_name}' is required to execute the {phase_name} phase.",
            )

    kwargs: Dict[str, Any] = {'session_id': session_id}
    if phase_name == 'requirements':
        kwargs['stakeholder_input'] = body.stakeholder_input
    elif phase_name == 'process_mapping':
        kwargs['process_name'] = body.process_name
        kwargs['current_state'] = body.current_state
    elif phase_name == 'qa_testing':
        kwargs['scope'] = body.scope or "comprehensive"
    elif phase_name == 'uat_testing':
        kwargs['user_roles'] = body.user_roles
    elif phase_name == 'training':
        kwargs['process_name'] = body.process_name
        kwargs['user_roles'] = body.user_roles

    result = _PHASE_EXECUTORS[phase_name](**kwargs)

    if not result.get('success'):
        error_text = result.get('error', 'Unknown error')
        status = _map_phase_error_to_status(error_text)
        raise HTTPException(status_code=status, detail=error_text)

    return result


@app.get("/api/projects/{session_id}/status")
def project_status(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.PROJECT_READ)),
):
    _get_owned_session(session_id, current_user)
    return orchestrator.get_project_status(session_id)


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
def _collect_session_documents(session_id: str) -> List[Dict[str, str]]:
    db = SessionLocal()
    try:
        from src.db.models import GeneratedDocument
        records = (
            db.query(GeneratedDocument)
            .filter(GeneratedDocument.session_id == session_id)
            .all()
        )
        return [
            {'phase': r.phase, 'label': r.label, 'path': r.filename}
            for r in records
        ]
    finally:
        db.close()


@app.get("/api/projects/{session_id}/documents")
def list_documents(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.DOCUMENTS_READ)),
):
    _get_owned_session(session_id, current_user)
    docs = _collect_session_documents(session_id)
    return {
        'session_id': session_id,
        'documents': [
            {
                'phase': d['phase'],
                'label': d['label'],
                'filename': os.path.basename(d['path']),
            }
            for d in docs
        ],
    }


@app.post("/api/projects/{session_id}/report")
@limiter.limit(REPORT_RATE_LIMIT)
def generate_project_report(
    request: Request,
    session_id: str,
    current_user: User = Depends(require_permission(Permission.DOCUMENTS_GENERATE)),
):
    _get_owned_session(session_id, current_user)
    try:
        filepath = doc_generator.generate_project_report(session_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"session_id": session_id, "filename": os.path.basename(filepath)}


@app.get("/api/projects/{session_id}/messages")
def get_messages(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.PROJECT_READ)),
):
    session = _get_owned_session(session_id, current_user)
    return {"session_id": session_id, "messages": session.conversation_history}


@app.get("/api/projects/{session_id}/documents/{filename}")
def download_document(
    session_id: str,
    filename: str,
    current_user: User = Depends(require_permission(Permission.DOCUMENTS_READ)),
):
    _get_owned_session(session_id, current_user)

    db = SessionLocal()
    try:
        from src.db.models import GeneratedDocument

        requested = (
            db.query(GeneratedDocument)
            .filter(
                GeneratedDocument.session_id == session_id,
                GeneratedDocument.filename == filename,
            )
            .first()
        )
        if not requested:
            raise HTTPException(
                status_code=404,
                detail="Document not found for this session",
            )

        requested_phase = requested.phase
        requested_label = requested.label

        current_rows = (
            db.query(GeneratedDocument)
            .filter(
                GeneratedDocument.session_id == session_id,
                GeneratedDocument.phase == requested_phase,
                GeneratedDocument.label == requested_label,
                GeneratedDocument.is_current.is_(True),
            )
            .limit(2)
            .all()
        )
    finally:
        db.close()

    if not current_rows:
        logger.warning(
            "Generated document requested but no current artifact exists",
            session_id=session_id,
            requested_filename=filename,
            phase=requested_phase,
            label=requested_label,
        )
        raise HTTPException(
            status_code=404,
            detail="Document not found for this session",
        )

    if len(current_rows) > 1:
        logger.error(
            "Multiple current artifacts for the same logical document identity",
            session_id=session_id,
            requested_filename=filename,
            phase=requested_phase,
            label=requested_label,
            current_row_ids=[r.id for r in current_rows],
        )
        raise HTTPException(
            status_code=500,
            detail=(
                "Document integrity violation: multiple current artifacts "
                "exist for this document identity."
            ),
        )

    current = current_rows[0]

    audit_db = SessionLocal()
    try:
        record_project_document_action(
            audit_db,
            session_id=session_id,
            actor_user_id=current_user.id,
            action="document.downloaded",
            document_id=current.id,
            filename=current.filename,
        )
        audit_db.commit()
    except Exception:
        audit_db.rollback()
        raise
    finally:
        audit_db.close()

    logger.info(
        "Serving current generated document",
        session_id=session_id,
        requested_filename=filename,
        served_filename=current.filename,
        phase=current.phase,
        label=current.label,
        document_id=current.id,
        redirected=current.filename != filename,
    )

    return Response(
        content=current.content,
        media_type=current.content_type,
        headers=_attachment_headers(current.filename),
    )


# ---------------------------------------------------------------------------
# Uploaded project documents
# ---------------------------------------------------------------------------
def _require_project_upload_read(
    session_id: str, current_user: User, db: Session,
) -> None:
    if not is_project_member(db, session_id, current_user.id):
        raise HTTPException(status_code=404, detail="Project not found")
    role_can_read = (
        Permission.UPLOADS_READ
        in effective_permissions(get_user_roles(db, current_user.id))
    )
    grant_can_read = user_has_artifact_access(
        db,
        session_id,
        current_user.id,
        ArtifactType.UPLOADED_DOCUMENTS,
    )
    if not role_can_read and not grant_can_read:
        raise HTTPException(status_code=404, detail="Project not found")


@app.post("/api/projects/{session_id}/uploads")
@limiter.limit(UPLOAD_RATE_LIMIT)
async def upload_project_document(
    request: Request,
    session_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(require_permission(Permission.UPLOADS_WRITE)),
):
    project = _get_owned_session(session_id, current_user)

    if not settings.object_storage_configured:
        raise HTTPException(
            status_code=503,
            detail=(
                "File upload isn't available yet - object storage isn't "
                "configured on this server."
            ),
        )

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    content = await _read_upload_bounded(file, max_bytes)

    try:
        filename, content_type = validate_document_upload(
            file.filename, file.content_type, content,
        )
        extracted = extract_document_text(filename, content)
    except UnsupportedFileType as e:
        raise HTTPException(status_code=415, detail=str(e))

    doc_id = uuid_lib.uuid4().hex
    storage_key = object_storage.make_artifact_storage_key(
        project.organization_id or project.user_id or current_user.id,
        session_id,
        Path(filename).suffix,
    )

    try:
        await run_in_threadpool(
            object_storage.upload_bytes, storage_key, content, content_type,
        )
    except ObjectStorageNotConfigured as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ObjectStorageError as e:
        raise HTTPException(status_code=502, detail=f"Upload to storage failed: {e}")

    db = SessionLocal()
    try:
        record = ProjectDocument(
            id=doc_id,
            session_id=session_id,
            user_id=current_user.id,
            filename=filename,
            storage_key=storage_key,
            content_type=content_type,
            size_bytes=len(content),
            extracted_text_chars=len(extracted),
        )
        db.add(record)
        record_project_document_action(
            db,
            session_id=session_id,
            actor_user_id=current_user.id,
            action="document.uploaded",
            document_id=doc_id,
            filename=filename,
        )
        db.commit()
    except Exception:
        try:
            await run_in_threadpool(object_storage.delete_object, storage_key)
        except Exception:  # noqa: BLE001
            logger.warning(
                "Failed to roll back storage object after DB failure",
                storage_key=storage_key,
            )
        raise
    finally:
        db.close()

    if extracted:
        agent_memory.remember(
            session_id,
            key=f"upload_{doc_id}",
            content=extracted,
            category="uploaded_document",
            tags=["uploaded", Path(filename).suffix.lstrip(".").lower()],
            importance=1.0,
        )

    return {
        "id": doc_id,
        "filename": filename,
        "size_bytes": len(content),
        "extracted_text_chars": len(extracted),
    }


@app.get("/api/projects/{session_id}/uploads")
def list_project_documents(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_project_upload_read(session_id, current_user, db)
    records = (
        db.query(ProjectDocument)
        .filter(ProjectDocument.session_id == session_id)
        .order_by(ProjectDocument.uploaded_at.desc())
        .all()
    )
    return {
        "session_id": session_id,
        "documents": [
            {
                "id": r.id,
                "filename": r.filename,
                "content_type": r.content_type,
                "size_bytes": r.size_bytes,
                "extracted_text_chars": r.extracted_text_chars,
                "uploaded_at": r.uploaded_at.isoformat(),
                "uploaded_by_user_id": r.user_id,
            }
            for r in records
        ],
    }


@app.get("/api/projects/{session_id}/uploads/{document_id}/download")
def download_project_document(
    session_id: str,
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_project_upload_read(session_id, current_user, db)
    record = (
        db.query(ProjectDocument)
        .filter(
            ProjectDocument.session_id == session_id,
            ProjectDocument.id == document_id,
        )
        .first()
    )

    if not record:
        raise HTTPException(status_code=404, detail="Document not found for this session")

    try:
        download_url = object_storage.presigned_get_url(
            record.storage_key, record.filename, record.content_type, 300,
        )
    except ObjectStorageNotConfigured as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ObjectStorageError as e:
        raise HTTPException(status_code=502, detail=f"Could not create download URL: {e}")

    record_project_document_action(
        db,
        session_id=session_id,
        actor_user_id=current_user.id,
        action="document.downloaded",
        document_id=record.id,
        filename=record.filename,
    )
    db.commit()
    return {"url": download_url, "expires_in": 300}


@app.delete("/api/projects/{session_id}/uploads/{document_id}")
def delete_project_document(
    session_id: str,
    document_id: str,
    current_user: User = Depends(require_permission(Permission.UPLOADS_WRITE)),
):
    _get_owned_session(session_id, current_user)

    db = SessionLocal()
    try:
        record = (
            db.query(ProjectDocument)
            .filter(
                ProjectDocument.session_id == session_id,
                ProjectDocument.id == document_id,
            )
            .first()
        )
        if not record:
            raise HTTPException(status_code=404, detail="Document not found for this session")

        storage_key = record.storage_key
        record_project_document_action(
            db,
            session_id=session_id,
            actor_user_id=current_user.id,
            action="document.deleted",
            document_id=record.id,
            filename=record.filename,
        )
        try:
            object_storage.delete_object(storage_key)
        except ObjectStorageNotConfigured as e:
            raise HTTPException(status_code=503, detail=str(e))
        except ObjectStorageError as e:
            raise HTTPException(status_code=502, detail=f"Could not delete stored document: {e}")
        db.delete(record)
        db.commit()
    finally:
        db.close()

    try:
        agent_memory.project_memory.delete_memory(session_id, f"upload_{document_id}")
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "Failed to delete memory entry for deleted upload",
            document_id=document_id, error=str(e),
        )

    return {"id": document_id, "deleted": True}


@app.get("/api/projects/{session_id}/uploads/config")
def project_upload_config(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.UPLOADS_WRITE)),
):
    _get_owned_session(session_id, current_user)
    return {
        "max_upload_size_mb": settings.max_upload_size_mb,
        "extensions": sorted(SUPPORTED_EXTENSIONS),
    }


@app.put("/api/projects/{session_id}/uploads/{document_id}")
@limiter.limit(UPLOAD_RATE_LIMIT)
async def replace_project_document(
    request: Request,
    session_id: str,
    document_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(require_permission(Permission.UPLOADS_WRITE)),
):
    project = _get_owned_session(session_id, current_user)
    db = SessionLocal()
    try:
        record = (
            db.query(ProjectDocument)
            .filter(
                ProjectDocument.session_id == session_id,
                ProjectDocument.id == document_id,
            )
            .first()
        )
        if record is None:
            raise HTTPException(status_code=404, detail="Document not found for this session")
        previous_key = record.storage_key

        max_bytes = settings.max_upload_size_mb * 1024 * 1024
        content = await _read_upload_bounded(file, max_bytes)
        try:
            filename, content_type = validate_document_upload(
                file.filename, file.content_type, content,
            )
            extracted = extract_document_text(filename, content)
        except UnsupportedFileType as e:
            raise HTTPException(status_code=415, detail=str(e))

        if not settings.object_storage_configured:
            raise HTTPException(
                status_code=503,
                detail="File upload isn't available because object storage isn't configured.",
            )
        storage_key = object_storage.make_artifact_storage_key(
            project.organization_id or project.user_id or current_user.id,
            session_id,
            Path(filename).suffix,
        )
        try:
            await run_in_threadpool(
                object_storage.upload_bytes, storage_key, content, content_type,
            )
        except ObjectStorageError as e:
            raise HTTPException(status_code=502, detail=f"Upload to storage failed: {e}")

        record.filename = filename
        record.storage_key = storage_key
        record.content_type = content_type
        record.size_bytes = len(content)
        record.extracted_text_chars = len(extracted)
        record.user_id = current_user.id
        record_project_document_action(
            db,
            session_id=session_id,
            actor_user_id=current_user.id,
            action="document.replaced",
            document_id=record.id,
            filename=record.filename,
        )
        try:
            db.commit()
        except Exception:
            db.rollback()
            try:
                await run_in_threadpool(object_storage.delete_object, storage_key)
            except ObjectStorageError:
                logger.warning("Failed to clean up replaced upload after database failure")
            raise

        try:
            await run_in_threadpool(object_storage.delete_object, previous_key)
        except ObjectStorageError as e:
            logger.error("Could not remove previous object after replacement", error=str(e))
            raise HTTPException(status_code=502, detail="Replacement saved but old object cleanup failed.")

        if extracted:
            agent_memory.remember(
                session_id,
                key=f"upload_{document_id}",
                content=extracted,
                category="uploaded_document",
                tags=["uploaded", Path(filename).suffix.lstrip(".").lower()],
                importance=1.0,
            )
        else:
            agent_memory.project_memory.delete_memory(
                session_id, f"upload_{document_id}",
            )
        return {
            "id": record.id,
            "filename": record.filename,
            "size_bytes": record.size_bytes,
            "extracted_text_chars": record.extracted_text_chars,
        }
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Structured project data (process steps, decisions, tests, training)
# ---------------------------------------------------------------------------
@app.get("/api/projects/{session_id}/process-steps")
def list_process_steps(
    session_id: str,
    process_name: Optional[str] = None,
    include_history: bool = False,
    current_user: User = Depends(require_permission(Permission.PROCESS_STEPS_READ)),
):
    _get_owned_session(session_id, current_user)
    return {
        "session_id": session_id,
        "process_steps": project_intelligence.get_process_steps(
            session_id, process_name, include_history,
        ),
    }


@app.get("/api/projects/{session_id}/solution-decisions")
def list_solution_decisions(
    session_id: str,
    decision_type: Optional[str] = None,
    stage: Optional[str] = None,
    include_history: bool = False,
    current_user: User = Depends(require_permission(Permission.SOLUTION_READ)),
):
    _get_owned_session(session_id, current_user)
    return {
        "session_id": session_id,
        "solution_decisions": project_intelligence.get_solution_decisions(
            session_id, decision_type, stage=stage, include_history=include_history,
        ),
    }


@app.get("/api/projects/{session_id}/test-cases")
def list_test_cases(
    session_id: str,
    test_type: Optional[str] = None,
    include_history: bool = False,
    needs_retest: Optional[bool] = None,
    status: Optional[str] = None,
    current_user: User = Depends(require_permission(Permission.TESTING_READ)),
):
    _get_owned_session(session_id, current_user)
    status_arg: Any = status
    if status and "," in status:
        status_arg = [s.strip() for s in status.split(",") if s.strip()]
    return {
        "session_id": session_id,
        "test_cases": project_intelligence.get_test_cases(
            session_id, test_type, needs_retest, status_arg,
        ),
    }


@app.post("/api/projects/{session_id}/test-cases/{test_case_id}/mark-retested")
def mark_test_case_retested(
    session_id: str,
    test_case_id: str,
    current_user: User = Depends(require_permission(Permission.TESTING_WRITE)),
):
    _get_owned_session(session_id, current_user)
    ok = project_intelligence.mark_test_case_retested(session_id, test_case_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Test case not found for this session")
    return {"success": True}


@app.get("/api/projects/{session_id}/training-steps")
def list_training_steps(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.TRAINING_READ)),
):
    _get_owned_session(session_id, current_user)
    return {
        "session_id": session_id,
        "training_steps": project_intelligence.get_training_steps(session_id),
    }


@app.get("/api/projects/{session_id}/coverage-gaps")
def coverage_gaps(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.HEALTH_READ)),
):
    _get_owned_session(session_id, current_user)
    return {
        "session_id": session_id,
        **project_intelligence.get_coverage_gaps(session_id),
    }


# ---------------------------------------------------------------------------
# Revisions & baselines
# ---------------------------------------------------------------------------
@app.post("/api/projects/{session_id}/requirements/{requirement_id}/revise")
def revise_requirement(
    session_id: str,
    requirement_id: str,
    req: RequirementReviseRequest,
    current_user: User = Depends(require_permission(Permission.REQUIREMENTS_REVISE)),
):
    _get_owned_session(session_id, current_user)
    try:
        new_id = project_intelligence.revise_requirement(
            session_id, requirement_id, req.model_dump(exclude_none=True),
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"new_requirement_id": new_id}


@app.get("/api/projects/{session_id}/requirements/{lineage_id}/history")
def requirement_history(
    session_id: str,
    lineage_id: str,
    current_user: User = Depends(require_permission(Permission.REQUIREMENTS_READ)),
):
    _get_owned_session(session_id, current_user)
    return {"history": project_intelligence.get_requirement_history(session_id, lineage_id)}


@app.post("/api/projects/{session_id}/solution-decisions/{decision_id}/actual")
def record_actual_solution(
    session_id: str,
    decision_id: str,
    req: SolutionActualRequest,
    current_user: User = Depends(require_permission(Permission.SOLUTION_RECORD_ACTUAL)),
):
    _get_owned_session(session_id, current_user)
    try:
        new_id = project_intelligence.record_actual_solution(
            session_id, decision_id, req.description, req.component, req.rationale,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"new_decision_id": new_id}


@app.get("/api/projects/{session_id}/solution-decisions/{lineage_id}/history")
def solution_decision_history(
    session_id: str,
    lineage_id: str,
    current_user: User = Depends(require_permission(Permission.SOLUTION_READ)),
):
    _get_owned_session(session_id, current_user)
    return {"history": project_intelligence.get_solution_decision_history(session_id, lineage_id)}


@app.post("/api/projects/{session_id}/process-steps/{step_id}/revise")
def revise_process_step(
    session_id: str,
    step_id: str,
    req: ProcessStepReviseRequest,
    current_user: User = Depends(require_permission(Permission.PROCESS_STEPS_REVISE)),
):
    _get_owned_session(session_id, current_user)
    try:
        new_id = project_intelligence.revise_process_step(
            session_id, step_id, req.model_dump(exclude_none=True),
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"new_step_id": new_id}


@app.get("/api/projects/{session_id}/process-steps/{lineage_id}/history")
def process_step_history(
    session_id: str,
    lineage_id: str,
    current_user: User = Depends(require_permission(Permission.PROCESS_STEPS_READ)),
):
    _get_owned_session(session_id, current_user)
    return {"history": project_intelligence.get_process_step_history(session_id, lineage_id)}


@app.post("/api/projects/{session_id}/test-cases/{test_case_id}/report-failure")
def report_test_failure(
    session_id: str,
    test_case_id: str,
    req: TestFailureRequest,
    current_user: User = Depends(require_permission(Permission.TESTING_WRITE)),
):
    _get_owned_session(session_id, current_user)
    issue_id = project_intelligence.record_test_failure(
        session_id, test_case_id, req.classification, req.description,
    )
    return {"issue_id": issue_id}


@app.get("/api/projects/{session_id}/test-failures")
def list_test_failures(
    session_id: str,
    classification: Optional[str] = None,
    current_user: User = Depends(require_permission(Permission.TESTING_READ)),
):
    _get_owned_session(session_id, current_user)
    return {"test_failures": project_intelligence.get_test_failures(session_id, classification)}

# ---------------------------------------------------------------------------
# Developer completion / consultant confirm-reopen workflow (Phase 2.5 D2)
# ---------------------------------------------------------------------------
class ReopenRequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=2_000)


def _map_workflow_error(e: ValueError) -> HTTPException:
    """A state or ownership violation maps to 409 for a state mismatch,
    404 for a missing/mismatched row. Callers raise ValueError with a
    message that names the situation; this helper does not guess."""
    msg = str(e)
    if "not found" in msg.lower():
        return HTTPException(status_code=404, detail=msg)
    return HTTPException(status_code=409, detail=msg)


@app.post("/api/projects/{session_id}/issues/{issue_id}/developer-complete")
def issue_developer_complete(
    session_id: str,
    issue_id: str,
    current_user: User = Depends(require_permission(Permission.ISSUES_WRITE)),
):
    _get_owned_session(session_id, current_user)
    try:
        rid = project_intelligence.mark_issue_developer_complete(
            session_id, issue_id, current_user.id,
        )
    except ValueError as e:
        raise _map_workflow_error(e)
    return {"review_action_id": rid, "success": True}


@app.post("/api/projects/{session_id}/issues/{issue_id}/confirm")
def issue_confirm(
    session_id: str,
    issue_id: str,
    current_user: User = Depends(require_permission(Permission.REVIEWS_SUBMIT)),
):
    _get_owned_session(session_id, current_user)
    try:
        rid = project_intelligence.confirm_issue_resolved(
            session_id, issue_id, current_user.id,
        )
    except ValueError as e:
        raise _map_workflow_error(e)
    return {"review_action_id": rid, "success": True}


@app.post("/api/projects/{session_id}/issues/{issue_id}/reopen")
def issue_reopen(
    session_id: str,
    issue_id: str,
    req: ReopenRequest,
    current_user: User = Depends(require_permission(Permission.REVIEWS_SUBMIT)),
):
    _get_owned_session(session_id, current_user)
    try:
        rid = project_intelligence.reopen_issue(
            session_id, issue_id, current_user.id, req.note,
        )
    except ValueError as e:
        raise _map_workflow_error(e)
    return {"review_action_id": rid, "success": True}


@app.post("/api/projects/{session_id}/test-cases/{test_case_id}/developer-complete")
def test_case_developer_complete(
    session_id: str,
    test_case_id: str,
    current_user: User = Depends(require_permission(Permission.TESTING_WRITE)),
):
    _get_owned_session(session_id, current_user)
    try:
        rid = project_intelligence.mark_test_case_developer_complete(
            session_id, test_case_id, current_user.id,
        )
    except ValueError as e:
        raise _map_workflow_error(e)
    return {"review_action_id": rid, "success": True}


@app.post("/api/projects/{session_id}/test-cases/{test_case_id}/confirm")
def test_case_confirm(
    session_id: str,
    test_case_id: str,
    current_user: User = Depends(require_permission(Permission.REVIEWS_SUBMIT)),
):
    _get_owned_session(session_id, current_user)
    try:
        rid = project_intelligence.confirm_test_case_resolved(
            session_id, test_case_id, current_user.id,
        )
    except ValueError as e:
        raise _map_workflow_error(e)
    return {"review_action_id": rid, "success": True}


@app.post("/api/projects/{session_id}/test-cases/{test_case_id}/reopen")
def test_case_reopen(
    session_id: str,
    test_case_id: str,
    req: ReopenRequest,
    current_user: User = Depends(require_permission(Permission.REVIEWS_SUBMIT)),
):
    _get_owned_session(session_id, current_user)
    try:
        rid = project_intelligence.reopen_test_case(
            session_id, test_case_id, current_user.id, req.note,
        )
    except ValueError as e:
        raise _map_workflow_error(e)
    return {"review_action_id": rid, "success": True}

@app.post("/api/projects/{session_id}/baselines")
def create_baseline(
    session_id: str,
    req: BaselineCreateRequest,
    current_user: User = Depends(require_permission(Permission.BASELINES_CREATE)),
):
    _get_owned_session(session_id, current_user)
    baseline_id = project_intelligence.create_baseline(
        session_id, current_user.id, req.label, req.notes, req.decision_ids,
    )
    return {"baseline_id": baseline_id}


@app.get("/api/projects/{session_id}/baselines")
def list_baselines(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.PROJECT_READ)),
):
    _get_owned_session(session_id, current_user)
    return {"baselines": project_intelligence.get_baselines(session_id)}


@app.get("/api/projects/{session_id}/baselines/active")
def active_baseline(
    session_id: str,
    current_user: User = Depends(require_permission(Permission.PROJECT_READ)),
):
    _get_owned_session(session_id, current_user)
    baseline = project_intelligence.get_active_baseline(session_id)
    if not baseline:
        raise HTTPException(status_code=404, detail="No active baseline for this project")
    return baseline

# ---------------------------------------------------------------------------
# ERP User requests (consultant view)
# ---------------------------------------------------------------------------
from src.services import erp_user_requests as _erp_user_requests_svc  # noqa: E402


@app.get("/api/projects/{session_id}/erp-user-requests")
def list_erp_user_requests(
    session_id: str,
    status: Optional[str] = "open",
    current_user: User = Depends(require_permission(Permission.ISSUES_READ)),
    db: Session = Depends(get_db),
):
    _get_owned_session(session_id, current_user)
    rows = _erp_user_requests_svc.list_for_project(
        db, session_id, status=status,
    )
    return {
        "session_id": session_id,
        "requests": [
            {
                "id": r.id,
                "request_type": r.request_type,
                "subject": r.subject,
                "body": r.body,
                "status": r.status,
                "created_by_user_id": r.created_by_user_id,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
                "resolved_by_user_id": r.resolved_by_user_id,
            }
            for r in rows
        ],
    }


@app.post("/api/projects/{session_id}/erp-user-requests/{request_id}/resolve")
def resolve_erp_user_request(
    session_id: str,
    request_id: str,
    current_user: User = Depends(require_permission(Permission.ISSUES_READ)),
    db: Session = Depends(get_db),
):
    _get_owned_session(session_id, current_user)
    row = _erp_user_requests_svc.get_request(db, request_id, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Request not found")
    resolved = _erp_user_requests_svc.resolve_request(
        db, request=row, resolved_by_user_id=current_user.id,
    )
    db.commit()
    return {"id": request_id, "resolved": bool(resolved)}

# ---------------------------------------------------------------------------
# Case-study view (Business Development)
# ---------------------------------------------------------------------------
@app.get("/api/projects/{session_id}/case-study")
def project_case_study(
    session_id: str,
    current_user: User = Depends(
        require_permission(Permission.OPPORTUNITY_CASE_STUDY_READ)
    ),
    db: Session = Depends(get_db),
):
    """Read-only summary of a converted project, for Business Developments.

    Authorization:
      * OPPORTUNITY_CASE_STUDY_READ is required (Business Development only).
      * The project must be organization-owned and the caller must be a
        member of the owning organization. Personal projects are
        rejected (a case-study is an org-level concept).
      * 404 for any failure - unknown project, personal project,
        non-member - matching the enumeration-resistant pattern.

    Returns no workspace data: no process steps, no solution decisions,
    no test cases, no issues. Only the outcome summary.
    """
    session = db.get(SessionRecord, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if session.organization_id is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if get_membership(db, current_user.id, session.organization_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")

    # Strict Opportunity-to-Project relationship. The
    # case-study view is only for projects that were converted from an
    # Opportunity via Mark-as-Won. `Opportunity.converted_session_id`
    # is unique, so this is a single indexed lookup. 404 for projects
    # created outside that flow - the caller cannot distinguish "project
    # does not exist", "project is personal", "not a member", and
    # "project was not created from an Opportunity".
    from src.db.models import Opportunity
    converted_from = (
        db.query(Opportunity)
        .filter(Opportunity.converted_session_id == session_id)
        .first()
    )
    if converted_from is None:
        raise HTTPException(status_code=404, detail="Project not found")

    requirements = project_intelligence.get_requirements(session_id) or []
    by_status: Dict[str, int] = {}
    for r in requirements:
        s = r.get("status") or "unknown"
        by_status[s] = by_status.get(s, 0) + 1

    generated = _collect_session_documents(session_id)

    return {
        "session_id": session_id,
        "project_name": session.project_name,
        "module": session.module,
        "erp_system": session.erp_system,
        "current_phase": session.current_phase,
        "completed_phases": list(getattr(session, "completed_phases", []) or []),
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "last_updated": (
            session.updated_at.isoformat() if session.updated_at else None
        ),
        "requirements": {
            "total": len(requirements),
            "by_status": by_status,
        },
        "deliverables": [
            {"phase": d["phase"], "label": d["label"],
             "filename": os.path.basename(d["path"])}
            for d in generated
        ],
    }

# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------
def _chat_response(
    answer: str,
    llm_mode: str,
    success: bool = True,
    session_id: Optional[str] = None,
):
    return {
        'success': success,
        'answer': answer,
        'llm_mode': llm_mode,
        'session_id': session_id,
    }


_GREETING_PATTERN = re.compile(
    r"^(?:hi|hello|hey|good (?:morning|afternoon|evening)|"
    r"thanks|thank you|thx|ok|okay|sure|got it|cool|nice)[.!?]?$",
    re.IGNORECASE,
)


def classify_intent(
    llm_instance, message: str, has_session: bool,
) -> ChatIntentDecision:
    stripped = (message or "").strip()
    if not stripped or _GREETING_PATTERN.match(stripped):
        return ChatIntentDecision(intent=ChatIntent.ASK_QUESTION)

    prompt = f"""Classify this user message into exactly one intent.

Message: "{message}"
User currently has an active project session: {has_session}

Intents:
- start_project: user explicitly wants to begin a new ERP project (e.g. "start a new project called X", "let's begin implementation for Y"). If they mention a specific ERP system (SAP, Oracle, Dynamics 365, NetSuite, Odoo, Infor, Workday) or module (e.g. FI, MM, SD, HCM, financials), extract them into module/erp_system. Leave them unset if not mentioned.
- run_phase: user explicitly wants to execute a specific workflow phase on their CURRENT project. Only valid if a session already exists. Phase must be one of: requirements, process_mapping, solution_design, qa_testing, uat_testing, training
- generate_training: user explicitly wants training materials or a user guide generated as a document
- ask_question: anything else - general questions, discussion, or requests for information, even if they mention topics like "training" or "requirements" without asking to generate or run something

Default to ask_question whenever the message is ambiguous, conversational, or informational rather than a direct command."""

    try:
        response = llm_instance.generate_content(
            prompt,
            generation_config={
                'response_schema': ChatIntentDecision,
                'temperature': 0.0,
                'task': TaskCategory.LIGHTWEIGHT,
            },
        )
        return ChatIntentDecision.model_validate_json(response.text)
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "Intent classification failed, defaulting to ask_question",
            error=str(e),
        )
        return ChatIntentDecision(intent=ChatIntent.ASK_QUESTION)


def _handle_intake_if_pending(
    req: ChatRequest, llm_mode: str,
) -> Optional[Dict[str, Any]]:
    if not req.session_id or not _intake_is_pending(req.session_id):
        return None

    res = _run_intake_step(req.session_id, req.message, resume=True)
    if not res.get('success'):
        return _chat_response(
            res.get('error', 'Intake failed.'), llm_mode=llm_mode,
            success=False, session_id=req.session_id,
        )
    answer = res['answer']
    agent_memory.session_service.add_to_conversation(
        req.session_id, role="user", content=req.message,
    )
    agent_memory.session_service.add_to_conversation(
        req.session_id, role="assistant", content=answer,
    )
    return _chat_response(answer, llm_mode=llm_mode, session_id=req.session_id)


def _handle_agent_hint(
    req: ChatRequest, llm_mode: str,
) -> Optional[Dict[str, Any]]:
    if not req.agent_hint or not req.session_id:
        return None

    session = agent_memory.session_service.get_session(req.session_id)
    if not session:
        return _chat_response("Session not found.", llm_mode=llm_mode, success=False)

    hint = req.agent_hint.lower()

    if hint == 'requirements':
        res = requirements_agent.gather_requirements(
            session_id=req.session_id,
            project_name=session.project_name,
            module=session.module,
            stakeholder_input=req.message,
            erp_system=session.erp_system,
        )
        summary = (
            res.get('requirements', {}).get('executive_summary')
            or 'No summary available.'
        )
        return _chat_response(
            f"Requirements gathered: {summary}",
            llm_mode=llm_mode, session_id=req.session_id,
        )

    if hint == 'start_intake':
        res = _run_intake_step(req.session_id, None, resume=False)
        if not res.get('success'):
            return _chat_response(
                res.get('error', 'Intake failed.'), llm_mode=llm_mode,
                success=False, session_id=req.session_id,
            )
        answer = res['answer']
        agent_memory.session_service.add_to_conversation(
            req.session_id, role="user", content=req.message,
        )
        agent_memory.session_service.add_to_conversation(
            req.session_id, role="assistant", content=answer,
        )
        return _chat_response(answer, llm_mode=llm_mode, session_id=req.session_id)

    if hint in _PHASE_EXECUTORS:
        result = _PHASE_EXECUTORS[hint](session_id=req.session_id)
        if result.get('success'):
            answer = f"Phase '{hint}' executed successfully."
            agent_memory.session_service.add_to_conversation(
                req.session_id, role="user", content=req.message,
            )
            agent_memory.session_service.add_to_conversation(
                req.session_id, role="assistant", content=answer,
            )
            return _chat_response(answer, llm_mode=llm_mode, session_id=req.session_id)
        return _chat_response(
            f"Failed to execute phase '{hint}': {result.get('error', 'Unknown error')}",
            llm_mode=llm_mode, success=False, session_id=req.session_id,
        )

    return None


@app.post("/api/chat")
@limiter.limit(CHAT_RATE_LIMIT)
def chat(
    request: Request,
    req: ChatRequest,
    current_user: User = Depends(require_permission(Permission.CHAT_SUBMIT)),
):
    logger.info(
        "Chat request received",
        session_id=req.session_id,
        message_length=len(req.message),
        has_agent_hint=bool(req.agent_hint),
        prefer_web=bool(req.prefer_web),
        user_id=current_user.id,
    )

    if req.session_id:
        _get_owned_session(req.session_id, current_user)

    llm_instance = llm_mod.get_llm()
    llm_mode = "gemini" if getattr(llm_instance, "use_gemini", True) else "gpt-4"

    intake_response = _handle_intake_if_pending(req, llm_mode)
    if intake_response is not None:
        return intake_response

    hint_response = _handle_agent_hint(req, llm_mode)
    if hint_response is not None:
        return hint_response

    decision = classify_intent(
        llm_instance, req.message, has_session=bool(req.session_id),
    )
    logger.info("Intent classified", intent=decision.intent.value)

    if decision.intent == ChatIntent.START_PROJECT:
        project_name = decision.project_name or 'Chat Project'
        module = decision.module or 'FI'
        erp_system = decision.erp_system or 'SAP S/4HANA'
        res = orchestrator.start_project(
            project_name, module, erp_system=erp_system,
            initial_input=None, user_id=current_user.id,
        )
        if res.get('success'):
            return _chat_response(
                f"Project '{project_name}' started ({module} / {erp_system}). "
                "You can now ask me to gather requirements, run a phase, or "
                "ask any question about it.",
                llm_mode=llm_mode, session_id=res.get('session_id'),
            )
        return _chat_response(
            f"Failed to start project: {res.get('error', 'Unknown error')}",
            llm_mode=llm_mode, success=False,
        )

    if decision.intent == ChatIntent.RUN_PHASE:
        if not req.session_id:
            return _chat_response(
                "session_id is required to run a phase.",
                llm_mode=llm_mode, success=False,
            )

        if decision.phase not in _PHASE_EXECUTORS:
            return _chat_response(
                "Could not determine which phase to run.",
                llm_mode=llm_mode, success=False,
            )

        phase_kwargs: Dict[str, Any] = {'session_id': req.session_id}
        if decision.phase == 'requirements':
            phase_kwargs['stakeholder_input'] = req.message

        result = _PHASE_EXECUTORS[decision.phase](**phase_kwargs)
        if result.get('success'):
            return _chat_response(
                f"Phase '{decision.phase}' executed successfully.",
                llm_mode=llm_mode, session_id=req.session_id,
            )
        return _chat_response(
            f"Failed to execute phase '{decision.phase}': "
            f"{result.get('error', 'Unknown error')}",
            llm_mode=llm_mode, success=False, session_id=req.session_id,
        )

    if decision.intent == ChatIntent.GENERATE_TRAINING and req.session_id is None:
        session_id = agent_memory.create_project(
            project_name='AP Invoice Posting', module='FI',
            user_id=current_user.id,
        )
        result = training_agent.create_training_materials(
            session_id=session_id,
            process_name='AP Invoice Posting',
            user_roles=[
                'AP Clerk', 'Accounts Payable Supervisor', 'Finance Manager',
            ],
            solution_design={},
        )
        if result.get('success'):
            return _chat_response(
                "Training materials for 'AP Invoice Posting' have been generated.",
                llm_mode=llm_mode,
            )
        return _chat_response(
            "Failed to generate training materials.",
            llm_mode=llm_mode, success=False,
        )

    session_id = req.session_id
    if session_id is None:
        title = _derive_chat_title(req.message)
        session_id = agent_memory.create_project(
            project_name=title, module='FI',
            user_id=current_user.id, is_casual=True,
        )

    retrieval_failed = False
    try:
        data = info_retriever(
            req.message, {'summary': ''},
            prefer_web=req.prefer_web, session_id=req.session_id,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "info_retriever failed; continuing without reference material",
            error=str(e),
            session_id=session_id,
        )
        data = None
        retrieval_failed = True

    generation_config = {
        'temperature': 0.5,
        'max_output_tokens': settings.max_tokens,
        'task': TaskCategory.LIGHTWEIGHT,
    }

    if data and (data.get('kb_results') or data.get('web_results') or data.get('sources')):
        prompt = get_synthesis_prompt(req.message, data)
    else:
        prompt = (
            'Respond naturally and briefly, as a helpful ERP consulting '
            f'assistant, to this message: "{req.message}"'
        )

    try:
        response = llm_instance.generate_content(prompt, generation_config=generation_config)
        final_answer = extract_text(response)
    except Exception as e:  # noqa: BLE001
        logger.error("Error during final answer synthesis", error=str(e))

        fallback_answer = _reference_data_fallback(data)
        if fallback_answer is not None:
            final_answer = fallback_answer
            logger.warning(
                "Final answer served from retrieved reference material",
                fallback=_fallback_kind(data),
                fallback_reason="llm_unavailable",
                provider_synthesis_failed=True,
                session_id=session_id,
            )
        else:
            reason = _fallback_reason_for(data, retrieval_failed)
            final_answer = _NO_REFERENCE_FAILURE_MESSAGE
            logger.warning(
                "LLM synthesis failed and no reference material was "
                "available; returning honest failure message",
                fallback_reason=reason,
                provider_synthesis_failed=True,
                session_id=session_id,
            )

    agent_memory.session_service.add_to_conversation(
        session_id, role="user", content=req.message,
    )
    agent_memory.session_service.add_to_conversation(
        session_id, role="assistant", content=final_answer,
    )

    logger.info("Chat response ready", session_id=session_id)
    return _chat_response(final_answer, llm_mode=llm_mode, session_id=session_id)


# ---------------------------------------------------------------------------
# Streaming chat (SSE)
# ---------------------------------------------------------------------------
def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _sse_comment(text: str) -> str:
    return f": {text}\n\n"


def _stream_chat_events(req: ChatRequest, current_user: User, request_id: Optional[str]):
    def ev(event_type: str, **data: Any) -> str:
        if request_id:
            data['request_id'] = request_id
        return _sse(event_type, data)

    try:
        yield ev('message_start', session_id=req.session_id)

        llm_instance = llm_mod.get_llm()
        llm_mode = "gemini" if getattr(llm_instance, "use_gemini", True) else "gpt-4"

        if req.session_id and _intake_is_pending(req.session_id):
            yield _sse_comment("keepalive")
            yield ev('agent_started', agent='intake', message='Gathering project context')
            res = _run_intake_step(req.session_id, req.message, resume=True)
            if not res.get('success'):
                yield ev('error', message=res.get('error', 'Intake failed.'))
                return
            answer = res['answer']
            agent_memory.session_service.add_to_conversation(
                req.session_id, role="user", content=req.message,
            )
            agent_memory.session_service.add_to_conversation(
                req.session_id, role="assistant", content=answer,
            )
            if res.get('document_path'):
                yield ev(
                    'document_created', phase='requirements_template',
                    filename=os.path.basename(res['document_path']),
                )
            yield ev('text_delta', text=answer)
            yield ev('workflow_completed')
            next_action = _next_action_for(
                agent_memory.session_service.get_session(req.session_id),
            )
            yield ev(
                'message_complete', answer=answer, llm_mode=llm_mode,
                session_id=req.session_id, next_action=next_action,
            )
            return

        if req.agent_hint and req.session_id:
            session = agent_memory.session_service.get_session(req.session_id)
            if not session:
                yield ev('error', message='Session not found.')
                return
            hint = req.agent_hint.lower()

            if hint == 'start_intake':
                yield _sse_comment("keepalive")
                res = _run_intake_step(req.session_id, None, resume=False)
                if not res.get('success'):
                    yield ev('error', message=res.get('error', 'Intake failed.'))
                    return
                answer = res['answer']
                agent_memory.session_service.add_to_conversation(
                    req.session_id, role="user", content=req.message,
                )
                agent_memory.session_service.add_to_conversation(
                    req.session_id, role="assistant", content=answer,
                )
                yield ev('text_delta', text=answer)
                yield ev('workflow_completed')
                next_action = _next_action_for(
                    agent_memory.session_service.get_session(req.session_id),
                )
                yield ev(
                    'message_complete', answer=answer, llm_mode=llm_mode,
                    session_id=req.session_id, next_action=next_action,
                )
                return

            if hint in _PHASE_EXECUTORS:
                yield _sse_comment("keepalive")
                yield ev(
                    'agent_started', agent=hint,
                    message=f"Running {hint.replace('_', ' ')} phase",
                )
                result = _PHASE_EXECUTORS[hint](session_id=req.session_id)
                if not result.get('success'):
                    yield ev(
                        'error',
                        message=(
                            f"Failed to execute phase '{hint}': "
                            f"{result.get('error', 'Unknown error')}"
                        ),
                    )
                    return
                doc_path = result.get('document_path')
                if doc_path:
                    yield ev(
                        'document_created', phase=hint,
                        filename=os.path.basename(doc_path),
                    )
                for label, path in (result.get('documents') or {}).items():
                    if path:
                        yield ev(
                            'document_created', phase=hint, label=label,
                            filename=os.path.basename(path),
                        )
                answer = f"Phase '{hint}' executed successfully."
                agent_memory.session_service.add_to_conversation(
                    req.session_id, role="user", content=req.message,
                )
                agent_memory.session_service.add_to_conversation(
                    req.session_id, role="assistant", content=answer,
                )
                yield ev('text_delta', text=answer)
                yield ev('workflow_completed')
                next_action = _next_action_for(
                    agent_memory.session_service.get_session(req.session_id),
                )
                yield ev(
                    'message_complete', answer=answer, llm_mode=llm_mode,
                    session_id=req.session_id, next_action=next_action,
                )
                return

        yield _sse_comment("keepalive")
        yield ev('agent_started', agent='router', message='Understanding your request')
        decision = classify_intent(
            llm_instance, req.message, has_session=bool(req.session_id),
        )
        logger.info("Intent classified", intent=decision.intent.value)

        if decision.intent == ChatIntent.START_PROJECT:
            project_name = decision.project_name or 'Chat Project'
            module = decision.module or 'FI'
            erp_system = decision.erp_system or 'SAP S/4HANA'
            yield ev(
                'agent_started', agent='orchestrator',
                message=f"Starting project '{project_name}'",
            )
            res = orchestrator.start_project(
                project_name, module, erp_system=erp_system,
                initial_input=None, user_id=current_user.id,
            )
            if res.get('success'):
                answer = (
                    f"Project '{project_name}' started ({module} / {erp_system}). "
                    "You can now ask me to gather requirements, run a phase, or "
                    "ask any question about it."
                )
                yield ev('text_delta', text=answer)
                yield ev('workflow_completed')
                new_session = agent_memory.session_service.get_session(
                    res.get('session_id'),
                )
                next_action = _next_action_for(new_session) if new_session else None
                yield ev(
                    'message_complete', answer=answer, llm_mode=llm_mode,
                    session_id=res.get('session_id'), next_action=next_action,
                )
            else:
                yield ev(
                    'error',
                    message=f"Failed to start project: {res.get('error', 'Unknown error')}",
                )
            return

        if decision.intent == ChatIntent.RUN_PHASE:
            if not req.session_id:
                yield ev('error', message='session_id is required to run a phase.')
                return

            if decision.phase not in _PHASE_EXECUTORS:
                yield ev('error', message='Could not determine which phase to run.')
                return

            yield _sse_comment("keepalive")
            yield ev(
                'agent_started', agent=decision.phase,
                message=f"Running {decision.phase.replace('_', ' ')} phase",
            )
            phase_kwargs: Dict[str, Any] = {'session_id': req.session_id}
            if decision.phase == 'requirements':
                phase_kwargs['stakeholder_input'] = req.message
            result = _PHASE_EXECUTORS[decision.phase](**phase_kwargs)
            if result.get('success'):
                doc_path = result.get('document_path')
                if doc_path:
                    yield ev(
                        'document_created', phase=decision.phase,
                        filename=os.path.basename(doc_path),
                    )
                answer = f"Phase '{decision.phase}' executed successfully."
                agent_memory.session_service.add_to_conversation(
                    req.session_id, role="user", content=req.message,
                )
                agent_memory.session_service.add_to_conversation(
                    req.session_id, role="assistant", content=answer,
                )
                yield ev('text_delta', text=answer)
                yield ev('workflow_completed')
                next_action = _next_action_for(
                    agent_memory.session_service.get_session(req.session_id),
                )
                yield ev(
                    'message_complete', answer=answer, llm_mode=llm_mode,
                    session_id=req.session_id, next_action=next_action,
                )
            else:
                yield ev(
                    'error',
                    message=(
                        f"Failed to execute phase '{decision.phase}': "
                        f"{result.get('error', 'Unknown error')}"
                    ),
                )
            return

        if decision.intent == ChatIntent.GENERATE_TRAINING and req.session_id is None:
            yield _sse_comment("keepalive")
            yield ev(
                'agent_started', agent='training',
                message='Generating training materials',
            )
            session_id = agent_memory.create_project(
                project_name='AP Invoice Posting', module='FI',
                user_id=current_user.id,
            )
            result = training_agent.create_training_materials(
                session_id=session_id, process_name='AP Invoice Posting',
                user_roles=[
                    'AP Clerk', 'Accounts Payable Supervisor', 'Finance Manager',
                ],
                solution_design={},
            )
            if result.get('success'):
                for label, path in (result.get('documents') or {}).items():
                    if path:
                        yield ev(
                            'document_created', phase='training', label=label,
                            filename=os.path.basename(path),
                        )
                answer = "Training materials for 'AP Invoice Posting' have been generated."
                agent_memory.session_service.add_to_conversation(
                    session_id, role="user", content=req.message,
                )
                agent_memory.session_service.add_to_conversation(
                    session_id, role="assistant", content=answer,
                )
                yield ev('text_delta', text=answer)
                yield ev('workflow_completed')
                next_action = _next_action_for(
                    agent_memory.session_service.get_session(session_id),
                )
                yield ev(
                    'message_complete', answer=answer, llm_mode=llm_mode,
                    session_id=session_id, next_action=next_action,
                )
            else:
                yield ev('error', message='Failed to generate training materials.')
            return

        session_id = req.session_id
        if session_id is None:
            title = _derive_chat_title(req.message)
            session_id = agent_memory.create_project(
                project_name=title, module='FI',
                user_id=current_user.id, is_casual=True,
            )

        yield _sse_comment("keepalive")
        yield ev('tool_started', tool='info_retriever', message='Searching knowledge base and web')
        retrieval_failed = False
        try:
            data = info_retriever(
                req.message, {'summary': ''},
                prefer_web=req.prefer_web, session_id=req.session_id,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "info_retriever failed during streaming chat; continuing "
                "without reference material",
                error=str(e),
                session_id=session_id,
            )
            data = None
            retrieval_failed = True
        yield ev('tool_completed', tool='info_retriever')

        generation_config = {
            'temperature': 0.5,
            'max_output_tokens': settings.max_tokens,
            'task': TaskCategory.LIGHTWEIGHT,
        }
        if data and (
            data.get('kb_results') or data.get('web_results') or data.get('sources')
        ):
            prompt = get_synthesis_prompt(req.message, data)
        else:
            prompt = (
                'Respond naturally and briefly, as a helpful ERP consulting '
                f'assistant, to this message: "{req.message}"'
            )

        yield _sse_comment("keepalive")
        yield ev('agent_started', agent='synthesis', message='Preparing your answer')
        full_answer_parts: List[str] = []
        try:
            if hasattr(llm_instance, 'generate_content_stream'):
                for chunk in llm_instance.generate_content_stream(
                    prompt, generation_config=generation_config,
                ):
                    full_answer_parts.append(chunk)
                    yield ev('text_delta', text=chunk)
            else:
                response = llm_instance.generate_content(
                    prompt, generation_config=generation_config,
                )
                text = extract_text(response)
                full_answer_parts.append(text)
                yield ev('text_delta', text=text)
        except Exception as e:  # noqa: BLE001
            logger.error("Error during streamed answer synthesis", error=str(e))
            if not full_answer_parts:
                fallback = _reference_data_fallback(data)
                if fallback is not None:
                    full_answer_parts.append(fallback)
                    yield ev('text_delta', text=fallback)
                    logger.warning(
                        "Streamed answer served from retrieved reference material",
                        fallback=_fallback_kind(data),
                        fallback_reason="llm_unavailable",
                        provider_synthesis_failed=True,
                        session_id=session_id,
                    )
                else:
                    reason = _fallback_reason_for(data, retrieval_failed)
                    full_answer_parts.append(_NO_REFERENCE_FAILURE_MESSAGE)
                    yield ev('text_delta', text=_NO_REFERENCE_FAILURE_MESSAGE)
                    logger.warning(
                        "Streamed LLM synthesis failed and no reference "
                        "material was available; returning honest failure "
                        "message",
                        fallback_reason=reason,
                        provider_synthesis_failed=True,
                        session_id=session_id,
                    )

        final_answer = "".join(full_answer_parts)
        agent_memory.session_service.add_to_conversation(
            session_id, role="user", content=req.message,
        )
        agent_memory.session_service.add_to_conversation(
            session_id, role="assistant", content=final_answer,
        )

        logger.info("Chat response ready", session_id=session_id)
        yield ev('workflow_completed')
        next_action = _next_action_for(
            agent_memory.session_service.get_session(session_id),
        )
        yield ev(
            'message_complete', answer=final_answer, llm_mode=llm_mode,
            session_id=session_id, next_action=next_action,
        )

    except Exception as e:  # noqa: BLE001
        logger.error("Unhandled error in chat stream", error=str(e), exc_info=True)
        yield ev('error', message='Internal server error while processing your message.')


@app.post("/api/chat/stream")
@limiter.limit(CHAT_RATE_LIMIT)
def chat_stream(
    request: Request,
    req: ChatRequest,
    current_user: User = Depends(require_permission(Permission.CHAT_SUBMIT)),
):
    if req.session_id:
        _get_owned_session(req.session_id, current_user)

    request_id = getattr(request.state, "request_id", None)
    return StreamingResponse(
        _stream_chat_events(req, current_user, request_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ---------------------------------------------------------------------------
# UI root
# ---------------------------------------------------------------------------
_SPA_EXCLUDED_PREFIXES = ("api/", "assets/")
_SPA_EXCLUDED_EXACT = frozenset({
    "health", "ready", "metrics",
    "docs", "redoc", "openapi.json",
})


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa(full_path: str) -> Response:
    if full_path.startswith(_SPA_EXCLUDED_PREFIXES):
        raise HTTPException(status_code=404, detail="Not Found")
    if full_path in _SPA_EXCLUDED_EXACT:
        raise HTTPException(status_code=404, detail="Not Found")

    try:
        with _FRONTEND_INDEX.open("r", encoding="utf-8") as f:
            html = f.read()
        return HTMLResponse(content=html, status_code=200)
    except FileNotFoundError:
        return HTMLResponse(
            content=(
                "<h3>ERP Orchestrator API</h3>"
                "<p>Frontend not built yet - run <code>npm run build</code> "
                "in <code>frontend/</code>. API docs: "
                '<a href="/docs">/docs</a>.</p>'
            ),
            status_code=200,
        )


def start_server(host: str = '127.0.0.1', port: int = 8000):
    uvicorn.run(app, host=host, port=port)


if __name__ == '__main__':
    start_server()