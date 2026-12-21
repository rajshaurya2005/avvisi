from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from market_agent.config_store import load_profile
from market_agent.core.time_utils import utc_now
from market_agent.db import reset_schedule_failure
from market_agent.dispatcher.commands import _resume_single_schedule
from market_agent.scheduler import compute_next_run_at, format_utc_iso, parse_utc_iso, remove_schedule_by_id
from market_agent.schemas import ScheduleUpsertInput
from market_agent.tools.schedule_helpers import _build_schedule_payload
from market_agent.webui.http_helpers import (
    db_error_json,
    error_json,
    format_validation_error,
    read_json_body,
    validate_user_id_slug,
)
from market_agent.webui.queries import user_exists
from market_agent.webui.user_ops import UserNotFoundError, mutate_existing_user


def _validate_uid_or_error(raw_uid: str) -> tuple[str | None, JSONResponse | None]:
    try:
        return validate_user_id_slug(raw_uid), None
    except ValueError as exc:
        return None, error_json(str(exc), 400)


def _decorate_schedule(sched: dict[str, Any], now: dt.datetime) -> dict[str, Any]:
    out = dict(sched)
    backoff_dt = parse_utc_iso(sched.get("backoff_until"))
    next_dt = parse_utc_iso(sched.get("next_run_at"))
    if not bool(sched.get("enabled", True)):
        out["status"] = "paused"
    elif backoff_dt is not None and backoff_dt > now:
        out["status"] = "backed_off"
    elif next_dt is not None and next_dt <= now:
        out["status"] = "due"
    else:
        out["status"] = "active"
    return out


def _decorated_schedules(profile: dict[str, Any], now: dt.datetime) -> list[dict[str, Any]]:
    return [_decorate_schedule(s, now) for s in (profile.get("schedules") or []) if isinstance(s, dict)]


def handle_list_schedules(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    if uid is None or not user_exists(uid):
        return error_json(f"User '{uid}' not found.", 404)
    profile = load_profile(user_id=uid)
    return JSONResponse({"user_id": uid, "schedules": _decorated_schedules(profile, utc_now())})


def _parse_upsert_body(body: dict[str, Any]) -> tuple[ScheduleUpsertInput | None, JSONResponse | None]:
    if isinstance(body.get("kind"), str):
        body["kind"] = body["kind"].strip().lower()
    try:
        return ScheduleUpsertInput.model_validate(body), None
    except ValidationError as exc:
        return None, error_json(format_validation_error(exc), 400)


def _preserve_existing_fields(
    sched: dict[str, Any],
    existing: dict[str, Any] | None,
    validated: ScheduleUpsertInput,
) -> None:
    if existing is None:
        sched["last_run_at"] = None
        return
    for key in ("last_error", "last_error_at"):
        if existing.get(key):
            sched[key] = existing[key]
    same_once_target = (
        validated.kind == "once"
        and existing.get("last_run_at")
        and existing.get("run_at") == sched.get("run_at")
    )
    if same_once_target:
        sched["last_run_at"] = existing["last_run_at"]
        sched["enabled"] = False
        return
    sched["last_run_at"] = existing.get("last_run_at") if validated.kind != "once" else None


def _resolve_tz_name(current: dict[str, Any], tz_override: str | None) -> tuple[str, str]:
    default_tz = (current.get("user") or {}).get("timezone") or "UTC"
    tz_name = tz_override or default_tz
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise ValueError(f"Unknown timezone '{tz_name}'.") from exc
    return default_tz, tz_name


def _find_schedule_index(schedules: list[Any], schedule_id: str) -> int | None:
    for idx, item in enumerate(schedules):
        if isinstance(item, dict) and item.get("id") == schedule_id:
            return idx
    return None


def _compute_next_slot(
    sched: dict[str, Any],
    validated: ScheduleUpsertInput,
    default_tz: str,
    now_utc: dt.datetime,
) -> str | None:
    if sched["enabled"] and validated.kind == "interval" and validated.start_immediately:
        return format_utc_iso(now_utc)
    return compute_next_run_at(sched, default_timezone=default_tz, after_utc=now_utc)


def _apply_upsert_in_tx(
    current: dict[str, Any],
    validated: ScheduleUpsertInput,
    now_utc: dt.datetime,
) -> dict[str, Any]:
    default_tz, tz_name = _resolve_tz_name(current, validated.timezone)
    sched, build_err = _build_schedule_payload(validated, tz_name)
    if build_err is not None or sched is None:
        raise ValueError(build_err or "Invalid schedule.")
    schedules = list(current.get("schedules") or [])
    existing_idx = _find_schedule_index(schedules, validated.schedule_id)
    existing = schedules[existing_idx] if existing_idx is not None else None
    _preserve_existing_fields(sched, existing, validated)
    sched["next_run_at"] = _compute_next_slot(sched, validated, default_tz, now_utc)
    if existing_idx is not None:
        schedules[existing_idx] = sched
    else:
        schedules.append(sched)
    current["schedules"] = schedules
    return current


async def _parse_upsert_request(
    request: Request,
) -> tuple[tuple[str, ScheduleUpsertInput] | None, JSONResponse | None]:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return None, err
    body, body_err = await read_json_body(request)
    if body_err is not None:
        return None, body_err
    validated, val_err = _parse_upsert_body(body or {})
    if val_err is not None or validated is None:
        return None, val_err or error_json("Invalid schedule.", 400)
    return (uid or "", validated), None


async def handle_upsert_schedule(request: Request) -> JSONResponse:
    parsed, err = await _parse_upsert_request(request)
    if err is not None or parsed is None:
        return err or error_json("Invalid request.", 400)
    uid, validated = parsed
    now = utc_now()
    try:
        updated = await run_in_threadpool(
            mutate_existing_user,
            uid,
            lambda cur: _apply_upsert_in_tx(cur, validated, now),
        )
    except UserNotFoundError as exc:
        return error_json(str(exc), 404)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    items = _decorated_schedules(updated, now)
    saved = next((item for item in items if item.get("id") == validated.schedule_id), None)
    return JSONResponse({"user_id": uid, "schedule": saved, "schedules": items})


def handle_delete_schedule(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    if uid is None or not user_exists(uid):
        return error_json(f"User '{uid}' not found.", 404)
    sid = (request.path_params.get("schedule_id") or "").strip()
    try:
        outcome = remove_schedule_by_id(sid, user_id=uid)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    if not outcome.get("removed"):
        return error_json(f"Schedule '{sid}' not found.", 404)
    return JSONResponse({"user_id": uid, "removed": True, "schedule_id": sid})


def _apply_toggle_to_item(sched: dict[str, Any], enabled: bool, default_tz: str, now_utc: dt.datetime) -> None:
    if enabled and str(sched.get("kind") or "").lower() == "once" and sched.get("last_run_at"):
        raise ValueError("Completed one-shot schedules cannot be re-enabled without a new run_at.")
    if enabled:
        _resume_single_schedule(sched, default_tz, now_utc)
        return
    sched["enabled"] = False
    sched["next_run_at"] = None


def _toggle_single_schedule(
    current: dict[str, Any],
    sid: str,
    enabled: bool,
    now_utc: dt.datetime,
    found: list[bool],
) -> dict[str, Any]:
    default_tz = (current.get("user") or {}).get("timezone") or "UTC"
    schedules = list(current.get("schedules") or [])
    idx = _find_schedule_index(schedules, sid)
    if idx is not None:
        found.append(True)
        _apply_toggle_to_item(schedules[idx], enabled, default_tz, now_utc)
    current["schedules"] = schedules
    return current


async def _parse_toggle_request(
    request: Request,
) -> tuple[tuple[str, str, bool] | None, JSONResponse | None]:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return None, err
    sid = (request.path_params.get("schedule_id") or "").strip()
    body, body_err = await read_json_body(request)
    if body_err is not None:
        return None, body_err
    enabled = (body or {}).get("enabled")
    if not isinstance(enabled, bool):
        return None, error_json("enabled must be a boolean.", 400)
    return (uid or "", sid, enabled), None


async def handle_toggle_schedule(request: Request) -> JSONResponse:
    parsed, err = await _parse_toggle_request(request)
    if err is not None or parsed is None:
        return err or error_json("Invalid request.", 400)
    uid, sid, enabled = parsed
    found: list[bool] = []
    now = utc_now()
    try:
        updated = await run_in_threadpool(
            mutate_existing_user,
            uid,
            lambda cur: _toggle_single_schedule(cur, sid, enabled, now, found),
        )
    except UserNotFoundError as exc:
        return error_json(str(exc), 404)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    if not found:
        return error_json(f"Schedule '{sid}' not found.", 404)
    return JSONResponse({"user_id": uid, "schedules": _decorated_schedules(updated, now)})


def handle_reset_backoff(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    if uid is None or not user_exists(uid):
        return error_json(f"User '{uid}' not found.", 404)
    sid = (request.path_params.get("schedule_id") or "").strip()
    try:
        cleared = reset_schedule_failure(uid, sid)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    if not cleared:
        return error_json(f"Schedule '{sid}' not found.", 404)
    return JSONResponse({"user_id": uid, "schedule_id": sid, "reset": True})


def _pause_all_mutator(current: dict[str, Any]) -> dict[str, Any]:
    schedules = list(current.get("schedules") or [])
    for sched in schedules:
        if isinstance(sched, dict):
            sched["enabled"] = False
            sched["next_run_at"] = None
    current["schedules"] = schedules
    return current


def _resume_all_mutator(current: dict[str, Any], now_utc: dt.datetime) -> dict[str, Any]:
    default_tz = (current.get("user") or {}).get("timezone") or "UTC"
    schedules = list(current.get("schedules") or [])
    for sched in schedules:
        if isinstance(sched, dict):
            _resume_single_schedule(sched, default_tz, now_utc)
    current["schedules"] = schedules
    return current


def _run_bulk_schedule_op(uid: str, mutator: Any, now: dt.datetime) -> JSONResponse:
    try:
        updated = mutate_existing_user(uid, mutator)
    except UserNotFoundError as exc:
        return error_json(str(exc), 404)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    return JSONResponse({"user_id": uid, "schedules": _decorated_schedules(updated, now)})


def handle_pause_all(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    return _run_bulk_schedule_op(uid or "", _pause_all_mutator, utc_now())


def handle_resume_all(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    now = utc_now()
    return _run_bulk_schedule_op(uid or "", lambda cur: _resume_all_mutator(cur, now), now)


__all__ = [
    "handle_delete_schedule",
    "handle_list_schedules",
    "handle_pause_all",
    "handle_reset_backoff",
    "handle_resume_all",
    "handle_toggle_schedule",
    "handle_upsert_schedule",
]
