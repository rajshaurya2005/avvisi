from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from market_agent.core.constants import MAX_WEBHOOK_BODY_BYTES
from market_agent.core.mail_headers import extract_email_address
from market_agent.jev_guard import scrub_sensitive_text

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
SAFE_HTTP_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})
USER_ID_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CTRL_RE = re.compile(r"[\r\n\x00-\x1f\x7f]+")


class PayloadTooLargeError(ValueError):
    pass


def safe_error_text(exc: Any, *, max_chars: int = 300) -> str:
    raw = str(exc or "").strip()
    if not raw:
        return "Unexpected error."
    cleaned = _CTRL_RE.sub(" ", scrub_sensitive_text(raw)).strip()
    if len(cleaned) > max_chars:
        return cleaned[: max_chars - 3].rstrip() + "..."
    return cleaned or "Unexpected error."


def error_json(message: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse({"error": safe_error_text(message)}, status_code=status_code)


def db_error_json() -> JSONResponse:
    return JSONResponse({"error": "Database error."}, status_code=500)


def format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors(include_url=False)[:6]:
        loc = ".".join(str(item) for item in err.get("loc") or ())
        msg = str(err.get("msg") or "invalid value")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return safe_error_text("; ".join(parts) or "Validation error.")


def validate_user_id_slug(raw_uid: str) -> str:
    cleaned = (raw_uid or "").strip().lower()
    if not USER_ID_SLUG_RE.fullmatch(cleaned):
        raise ValueError("Invalid user_id. Use lowercase letters, digits, '-' or '_' (max 64 chars).")
    return cleaned


def validate_email(raw_email: str) -> bool:
    return bool(extract_email_address(raw_email))


def validate_timezone(tz_name: str) -> bool:
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return False
    return True


def parse_optional_bool(
    body: dict[str, Any],
    key: str,
    default: bool | None = None,
) -> tuple[bool | None, JSONResponse | None]:
    if key not in body or body[key] is None:
        return default, None
    val = body[key]
    if not isinstance(val, bool):
        return None, error_json(f"{key} must be a boolean.", 400)
    return val, None


def _parse_host_port(raw_host: str, default_port: int = 80) -> tuple[str, int] | None:
    cleaned = raw_host.strip().lower()
    if not cleaned or "/" in cleaned or "@" in cleaned or " " in cleaned:
        return None
    parsed = urlparse(f"http://{cleaned}")
    if not parsed.hostname:
        return None
    try:
        port = parsed.port if parsed.port is not None else default_port
    except ValueError:
        return None
    return parsed.hostname.lower(), port


def _parse_url_origin(url_value: str) -> tuple[str, int] | None:
    parsed = urlparse(url_value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    default_port = 443 if parsed.scheme == "https" else 80
    try:
        port = parsed.port if parsed.port is not None else default_port
    except ValueError:
        return None
    return parsed.hostname.lower(), port


def is_local_host(host_header: str) -> bool:
    hp = _parse_host_port(host_header)
    return hp is not None and hp[0] in LOOPBACK_HOSTS


def is_allowed_origin(origin_header: str, host_header: str, referer_header: str = "") -> bool:
    host_hp = _parse_host_port(host_header)
    if host_hp is None or host_hp[0] not in LOOPBACK_HOSTS:
        return False
    if origin_header:
        return _parse_url_origin(origin_header) == host_hp
    if referer_header:
        return _parse_url_origin(referer_header) == host_hp
    return True


async def _read_bounded_bytes(request: Request, max_bytes: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            length = int(declared.strip())
        except ValueError:
            length = -1
        if length > max_bytes:
            raise PayloadTooLargeError("Payload too large.")
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > max_bytes:
            raise PayloadTooLargeError("Payload too large.")
        buf.extend(chunk)
    return bytes(buf)


async def read_json_body(
    request: Request,
    *,
    max_bytes: int = MAX_WEBHOOK_BODY_BYTES,
    allow_empty: bool = False,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    try:
        raw_bytes = await _read_bounded_bytes(request, max_bytes)
    except PayloadTooLargeError:
        return None, error_json(f"Request body exceeds {max_bytes} bytes.", 413)
    if not raw_bytes.strip():
        return ({}, None) if allow_empty else (None, error_json("Request body must be valid JSON.", 400))
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, error_json("Request body must be valid UTF-8 JSON.", 400)
    if not isinstance(parsed, dict):
        return None, error_json("JSON body must be an object.", 400)
    return parsed, None


__all__ = [
    "LOOPBACK_HOSTS",
    "PayloadTooLargeError",
    "SAFE_HTTP_METHODS",
    "USER_ID_SLUG_RE",
    "db_error_json",
    "error_json",
    "format_validation_error",
    "is_allowed_origin",
    "is_local_host",
    "parse_optional_bool",
    "read_json_body",
    "safe_error_text",
    "validate_email",
    "validate_timezone",
    "validate_user_id_slug",
]
