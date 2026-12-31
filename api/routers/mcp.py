"""Remote Streamable HTTP MCP server for YARBA (JSON-RPC 2.0 over /mcp)."""

import base64
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse

from api.deps import (
    CurrentActiveUser,
    get_cover_letter_generation_service,
    get_cover_letter_service,
    get_job_application_service,
    get_portfolio_bullet_service,
    get_portfolio_service,
    get_portfolio_sync_service,
    get_profile_service,
    get_resume_generation_service,
    get_resume_service,
    get_typst_service,
    parse_object_id,
)
from api.schemas.portfolio_quality import UpsertPortfolioEntryRequest
from api.schemas.resume import ResumeCreate, ResumeFilter
from config.logging_config import get_logger
from core.database.record import RecordId
from core.exceptions.base import AppException
from core.models.portfolio import Portfolio
from core.models.profile import Profile
from core.models.resume_job import TERMINAL, JobStatus, ResumeJob
from core.schemas.portfolio_patch import (
    PortfolioPartialUpdate,
    apply_section_patches,
    build_patched_personal_information,
)
from core.services.cover_letter_generation_service import CoverLetterGenerationService
from core.services.cover_letter_service import CoverLetterService
from core.services.job_application_service import JobApplicationService
from core.services.portfolio_bullet_service import PortfolioBulletService
from core.services.portfolio_service import PortfolioService
from core.services.portfolio_sync_service import PortfolioSyncService
from core.services.profile_service import ProfileService
from core.services.resume_generation_service import ResumeGenerationService
from core.services.resume_jobs import history, now, owned, regenerate, submit
from core.services.resume_jobs import status as job_status
from core.services.resume_service import ResumeService
from core.services.typst_service import TypstService
from core.utils.object_id import require_object_id
from core.utils.resume_pdf_filename import build_resume_pdf_filename
from core.utils.storage import get_storage_provider

logger = get_logger(__name__)
router = APIRouter(tags=["mcp"])

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_NAME = "yarba-mcp"
MCP_SERVER_VERSION = "1.0.0"

_JSONRPC_PARSE_ERROR = -32700
_JSONRPC_INVALID_REQUEST = -32600
_JSONRPC_METHOD_NOT_FOUND = -32601
_JSONRPC_INVALID_PARAMS = -32602

_APP_ERROR_MESSAGES: dict[int, str] = {
    400: "Invalid tool arguments. Check the tool input schema and try again.",
    401: "Authentication failed.",
    403: "You do not have permission to perform this action.",
    404: "Requested resource was not found.",
    409: "The request conflicts with existing data.",
    422: "Invalid tool arguments. Check the tool input schema and try again.",
}


@dataclass(frozen=True)
class _McpToolSpec:
    name: str
    description: str
    required_scopes: tuple[str, ...]
    input_schema: dict[str, Any]


MCP_TOOLS: tuple[_McpToolSpec, ...] = (
    _McpToolSpec(
        name="get_portfolio",
        description=(
            "Fetch the authenticated user's profile (personal_information, life_story) "
            "and enabled sections with stable entry_id and bullet_ids aligned with bullets."
        ),
        required_scopes=("profiles:read",),
        input_schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="update_portfolio",
        description=(
            "Partially update the authenticated user's profile (personal_information, "
            "life_story) and/or dynamic portfolio sections (create, patch, reorder, or "
            "delete sections, individual entries, bullets, or tag groups) without "
            "clobbering omitted fields or untouched sections."
        ),
        required_scopes=("profiles:write",),
        input_schema={
            "type": "object",
            "properties": {
                "personal_information": {
                    "type": "object",
                    "description": (
                        "Partial update for contact and personal details. Only provided "
                        "fields are updated; omitted fields are preserved."
                    ),
                    "properties": {
                        "full_name": {"type": ["string", "null"]},
                        "email": {"type": "string", "format": "email"},
                        "phone": {"type": ["string", "null"]},
                        "address": {"type": ["string", "null"]},
                        "linkedin": {"type": ["string", "null"]},
                        "github": {"type": ["string", "null"]},
                        "website": {"type": ["string", "null"]},
                        "calendly_url": {"type": ["string", "null"]},
                    },
                    "minProperties": 1,
                    "additionalProperties": False,
                },
                "life_story": {
                    "type": ["string", "null"],
                    "description": (
                        "Updated life story / narrative context. Omit to keep existing value; "
                        "pass null to clear."
                    ),
                },
                "sections": {
                    "type": "array",
                    "minItems": 1,
                    "description": (
                        "List of section operations. Untouched sections are always preserved. "
                        "By default, items with 'id' patch that existing section and items "
                        "without 'id' create a new section."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "op": {
                                "type": "string",
                                "enum": ["patch", "create", "upsert", "delete"],
                            },
                            "id": {"type": "string", "minLength": 1},
                            "title": {"type": "string", "minLength": 1},
                            "layout": {
                                "type": "string",
                                "enum": [
                                    "summary",
                                    "grouped_tags",
                                    "timeline",
                                    "bullets",
                                ],
                            },
                            "order": {"type": "integer"},
                            "enabled": {"type": "boolean"},
                            "text": {"type": "string"},
                            "groups": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "label": {"type": "string"},
                                        "tags": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                    },
                                    "additionalProperties": False,
                                },
                            },
                            "entries": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "title": {"type": "string"},
                                        "subtitle": {"type": "string"},
                                        "location": {"type": "string"},
                                        "period": {"type": "string"},
                                        "start_date": {"type": ["string", "null"]},
                                        "end_date": {"type": ["string", "null"]},
                                        "current": {"type": "boolean"},
                                        "url": {"type": ["string", "null"]},
                                        "meta": {"type": "string"},
                                        "description": {"type": "string"},
                                        "bullets": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                    },
                                    "additionalProperties": False,
                                },
                            },
                            "entry_patches": {
                                "type": "array",
                                "minItems": 1,
                                "description": (
                                    "Non-destructive operations on entries[] in this section. "
                                    "Defaults to 'patch' when 'index' is set, or 'append' when omitted."
                                ),
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "op": {
                                            "type": "string",
                                            "enum": [
                                                "patch",
                                                "replace",
                                                "append",
                                                "insert",
                                                "delete",
                                            ],
                                        },
                                        "entry_id": {
                                            "type": "string",
                                            "description": "Stable ID from get_portfolio. Use in place of index when editing or deleting.",
                                        },
                                        "index": {"type": "integer", "minimum": 0},
                                        "title": {"type": "string"},
                                        "subtitle": {"type": "string"},
                                        "location": {"type": "string"},
                                        "period": {"type": "string"},
                                        "start_date": {"type": ["string", "null"]},
                                        "end_date": {"type": ["string", "null"]},
                                        "current": {"type": "boolean"},
                                        "url": {"type": ["string", "null"]},
                                        "meta": {"type": "string"},
                                        "description": {"type": "string"},
                                        "bullets": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                        "bullet_patches": {
                                            "type": "array",
                                            "minItems": 1,
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "op": {
                                                        "type": "string",
                                                        "enum": [
                                                            "append",
                                                            "insert",
                                                            "replace",
                                                            "delete",
                                                        ],
                                                    },
                                                    "bullet_id": {
                                                        "type": "string",
                                                        "description": "Stable ID from get_portfolio. Use in place of index when editing or deleting.",
                                                    },
                                                    "index": {
                                                        "type": "integer",
                                                        "minimum": 0,
                                                    },
                                                    "text": {
                                                        "type": "string",
                                                        "minLength": 1,
                                                    },
                                                },
                                                "required": ["op"],
                                                "additionalProperties": False,
                                            },
                                        },
                                    },
                                    "additionalProperties": False,
                                },
                            },
                            "group_patches": {
                                "type": "array",
                                "minItems": 1,
                                "description": (
                                    "Non-destructive operations on groups[] in a grouped_tags section. "
                                    "Target an existing group by 'index' or 'match_label'."
                                ),
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "op": {
                                            "type": "string",
                                            "enum": [
                                                "patch",
                                                "replace",
                                                "append",
                                                "insert",
                                                "delete",
                                            ],
                                        },
                                        "index": {"type": "integer", "minimum": 0},
                                        "match_label": {"type": "string"},
                                        "label": {"type": "string"},
                                        "tags": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                        "add_tags": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                        "remove_tags": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                    },
                                    "additionalProperties": False,
                                },
                            },
                        },
                        "additionalProperties": False,
                    },
                },
            },
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="list_resume_templates",
        description="List available YARBA Typst resume templates.",
        required_scopes=("resumes:read",),
        input_schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="list_resumes",
        description="List the user's tailored resumes with metadata and PDF availability.",
        required_scopes=("resumes:read",),
        input_schema={
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 10,
                },
                "search_term": {"type": "string", "maxLength": 200},
            },
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="get_resume",
        description="Get full structured content, ATS match analysis, and metadata for a resume.",
        required_scopes=("resumes:read",),
        input_schema={
            "type": "object",
            "properties": {"resume_id": {"type": "string"}},
            "required": ["resume_id"],
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="create_resume",
        description=(
            "Create a tailored resume from the user's verified portfolio for a job description, "
            "use automatic AI Gateway model fallback, optionally fit it to 1 or 2 pages, compile the Typst PDF on the server, and return "
            "a job ID. Follow with get_resume_job or supply a progress token and accept SSE for the final result."
        ),
        required_scopes=("resumes:write",),
        input_schema={
            "type": "object",
            "properties": {
                "job_description": {"type": "string", "minLength": 10},
                "verification": {
                    "type": "boolean",
                    "default": False,
                    "description": "Run without publishing or modifying a résumé. Retrieve the PDF within one hour via get_resume_job.",
                },
                "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
                "job_description_url": {"type": "string"},
                "template_id": {
                    "type": "string",
                    "enum": ["classic", "editorial", "minimal", "modern", "academic"],
                },
                "target_pages": {"type": "integer", "enum": [1, 2]},
                "compile_pdf": {"type": "boolean", "default": True},
                "include_pdf_base64": {"type": "boolean", "default": False},
            },
            "required": ["job_description"],
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="regenerate_resume",
        description="Queue regeneration of an owned résumé. Stream progress with a progress token or follow with get_resume_job.",
        required_scopes=("resumes:write",),
        input_schema={
            "type": "object",
            "properties": {
                "resume_id": {"type": "string"},
                "generate_pdf": {"type": "boolean", "default": True},
                "verification": {
                    "type": "boolean",
                    "default": False,
                    "description": "Run without publishing or modifying a résumé. Retrieve the PDF within one hour via get_resume_job.",
                },
                "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
                "include_pdf_base64": {"type": "boolean", "default": False},
            },
            "required": ["resume_id"],
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="get_resume_job",
        description="Read generation progress and retrieve the completed résumé and optional PDF.",
        required_scopes=("resumes:write",),
        input_schema={
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "include_pdf_base64": {"type": "boolean"},
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="fit_resume_pages",
        description=(
            "Compile, measure, and iteratively adjust an existing resume to fit cleanly on "
            "1 or 2 PDF pages using YARBA's bounded page-fit loop."
        ),
        required_scopes=("resumes:write",),
        input_schema={
            "type": "object",
            "properties": {
                "resume_id": {"type": "string"},
                "target_pages": {"type": "integer", "enum": [1, 2]},
                "include_pdf_base64": {"type": "boolean", "default": False},
            },
            "required": ["resume_id", "target_pages"],
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="get_resume_pdf",
        description=(
            "Retrieve or compile the PDF for a resume. Returns pdf_url, filename, size_bytes, "
            "and (by default) pdf_base64 so the client can save or attach the compiled PDF directly."
        ),
        required_scopes=("resumes:read",),
        input_schema={
            "type": "object",
            "properties": {
                "resume_id": {"type": "string"},
                "force": {"type": "boolean", "default": False},
                "include_base64": {"type": "boolean", "default": True},
            },
            "required": ["resume_id"],
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="create_cover_letter",
        description=(
            "Generate a tailored cover letter for an existing resume_id, compile its PDF, "
            "and return the cover letter text and PDF URL."
        ),
        required_scopes=("cover_letters:write",),
        input_schema={
            "type": "object",
            "properties": {
                "resume_id": {"type": "string"},
                "generate_pdf": {"type": "boolean", "default": True},
            },
            "required": ["resume_id"],
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="list_applications",
        description="List tracked job applications for the authenticated user.",
        required_scopes=("applications:read",),
        input_schema={
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 20,
                },
                "status": {"type": "string"},
            },
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="audit_portfolio_bullets",
        description=(
            "Run the deterministic bullet quality rubric across the authenticated user's "
            "portfolio sections and return overall score, issue counts, and per-bullet findings."
        ),
        required_scopes=("profiles:read",),
        input_schema={
            "type": "object",
            "properties": {
                "sections": {
                    "type": "array",
                    "description": "Optional sections override; defaults to the user's saved portfolio sections.",
                    "items": {"type": "object"},
                },
            },
            "additionalProperties": False,
        },
    ),
    _McpToolSpec(
        name="upsert_portfolio_entry",
        description=(
            "Idempotently create or update an entry in a target portfolio section (default: Projects), "
            "matching by source_key, normalized url, or title. Optionally drafts 3-5 XYZ bullets "
            "from raw_context when bullets is empty."
        ),
        required_scopes=("portfolios:write",),
        input_schema={
            "type": "object",
            "properties": {
                "section_title": {"type": "string", "default": "Projects"},
                "source_key": {"type": ["string", "null"]},
                "title": {"type": "string", "minLength": 1},
                "subtitle": {"type": "string", "default": ""},
                "period": {"type": "string", "default": ""},
                "url": {"type": ["string", "null"]},
                "meta": {"type": "string", "default": ""},
                "description": {"type": "string", "default": ""},
                "bullets": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                },
                "raw_context": {"type": ["string", "null"]},
                "auto_format": {"type": "boolean", "default": True},
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    ),
)

_TOOL_BY_NAME: dict[str, _McpToolSpec] = {t.name: t for t in MCP_TOOLS}


def _granted_pat_scopes(request: Request) -> set[str] | None:
    """Return granted scopes for PAT callers, or None for full-access human JWTs."""
    if getattr(request.state, "auth_token_type", "jwt") != "pat":
        return None
    raw = getattr(request.state, "auth_scopes", None)
    return set(raw) if raw else set()


def _has_scopes(granted: set[str] | None, required: tuple[str, ...]) -> bool:
    if granted is None:
        return True
    return set(required).issubset(granted)


def _rpc_result(rpc_id: Any, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": result})


def _rpc_error(
    rpc_id: Any,
    code: int,
    message: str,
    http_status: int = status.HTTP_200_OK,
) -> JSONResponse:
    return JSONResponse(
        status_code=http_status,
        content={
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": code, "message": message},
        },
    )


def _tool_text_result(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    text = (
        payload
        if isinstance(payload, str)
        else json.dumps(payload, ensure_ascii=False, default=str)
    )
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _serialize_portfolio_payload(
    profile: Profile, portfolio: Portfolio
) -> dict[str, Any]:
    return {
        "personal_information": (
            profile.personal_information.model_dump(mode="json")
            if profile.personal_information
            else None
        ),
        "life_story": profile.life_story,
        "sections": [
            s.model_dump(mode="json") for s in portfolio.sections if s.enabled
        ],
    }


def _serialize_resume_summary(resume: Any) -> dict[str, Any]:
    return {
        "id": str(resume.id),
        "title": resume.title,
        "company_name": resume.company_name,
        "job_title": resume.job_title,
        "template_id": resume.template_id,
        "target_pages": getattr(resume, "target_pages", None),
        "layout_density": getattr(resume, "layout_density", "normal"),
        "has_pdf": bool(resume.resume_pdf_key),
        "created_at": resume.created_at.isoformat() if resume.created_at else None,
        "updated_at": resume.updated_at.isoformat() if resume.updated_at else None,
    }


@router.get("/mcp", summary="YARBA remote MCP server discovery")
async def mcp_discovery() -> dict[str, Any]:
    """Return non-sensitive metadata describing the YARBA remote MCP endpoint."""
    return {
        "name": MCP_SERVER_NAME,
        "version": MCP_SERVER_VERSION,
        "protocolVersion": MCP_PROTOCOL_VERSION,
        "transport": "streamable-http",
        "endpoint": "/mcp",
        "auth": "Authorization: Bearer <YARBA Agent Token>",
        "tools": [tool.name for tool in MCP_TOOLS],
    }


@router.post("/mcp", summary="YARBA remote MCP JSON-RPC 2.0 endpoint")
async def mcp_endpoint(
    request: Request,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
    portfolio_service: PortfolioService = Depends(get_portfolio_service),
    resume_service: ResumeService = Depends(get_resume_service),
    resume_generation_service: ResumeGenerationService = Depends(
        get_resume_generation_service
    ),
    typst_service: TypstService = Depends(get_typst_service),
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
    cover_letter_generation_service: CoverLetterGenerationService = Depends(
        get_cover_letter_generation_service
    ),
    application_service: JobApplicationService = Depends(get_job_application_service),
    portfolio_bullet_service: PortfolioBulletService = Depends(
        get_portfolio_bullet_service
    ),
    portfolio_sync_service: PortfolioSyncService = Depends(get_portfolio_sync_service),
) -> Response:
    """Handle MCP Streamable HTTP JSON-RPC 2.0 requests for the authenticated user."""
    try:
        payload = await request.json()
    except Exception:
        return _rpc_error(
            None,
            _JSONRPC_PARSE_ERROR,
            "Invalid JSON payload.",
            http_status=status.HTTP_400_BAD_REQUEST,
        )

    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _rpc_error(
            payload.get("id") if isinstance(payload, dict) else None,
            _JSONRPC_INVALID_REQUEST,
            "Request must be a JSON-RPC 2.0 object.",
            http_status=status.HTTP_400_BAD_REQUEST,
        )

    rpc_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") or {}
    if not isinstance(method, str) or not isinstance(params, dict):
        return _rpc_error(
            rpc_id,
            _JSONRPC_INVALID_REQUEST,
            "Missing or invalid JSON-RPC method or params.",
            http_status=status.HTTP_400_BAD_REQUEST,
        )

    # JSON-RPC notifications (no id) get fast 202 Accepted
    if rpc_id is None or method.startswith("notifications/"):
        return Response(status_code=status.HTTP_202_ACCEPTED)

    if method == "initialize":
        return _rpc_result(
            rpc_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": MCP_SERVER_NAME,
                    "version": MCP_SERVER_VERSION,
                },
            },
        )

    if method == "ping":
        return _rpc_result(rpc_id, {})

    granted_scopes = _granted_pat_scopes(request)

    if method == "tools/list":
        visible_tools = [
            {
                "name": spec.name,
                "description": spec.description,
                "inputSchema": spec.input_schema,
            }
            for spec in MCP_TOOLS
            if _has_scopes(granted_scopes, spec.required_scopes)
        ]
        return _rpc_result(rpc_id, {"tools": visible_tools})

    if method != "tools/call":
        return _rpc_error(
            rpc_id,
            _JSONRPC_METHOD_NOT_FOUND,
            f"Unsupported MCP method: {method}",
        )

    tool_name = params.get("name")
    arguments = params.get("arguments") or {}
    if not isinstance(tool_name, str) or not isinstance(arguments, dict):
        return _rpc_error(
            rpc_id,
            _JSONRPC_INVALID_PARAMS,
            "tools/call requires string 'name' and object 'arguments'.",
        )

    spec = _TOOL_BY_NAME.get(tool_name)
    if spec is None:
        return _rpc_error(
            rpc_id,
            _JSONRPC_METHOD_NOT_FOUND,
            f"Unknown tool: {tool_name}",
        )

    user_id = RecordId(current_user.id)
    auth_type = getattr(request.state, "auth_token_type", "jwt")

    if not _has_scopes(granted_scopes, spec.required_scopes):
        missing = sorted(set(spec.required_scopes) - (granted_scopes or set()))
        logger.warning(
            "MCP tools/call denied tool=%s user=%s auth=%s missing_scopes=%s",
            tool_name,
            user_id,
            auth_type,
            ",".join(missing),
        )
        return _rpc_result(
            rpc_id,
            _tool_text_result(
                f"Agent token is missing required scope(s): {', '.join(missing)}",
                is_error=True,
            ),
        )

    started = time.monotonic()
    try:
        if tool_name in {"create_resume", "regenerate_resume", "get_resume_job"}:
            return await _resume_job_rpc(
                request,
                rpc_id,
                user_id,
                tool_name,
                arguments,
                params.get("_meta"),
                resume_service,
            )
        data = await _dispatch_tool(
            tool_name=tool_name,
            arguments=arguments,
            user_id=user_id,
            profile_service=profile_service,
            portfolio_service=portfolio_service,
            resume_service=resume_service,
            resume_generation_service=resume_generation_service,
            typst_service=typst_service,
            cover_letter_service=cover_letter_service,
            cover_letter_generation_service=cover_letter_generation_service,
            application_service=application_service,
            portfolio_bullet_service=portfolio_bullet_service,
            portfolio_sync_service=portfolio_sync_service,
        )
        elapsed_ms = round((time.monotonic() - started) * 1000)
        logger.info(
            "MCP tools/call ok tool=%s user=%s auth=%s ms=%d",
            tool_name,
            user_id,
            auth_type,
            elapsed_ms,
        )
        return _rpc_result(rpc_id, _tool_text_result(data, is_error=False))
    except AppException as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000)
        if exc.status_code >= 500:
            logger.exception(
                "MCP tools/call error tool=%s user=%s auth=%s status=%s ms=%d",
                tool_name,
                user_id,
                auth_type,
                exc.status_code,
                elapsed_ms,
            )
            safe_msg = "An unexpected server error occurred. Please try again."
        else:
            logger.warning(
                "MCP tools/call client_error tool=%s user=%s auth=%s status=%s ms=%d",
                tool_name,
                user_id,
                auth_type,
                exc.status_code,
                elapsed_ms,
            )
            safe_msg = _APP_ERROR_MESSAGES.get(
                exc.status_code,
                "Unable to complete this tool request.",
            )
        return _rpc_result(rpc_id, _tool_text_result(safe_msg, is_error=True))
    except ValueError:
        elapsed_ms = round((time.monotonic() - started) * 1000)
        logger.warning(
            "MCP tools/call invalid_args tool=%s user=%s auth=%s ms=%d",
            tool_name,
            user_id,
            auth_type,
            elapsed_ms,
        )
        return _rpc_result(
            rpc_id,
            _tool_text_result(
                "Invalid tool arguments. Check the tool input schema and try again.",
                is_error=True,
            ),
        )
    except Exception:
        elapsed_ms = round((time.monotonic() - started) * 1000)
        logger.exception(
            "MCP tools/call failed tool=%s user=%s auth=%s ms=%d",
            tool_name,
            user_id,
            auth_type,
            elapsed_ms,
        )
        return _rpc_result(
            rpc_id,
            _tool_text_result(
                "An unexpected server error occurred while running this tool. Please try again.",
                is_error=True,
            ),
        )


async def _resume_job_rpc(
    request: Request,
    rpc_id: Any,
    owner: RecordId,
    name: str,
    args: dict[str, Any],
    meta: Any,
    resumes: ResumeService,
) -> Response:
    token = meta.get("progressToken") if isinstance(meta, dict) else None
    if token is not None and type(token) not in (int, str):
        raise ValueError("Invalid progress token")
    verification = args.get("verification", False)
    if not isinstance(verification, bool):
        raise ValueError("Invalid verification flag")
    key = args.get("idempotency_key")
    if key is not None and (not isinstance(key, str) or not 1 <= len(key) <= 128):
        raise ValueError("Invalid idempotency key")
    if name == "regenerate_resume":
        generate_pdf = args.get("generate_pdf", True)
        if not isinstance(generate_pdf, bool):
            raise ValueError("Invalid generate_pdf")
        source = await resumes.get_resume_by_id(
            parse_object_id(str(args.get("resume_id", "")), "resume_id"), owner
        )
        event = await regenerate(
            owner, source, generate_pdf, key, verification=verification
        )
    elif name == "create_resume":
        try:
            data = ResumeCreate.model_validate(args, strict=True)
        except ValueError:
            raise ValueError("Invalid résumé request") from None
        if len(data.job_description) < 10:
            raise ValueError("Job description is too short")
        event = await submit(owner, data.model_dump(), key, verification=verification)
    else:
        row = await owned(owner, parse_object_id(str(args.get("job_id", "")), "job_id"))
        if not row:
            raise ValueError("Job not found")
        event = job_status(row)

    async def result(item: JobStatus) -> dict[str, Any]:
        body = item.model_dump()
        if item.state == "completed" and not item.resume_id:
            job = await ResumeJob.find_one(
                {"id": RecordId(item.job_id), "user_id": owner}
            )
            if (
                job
                and job.request.get("verification")
                and job.draft
                and job.expires
                and job.expires > now()
            ):
                body["verification"] = True
                if args.get("include_pdf_base64") is True:
                    body.update(
                        pdf_base64=job.draft.get("pdf_base64"),
                        size_bytes=job.draft.get("size_bytes"),
                    )
        if item.state == "completed" and item.resume_id:
            resume = await resumes.get_resume_by_id(RecordId(item.resume_id), owner)
            body["resume"] = _serialize_resume_summary(resume)
            body["filename"] = build_resume_pdf_filename(
                resume.company_name, resume.job_title
            )
            storage = get_storage_provider()
            body["pdf_url"] = storage.get_url(resume.resume_pdf_key)
            if args.get("include_pdf_base64") is True and resume.resume_pdf_key:
                pdf = await storage.get_file(resume.resume_pdf_key)
                body.update(
                    pdf_base64=base64.b64encode(pdf).decode("ascii"),
                    size_bytes=len(pdf),
                )
        return _tool_text_result(body, is_error=item.state in {"failed", "cancelled"})

    if token is None or "text/event-stream" not in request.headers.get("accept", ""):
        return _rpc_result(rpc_id, await result(event))

    async def messages():
        try:
            async for update in history(
                owner, RecordId(event.job_id), event.sequence - 1
            ):
                if update is None:
                    yield ": keepalive\n\n"
                    continue
                if update.state in TERMINAL:
                    yield f"data: {bytes(_rpc_result(rpc_id, await result(update)).body).decode()}\n\n"
                    return
                notification = {
                    "jsonrpc": "2.0",
                    "method": "notifications/progress",
                    "params": {
                        "progressToken": token,
                        "progress": update.sequence,
                        "message": update.message,
                        "_meta": {"job_id": update.job_id},
                    },
                }
                yield f"data: {json.dumps(notification)}\n\n"
        except Exception as exc:
            logger.warning("MCP job stream stopped (%s)", type(exc).__name__)
        yield f"data: {bytes(_rpc_result(rpc_id, _tool_text_result({'job_id': event.job_id, 'message': 'Check job status'}, is_error=True)).body).decode()}\n\n"

    return StreamingResponse(
        messages(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _dispatch_tool(
    *,
    tool_name: str,
    arguments: dict[str, Any],
    user_id: RecordId,
    profile_service: ProfileService,
    portfolio_service: PortfolioService,
    resume_service: ResumeService,
    resume_generation_service: ResumeGenerationService,
    typst_service: TypstService,
    cover_letter_service: CoverLetterService,
    cover_letter_generation_service: CoverLetterGenerationService,
    application_service: JobApplicationService,
    portfolio_bullet_service: PortfolioBulletService,
    portfolio_sync_service: PortfolioSyncService,
) -> Any:
    if tool_name == "get_portfolio":
        profile = await profile_service.get_profile_by_user_id(user_id)
        portfolio = await portfolio_service.get_portfolio_by_user_id(user_id)
        return _serialize_portfolio_payload(profile, portfolio)

    if tool_name == "update_portfolio":
        patch = PortfolioPartialUpdate.model_validate(arguments)
        profile = await profile_service.get_profile_by_user_id(user_id)
        portfolio = await portfolio_service.get_portfolio_by_user_id(user_id)

        profile_changed = False
        if (
            "personal_information" in patch.model_fields_set
            and patch.personal_information is not None
        ):
            profile.personal_information = build_patched_personal_information(
                profile.personal_information, patch.personal_information
            )
            profile_changed = True
        if "life_story" in patch.model_fields_set:
            profile.life_story = patch.life_story
            profile_changed = True

        next_sections = None
        if patch.sections is not None:
            next_sections = apply_section_patches(portfolio.sections, patch.sections)

        if profile_changed:
            profile = await profile_service.update_profile(profile)
        if next_sections is not None:
            portfolio.sections = next_sections
            portfolio.updated_at = datetime.now(UTC)
            await portfolio.save()

        latest_updated_at = max(
            _as_utc(profile.updated_at), _as_utc(portfolio.updated_at)
        )
        return {
            **_serialize_portfolio_payload(profile, portfolio),
            "updated_at": latest_updated_at.isoformat(),
        }

    if tool_name == "list_resume_templates":
        return {"templates": typst_service.get_available_resume_templates()}

    if tool_name == "list_resumes":
        limit = max(1, min(int(arguments.get("limit", 10)), 50))
        search_term = arguments.get("search_term")
        filter_params = ResumeFilter(
            skip=0,
            limit=limit,
            sort_by="updated_desc",
            search_term=str(search_term).strip() if search_term else None,
        )
        resumes = await resume_service.filter_resumes(
            user_id=user_id, filter_params=filter_params
        )
        total = await resume_service.count_resumes(
            user_id=user_id, filter_params=filter_params
        )
        return {
            "total": total,
            "items": [_serialize_resume_summary(r) for r in resumes],
        }

    if tool_name == "get_resume":
        rid = parse_object_id(str(arguments.get("resume_id", "")), "resume_id")
        resume = await resume_service.get_resume_by_id(resume_id=rid, user_id=user_id)
        storage = get_storage_provider()
        return {
            **_serialize_resume_summary(resume),
            "content": resume.content,
            "match_analysis": (
                resume.match_analysis.model_dump(mode="json")
                if resume.match_analysis
                else None
            ),
            "pdf_url": (
                storage.get_url(resume.resume_pdf_key)
                if resume.resume_pdf_key
                else None
            ),
        }

    if tool_name == "fit_resume_pages":
        rid = parse_object_id(str(arguments.get("resume_id", "")), "resume_id")
        target_pages = arguments.get("target_pages")
        if target_pages not in (1, 2):
            raise ValueError("target_pages must be 1 or 2.")
        include_base64 = bool(arguments.get("include_pdf_base64", False))

        resume = await resume_service.get_resume_by_id(resume_id=rid, user_id=user_id)
        if not resume.content:
            raise ValueError("Resume has no content yet.")
        pdf_bytes, fit_result = await resume_generation_service.fit_resume_pages(
            resume_id=rid, target_pages=target_pages
        )
        storage = get_storage_provider()
        pdf_key = await storage.save_resume_pdf(pdf_bytes, str(rid))
        updated = await resume_service.set_resume_pdf_key(
            resume_id=rid, user_id=user_id, pdf_key=pdf_key
        )
        filename = build_resume_pdf_filename(updated.company_name, updated.job_title)
        result: dict[str, Any] = {
            "resume": _serialize_resume_summary(updated),
            "target_pages": fit_result.target_pages,
            "actual_pages": fit_result.actual_pages,
            "last_page_fill_ratio": fit_result.last_page_fill_ratio,
            "layout_density": fit_result.layout_density,
            "iterations": fit_result.iterations,
            "status": fit_result.status,
            "message": fit_result.message,
            "pdf_url": storage.get_url(pdf_key),
            "filename": filename,
        }
        if include_base64 and pdf_bytes:
            result["pdf_base64"] = base64.b64encode(pdf_bytes).decode("ascii")
            result["size_bytes"] = len(pdf_bytes)
        return result

    if tool_name == "get_resume_pdf":
        rid = parse_object_id(str(arguments.get("resume_id", "")), "resume_id")
        force = bool(arguments.get("force", False))
        include_base64 = bool(arguments.get("include_base64", True))

        resume = await resume_service.get_resume_by_id(resume_id=rid, user_id=user_id)
        storage = get_storage_provider()
        pdf_bytes: bytes
        if resume.resume_pdf_key and not force:
            pdf_bytes = await storage.get_file(resume.resume_pdf_key)
            pdf_key = resume.resume_pdf_key
        else:
            profile = await profile_service.get_profile_by_id(resume.profile_id)
            pdf_bytes = await resume_generation_service.compile_pdf(resume, profile)
            pdf_key = await storage.save_resume_pdf(pdf_bytes, str(rid))
            await resume_service.set_resume_pdf_key(
                resume_id=rid, user_id=user_id, pdf_key=pdf_key
            )

        filename = build_resume_pdf_filename(resume.company_name, resume.job_title)
        payload: dict[str, Any] = {
            "resume_id": str(rid),
            "pdf_url": storage.get_url(pdf_key),
            "filename": filename,
            "size_bytes": len(pdf_bytes),
        }
        if include_base64:
            payload["pdf_base64"] = base64.b64encode(pdf_bytes).decode("ascii")
        return payload

    if tool_name == "create_cover_letter":
        rid = parse_object_id(str(arguments.get("resume_id", "")), "resume_id")
        generate_pdf = bool(arguments.get("generate_pdf", True))
        # Verify resume ownership
        await resume_service.get_resume_by_id(resume_id=rid, user_id=user_id)
        profile = await profile_service.get_profile_by_user_id(user_id)
        portfolio = await portfolio_service.get_portfolio_by_user_id(user_id)
        template_id = "default"
        if profile.system_preferences and profile.system_preferences.templates:
            template_id = profile.system_preferences.templates.get(
                "default_cover_letter_template_id", "default"
            )
        cl = await cover_letter_service.create_cover_letter(
            user_id=user_id,
            profile_id=require_object_id(profile.id),
            portfolio_id=require_object_id(portfolio.id),
            resume_id=rid,
            template_id=template_id,
        )
        cl_id = require_object_id(cl.id)
        await cover_letter_generation_service.generate_cover_letter_content(
            cover_letter_id=cl_id
        )
        if generate_pdf:
            await cover_letter_generation_service.generate_pdf(cl_id)
        cl = await cover_letter_service.get_cover_letter_by_id(
            cover_letter_id=cl_id, user_id=user_id
        )
        storage = get_storage_provider()
        return {
            "id": str(cl.id),
            "resume_id": str(cl.resume_id),
            "template_id": cl.template_id,
            "content": cl.content,
            "has_pdf": bool(cl.cover_letter_pdf_key),
            "pdf_url": (
                storage.get_url(cl.cover_letter_pdf_key)
                if cl.cover_letter_pdf_key
                else None
            ),
        }

    if tool_name == "list_applications":
        limit = max(1, min(int(arguments.get("limit", 20)), 50))
        status_filter = arguments.get("status")
        items, total = await application_service.list_applications(
            user_id=user_id,
            status=str(status_filter) if status_filter else None,
            skip=0,
            limit=limit,
        )
        return {
            "total": total,
            "items": [
                {
                    "id": str(app.id),
                    "company_name": app.company_name,
                    "job_title": app.job_title,
                    "job_url": app.job_url,
                    "status": app.status,
                    "resume_id": str(app.resume_id) if app.resume_id else None,
                    "cover_letter_id": (
                        str(app.cover_letter_id) if app.cover_letter_id else None
                    ),
                    "updated_at": app.updated_at.isoformat()
                    if app.updated_at
                    else None,
                }
                for app in items
            ],
        }

    if tool_name == "audit_portfolio_bullets":
        raw_sections = arguments.get("sections")
        if raw_sections is not None:
            if not isinstance(raw_sections, list):
                raise ValueError("sections must be a list of portfolio sections.")
            report = portfolio_bullet_service.audit_sections(raw_sections)
        else:
            portfolio = await portfolio_service.get_portfolio_by_user_id(user_id)
            report = portfolio_bullet_service.audit_sections(portfolio.sections)
        return report.model_dump(mode="json")

    if tool_name == "upsert_portfolio_entry":
        upsert_req = UpsertPortfolioEntryRequest.model_validate(arguments)
        result = await portfolio_sync_service.upsert_entry(
            user_id=user_id,
            request=upsert_req,
        )
        return result.model_dump(mode="json")

    raise ValueError(f"Unknown tool: {tool_name}")
