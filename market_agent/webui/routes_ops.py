from __future__ import annotations

import sqlite3
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from market_agent.db import mark_email_status
from market_agent.webui.controller import DaemonController, DryRunLockedError, RunConflictError
from market_agent.webui.http_helpers import (
    db_error_json,
    error_json,
    parse_optional_bool,
    read_json_body,
    validate_user_id_slug,
)
from market_agent.webui.queries import (
    clear_rate_limit_bucket,
    delete_processed_email,
    get_overview_metrics,
    get_rate_limit_summary,
    get_sanitized_diagnostics,
    list_processed_emails,
    list_webhook_events,
    read_user_preview_html,
    user_exists,
)


def _controller(request: Request) -> DaemonController:
    return request.app.state.controller


def _parse_int_param(raw: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(val, maximum))


def _resolve_existing_uid(raw_uid: str) -> tuple[str | None, JSONResponse | None]:
    try:
        uid = validate_user_id_slug(raw_uid)
    except ValueError as exc:
        return None, error_json(str(exc), 400)
    if not user_exists(uid):
        return None, error_json(f"User '{uid}' not found.", 404)
    return uid, None


def handle_overview(request: Request) -> JSONResponse:
    ctrl = _controller(request)
    return JSONResponse(
        {
            "metrics": get_overview_metrics(),
            "daemon": ctrl.status(),
            "activity": ctrl.recent_activity(40),
            "jobs": ctrl.recent_jobs(20),
        }
    )


def handle_daemon_status(request: Request) -> JSONResponse:
    return JSONResponse({"daemon": _controller(request).status()})


async def handle_daemon_start(request: Request) -> JSONResponse:
    body, err = await read_json_body(request, allow_empty=True)
    if err is not None:
        return err
    payload = body or {}
    dry_run, bool_err = parse_optional_bool(payload, "dry_run", None)
    if bool_err is not None:
        return bool_err
    poll_seconds = _parse_int_param(payload.get("poll_seconds"), 10, minimum=0, maximum=3600)
    schedule_seconds = _parse_int_param(payload.get("schedule_seconds"), 2, minimum=1, maximum=300)
    workers = _parse_int_param(payload.get("workers"), 8, minimum=1, maximum=32)
    try:
        status = await run_in_threadpool(
            _controller(request).start,
            poll_seconds=poll_seconds,
            schedule_seconds=schedule_seconds,
            workers=workers,
            dry_run=dry_run,
        )
    except DryRunLockedError as exc:
        return error_json(str(exc), 403)
    except RunConflictError as exc:
        return error_json(str(exc), 409)
    return JSONResponse({"daemon": status})


def handle_daemon_stop(request: Request) -> JSONResponse:
    return JSONResponse({"daemon": _controller(request).stop()})


async def handle_daemon_config(request: Request) -> JSONResponse:
    body, err = await read_json_body(request)
    if err is not None:
        return err
    dry_run = (body or {}).get("dry_run")
    if not isinstance(dry_run, bool):
        return error_json("dry_run must be a boolean.", 400)
    try:
        status = await run_in_threadpool(_controller(request).set_default_dry_run, dry_run)
    except DryRunLockedError as exc:
        return error_json(str(exc), 403)
    return JSONResponse({"daemon": status})


async def _parse_tick_request(
    request: Request,
) -> tuple[tuple[str | None, str | None, bool] | None, JSONResponse | None]:
    body, err = await read_json_body(request, allow_empty=True)
    if err is not None:
        return None, err
    payload = body or {}
    dry_run, bool_err = parse_optional_bool(payload, "dry_run", True)
    if bool_err is not None:
        return None, bool_err
    raw_uid = str(payload.get("user_id") or "").strip() or None
    if raw_uid is not None:
        raw_uid, uid_err = await run_in_threadpool(_resolve_existing_uid, raw_uid)
        if uid_err is not None:
            return None, uid_err
    sched_id = str(payload.get("run_schedule_id") or "").strip() or None
    return (raw_uid, sched_id, bool(dry_run)), None


async def handle_trigger_tick(request: Request) -> JSONResponse:
    parsed, err = await _parse_tick_request(request)
    if err is not None or parsed is None:
        return err or error_json("Invalid request.", 400)
    raw_uid, run_schedule_id, dry_run = parsed
    try:
        job = await run_in_threadpool(
            _controller(request).trigger_tick,
            user_id=raw_uid,
            run_schedule_id=run_schedule_id,
            dry_run=dry_run,
        )
    except DryRunLockedError as exc:
        return error_json(str(exc), 403)
    except RunConflictError as exc:
        return error_json(str(exc), 409)
    return JSONResponse({"job": job}, status_code=202)


async def _parse_prompt_request(
    request: Request,
) -> tuple[tuple[str, str, bool] | None, JSONResponse | None]:
    body, err = await read_json_body(request)
    if err is not None:
        return None, err
    payload = body or {}
    dry_run, bool_err = parse_optional_bool(payload, "dry_run", True)
    if bool_err is not None:
        return None, bool_err
    uid, uid_err = await run_in_threadpool(_resolve_existing_uid, str(payload.get("user_id") or ""))
    if uid_err is not None:
        return None, uid_err
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        return None, error_json("prompt is required.", 400)
    return (uid or "", prompt, bool(dry_run)), None


async def handle_trigger_prompt(request: Request) -> JSONResponse:
    parsed, err = await _parse_prompt_request(request)
    if err is not None or parsed is None:
        return err or error_json("Invalid request.", 400)
    uid, prompt, dry_run = parsed
    try:
        job = await run_in_threadpool(
            _controller(request).trigger_prompt,
            user_id=uid,
            prompt=prompt,
            dry_run=dry_run,
        )
    except DryRunLockedError as exc:
        return error_json(str(exc), 403)
    except RunConflictError as exc:
        return error_json(str(exc), 409)
    return JSONResponse({"job": job}, status_code=202)


def handle_list_jobs(request: Request) -> JSONResponse:
    return JSONResponse({"jobs": _controller(request).recent_jobs(30)})


async def handle_quick_command(request: Request) -> JSONResponse:
    uid, err = await run_in_threadpool(_resolve_existing_uid, request.path_params.get("user_id", ""))
    if err is not None:
        return err
    body, body_err = await read_json_body(request)
    if body_err is not None:
        return body_err
    payload = body or {}
    dry_run, bool_err = parse_optional_bool(payload, "dry_run", True)
    if bool_err is not None:
        return bool_err
    command = str(payload.get("command") or "").strip()
    try:
        result = await run_in_threadpool(
            _controller(request).run_quick_command,
            user_id=uid or "",
            command=command,
            dry_run=bool(dry_run),
        )
    except DryRunLockedError as exc:
        return error_json(str(exc), 403)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    return JSONResponse(result)


def handle_get_preview(request: Request) -> JSONResponse:
    uid, err = _resolve_existing_uid(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    return JSONResponse({"user_id": uid, **read_user_preview_html(uid or "")})


def handle_list_emails(request: Request) -> JSONResponse:
    uid_raw = (request.query_params.get("user_id") or "").strip() or None
    status = (request.query_params.get("status") or "").strip() or None
    limit = _parse_int_param(request.query_params.get("limit"), 100, minimum=1, maximum=500)
    try:
        items = list_processed_emails(user_id=uid_raw, status=status, limit=limit)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    return JSONResponse({"emails": items})


async def handle_mark_email(request: Request) -> JSONResponse:
    body, err = await read_json_body(request)
    if err is not None:
        return err
    payload = body or {}
    uid, uid_err = await run_in_threadpool(_resolve_existing_uid, str(payload.get("user_id") or ""))
    if uid_err is not None:
        return uid_err
    email_id = str(payload.get("email_id") or "").strip()
    status = str(payload.get("status") or "").strip()
    try:
        await run_in_threadpool(mark_email_status, uid or "", email_id, status)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    return JSONResponse({"user_id": uid, "email_id": email_id, "status": status.lower()})


def handle_delete_email(request: Request) -> JSONResponse:
    uid, err = _resolve_existing_uid(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    email_id = (request.path_params.get("email_id") or "").strip()
    try:
        deleted = delete_processed_email(uid or "", email_id)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    if not deleted:
        return error_json("Email record not found.", 404)
    return JSONResponse({"deleted": True, "user_id": uid, "email_id": email_id})


def handle_list_webhooks(request: Request) -> JSONResponse:
    limit = _parse_int_param(request.query_params.get("limit"), 100, minimum=1, maximum=500)
    return JSONResponse({"events": list_webhook_events(limit=limit)})


def handle_rate_limits(request: Request) -> JSONResponse:
    uid, err = _resolve_existing_uid(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    return JSONResponse(get_rate_limit_summary(uid or ""))


async def handle_clear_rate_limits(request: Request) -> JSONResponse:
    uid, err = await run_in_threadpool(_resolve_existing_uid, request.path_params.get("user_id", ""))
    if err is not None:
        return err
    body, body_err = await read_json_body(request, allow_empty=True)
    if body_err is not None:
        return body_err
    bucket = str((body or {}).get("bucket") or "").strip() or None
    try:
        cleared = await run_in_threadpool(clear_rate_limit_bucket, uid or "", bucket=bucket)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    return JSONResponse({"user_id": uid, "bucket": bucket, "cleared": cleared})


def handle_diagnostics(request: Request) -> JSONResponse:
    ctrl = _controller(request)
    return JSONResponse(get_sanitized_diagnostics(dry_run_locked=ctrl.is_dry_run_locked()))


__all__ = [
    "handle_clear_rate_limits",
    "handle_daemon_config",
    "handle_daemon_start",
    "handle_daemon_status",
    "handle_daemon_stop",
    "handle_delete_email",
    "handle_diagnostics",
    "handle_get_preview",
    "handle_list_emails",
    "handle_list_jobs",
    "handle_list_webhooks",
    "handle_mark_email",
    "handle_overview",
    "handle_quick_command",
    "handle_rate_limits",
    "handle_trigger_prompt",
    "handle_trigger_tick",
]
