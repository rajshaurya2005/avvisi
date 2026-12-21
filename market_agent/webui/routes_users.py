from __future__ import annotations

import sqlite3
from typing import Any

from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from market_agent.config_store import load_profile
from market_agent.db import list_users
from market_agent.schemas import ProfileUpdatePatch
from market_agent.webui.http_helpers import (
    db_error_json,
    error_json,
    format_validation_error,
    parse_optional_bool,
    read_json_body,
    validate_email,
    validate_timezone,
    validate_user_id_slug,
)
from market_agent.webui.queries import delete_user, read_user_preview_html, user_exists
from market_agent.webui.user_ops import (
    UserNotFoundError,
    mutate_existing_user,
    reset_existing_thread,
    update_existing_profile,
    upsert_user_identity,
)


def _validate_uid_or_error(raw_uid: str) -> tuple[str | None, JSONResponse | None]:
    try:
        return validate_user_id_slug(raw_uid), None
    except ValueError as exc:
        return None, error_json(str(exc), 400)


def _validate_contact_fields(body: dict[str, Any]) -> tuple[tuple[str, str, str, bool] | None, JSONResponse | None]:
    email = str(body.get("email") or "").strip()
    if not validate_email(email):
        return None, error_json("A valid email address is required.", 400)
    reply_to = str(body.get("reply_to") or "").strip()
    if reply_to and not validate_email(reply_to):
        return None, error_json("reply_to must be a valid email address.", 400)
    timezone = str(body.get("timezone") or "UTC").strip() or "UTC"
    if not validate_timezone(timezone):
        return None, error_json(f"Invalid IANA timezone '{timezone}'.", 400)
    clear_reply, bool_err = parse_optional_bool(body, "clear_reply_to", False)
    if bool_err is not None:
        return None, bool_err
    return (email, reply_to, timezone, bool(clear_reply)), None


def _validate_user_payload(body: dict[str, Any]) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    uid, err = _validate_uid_or_error(str(body.get("user_id") or ""))
    if err is not None:
        return None, err
    contact, contact_err = _validate_contact_fields(body)
    if contact_err is not None:
        return None, contact_err
    email, reply_to, timezone, clear_reply = contact or ("", "", "UTC", False)
    return {
        "user_id": uid or "",
        "email": email,
        "reply_to": reply_to,
        "timezone": timezone,
        "clear_reply_to": clear_reply,
    }, None


def handle_list_users(_request: Request) -> JSONResponse:
    return JSONResponse({"users": list_users()})


async def handle_upsert_user(request: Request) -> JSONResponse:
    body, err = await read_json_body(request)
    if err is not None:
        return err
    validated, val_err = _validate_user_payload(body or {})
    if val_err is not None:
        return val_err
    payload = validated or {}
    try:
        info, profile = await run_in_threadpool(
            upsert_user_identity,
            payload["user_id"],
            email=payload["email"],
            reply_to=payload["reply_to"],
            timezone=payload["timezone"],
            clear_reply_to=payload["clear_reply_to"],
        )
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    return JSONResponse({"user": info, "profile": profile}, status_code=200)


def handle_get_user(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    if uid is None or not user_exists(uid):
        return error_json(f"User '{uid}' not found.", 404)
    profile = load_profile(user_id=uid)
    preview = read_user_preview_html(uid)
    return JSONResponse(
        {
            "user_id": uid,
            "profile": profile,
            "preview_meta": {
                "exists": preview["exists"],
                "updated_at": preview["updated_at"],
                "bytes": preview["bytes"],
            },
        }
    )


def _parse_profile_patch(body: dict[str, Any]) -> tuple[dict[str, Any] | None, bool, JSONResponse | None]:
    replace_lists, bool_err = parse_optional_bool(body, "replace_lists", True)
    if bool_err is not None:
        return None, True, bool_err
    updates_raw = body.get("updates") if "updates" in body else body
    if not isinstance(updates_raw, dict):
        return None, bool(replace_lists), error_json("updates must be a JSON object.", 400)
    try:
        validated = ProfileUpdatePatch.model_validate(updates_raw)
    except ValidationError as exc:
        return None, bool(replace_lists), error_json(format_validation_error(exc), 400)
    return validated.model_dump(exclude_unset=True), bool(replace_lists), None


async def handle_update_profile(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    body, body_err = await read_json_body(request)
    if body_err is not None:
        return body_err
    clean_updates, replace_lists, patch_err = _parse_profile_patch(body or {})
    if patch_err is not None:
        return patch_err
    try:
        updated = await run_in_threadpool(
            update_existing_profile,
            uid or "",
            clean_updates or {},
            replace_lists=replace_lists,
        )
    except UserNotFoundError as exc:
        return error_json(str(exc), 404)
    except ValueError as exc:
        return error_json(str(exc), 400)
    except sqlite3.Error:
        return db_error_json()
    return JSONResponse({"user_id": uid, "profile": updated})


def _apply_onboarding_patch(
    current: dict[str, Any],
    *,
    completed: bool | None,
    reset_intro: bool,
) -> dict[str, Any]:
    ob = dict(current.get("onboarding") or {})
    if completed is not None:
        ob["completed"] = completed
    if reset_intro:
        ob["intro_sent_at"] = None
    current["onboarding"] = ob
    return current


async def handle_update_onboarding(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    body, body_err = await read_json_body(request)
    if body_err is not None:
        return body_err
    completed, comp_err = parse_optional_bool(body or {}, "completed", None)
    if comp_err is not None:
        return comp_err
    reset_intro, intro_err = parse_optional_bool(body or {}, "reset_intro", False)
    if intro_err is not None:
        return intro_err
    try:
        updated = await run_in_threadpool(
            mutate_existing_user,
            uid or "",
            lambda cur: _apply_onboarding_patch(cur, completed=completed, reset_intro=bool(reset_intro)),
        )
    except UserNotFoundError as exc:
        return error_json(str(exc), 404)
    except sqlite3.Error:
        return db_error_json()
    return JSONResponse({"user_id": uid, "onboarding": updated.get("onboarding")})


def handle_reset_thread(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    try:
        updated = reset_existing_thread(uid or "")
    except UserNotFoundError as exc:
        return error_json(str(exc), 404)
    except sqlite3.Error:
        return db_error_json()
    return JSONResponse({"user_id": uid, "thread": (updated.get("inbox") or {}).get("thread")})


def handle_delete_user(request: Request) -> JSONResponse:
    uid, err = _validate_uid_or_error(request.path_params.get("user_id", ""))
    if err is not None:
        return err
    try:
        deleted = delete_user(uid or "")
    except sqlite3.Error:
        return db_error_json()
    if not deleted:
        return error_json(f"User '{uid}' not found.", 404)
    return JSONResponse({"deleted": True, "user_id": uid})


__all__ = [
    "handle_delete_user",
    "handle_get_user",
    "handle_list_users",
    "handle_reset_thread",
    "handle_update_onboarding",
    "handle_update_profile",
    "handle_upsert_user",
]
