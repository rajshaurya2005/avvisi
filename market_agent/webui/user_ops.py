from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path
from typing import Any, Callable

from market_agent.core.mail_headers import extract_email_address
from market_agent.core.time_utils import utc_now_iso
from market_agent.storage.connection import get_user_lock, immediate_transaction
from market_agent.storage.migrations import init_db
from market_agent.storage.profile_rules import (
    EMPTY_PROFILE,
    _deep_merge,
    _validate_profile_constraints,
    _validate_update_patch,
)
from market_agent.storage.profiles import (
    _PROFILE_FACADES,
    _load_profile_from_conn,
    _save_profile_to_conn,
    _sync_user_schedules,
)
from market_agent.storage.users import create_user
from market_agent.webui.http_helpers import validate_user_id_slug


class UserNotFoundError(LookupError):
    pass


def mutate_existing_user(
    user_id: str,
    mutator: Callable[[dict[str, Any]], dict[str, Any] | None],
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    uid = validate_user_id_slug(user_id)
    init_db(db_path)
    with get_user_lock(uid), immediate_transaction(db_path, facades=_PROFILE_FACADES) as conn:
        current, existed = _load_profile_from_conn(conn, uid)
        if not existed:
            raise UserNotFoundError(f"User '{uid}' not found.")
        result = mutator(current)
        updated = current if result is None else result
        _save_profile_to_conn(conn, uid, updated)
        final, _ = _load_profile_from_conn(conn, uid)
        return final


def update_existing_profile(
    user_id: str,
    updates: dict[str, Any],
    *,
    replace_lists: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    _validate_update_patch(updates)
    return mutate_existing_user(
        user_id,
        lambda current: _deep_merge(current, updates, replace_lists=replace_lists),
        db_path=db_path,
    )


def reset_existing_thread(user_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    def _clear(current: dict[str, Any]) -> dict[str, Any]:
        inbox = dict(current.get("inbox") or {})
        inbox["thread"] = {
            "subject": "",
            "root_message_id": "",
            "last_message_id": "",
            "references": [],
        }
        current["inbox"] = inbox
        return current

    return mutate_existing_user(user_id, _clear, db_path=db_path)


def _persist_identity_update(
    conn: sqlite3.Connection,
    uid: str,
    profile: dict[str, Any],
    clean_email: str,
    clean_reply_to: str,
    timezone: str,
) -> None:
    clean = _deep_merge(EMPTY_PROFILE, profile, replace_lists=True)
    clean["user"]["email"] = clean_email
    clean["user"]["timezone"] = timezone
    clean["inbox"]["reply_to"] = clean_reply_to
    _validate_profile_constraints(clean)
    schedules = list(clean.pop("schedules", []) or [])
    inbox = dict(clean.get("inbox") or {})
    inbox.pop("processed_email_ids", None)
    clean["inbox"] = inbox
    try:
        conn.execute(
            """
            UPDATE users
            SET email = ?, reply_to = ?, profile_json = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (clean_email, clean_reply_to, json.dumps(clean), utc_now_iso(), uid),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(
            f"Cannot save user '{uid}': email/reply_to conflicts with an existing user."
        ) from exc
    _sync_user_schedules(conn, uid, schedules)


def upsert_user_identity(
    user_id: str,
    *,
    email: str,
    reply_to: str = "",
    timezone: str = "UTC",
    clear_reply_to: bool = False,
    db_path: Path | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    uid = validate_user_id_slug(user_id)
    clean_email = extract_email_address(email)
    clean_reply_to = "" if clear_reply_to else extract_email_address(reply_to)
    init_db(db_path)
    with get_user_lock(uid), immediate_transaction(db_path, facades=_PROFILE_FACADES) as conn:
        current, existed = _load_profile_from_conn(conn, uid)
        if existed:
            resolved_reply = "" if clear_reply_to else (clean_reply_to or current["inbox"].get("reply_to") or "")
            _persist_identity_update(conn, uid, current, clean_email, resolved_reply, timezone)
            profile, _ = _load_profile_from_conn(conn, uid)
            info = {
                "user_id": uid,
                "email": profile["user"]["email"],
                "reply_to": profile["inbox"]["reply_to"],
                "timezone": profile["user"]["timezone"],
            }
            return info, profile
    info = create_user(uid, email=clean_email, reply_to=clean_reply_to, timezone=timezone, db_path=db_path)
    if clear_reply_to and info.get("reply_to"):
        return upsert_user_identity(
            uid,
            email=clean_email,
            reply_to="",
            timezone=timezone,
            clear_reply_to=True,
            db_path=db_path,
        )
    with get_user_lock(uid), immediate_transaction(db_path, facades=_PROFILE_FACADES) as conn:
        profile, _ = _load_profile_from_conn(conn, uid)
    return info, copy.deepcopy(profile)


__all__ = [
    "UserNotFoundError",
    "mutate_existing_user",
    "reset_existing_thread",
    "update_existing_profile",
    "upsert_user_identity",
]
