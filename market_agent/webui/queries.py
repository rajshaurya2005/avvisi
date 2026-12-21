from __future__ import annotations

import datetime as dt
import os
import sqlite3
from pathlib import Path
from typing import Any

from market_agent.config_store import get_profile_path
from market_agent.core.constants import (
    COOLDOWN_REPLY_HOURLY_LIMIT,
    INBOUND_DAILY_LIMIT,
    INBOUND_HOURLY_LIMIT,
    MAX_CRYPTO,
    MAX_DAILY_TIMES,
    MAX_FEEDBACK_RULES,
    MAX_FEEDS,
    MAX_METALS,
    MAX_SCHEDULES,
    MAX_TICKERS,
    MAX_TOPICS,
    MIN_INTERVAL_MINUTES,
    OUTBOUND_DAILY_LIMIT,
    SPOT_METAL_CODES,
    VALID_EMAIL_STATUSES,
    WEB_SEARCH_DAILY_LIMIT,
)
from market_agent.core.time_utils import (
    get_min_interval_minutes,
    get_schedule_lead_time_seconds,
    utc_now,
    utc_now_iso,
)
from market_agent.guards.client import get_jev_model, guard_mode, is_jev_configured
from market_agent.research.model_router import parse_allowed_models, resolve_tier_models
from market_agent.storage.connection import get_user_lock, immediate_transaction, open_db
from market_agent.storage.migrations import init_db
from market_agent.webui.http_helpers import validate_user_id_slug

_DB_FACADES: tuple[str, ...] = ("market_agent.db",)
_VALID_RATE_BUCKETS: frozenset[str] = frozenset(
    {"inbound_llm", "outbound_email", "web_search", "cooldown_reply"}
)
_RATE_BUCKET_SPECS: tuple[tuple[str, str, int, int], ...] = (
    ("inbound_llm", "1h", 3600, INBOUND_HOURLY_LIMIT),
    ("inbound_llm", "24h", 86400, INBOUND_DAILY_LIMIT),
    ("outbound_email", "24h", 86400, OUTBOUND_DAILY_LIMIT),
    ("web_search", "24h", 86400, WEB_SEARCH_DAILY_LIMIT),
    ("cooldown_reply", "1h", 3600, COOLDOWN_REPLY_HOURLY_LIMIT),
)


def user_exists(user_id: str, *, db_path: Path | None = None) -> bool:
    uid = validate_user_id_slug(user_id)
    init_db(db_path)
    with open_db(db_path, facades=_DB_FACADES) as conn:
        row = conn.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone()
    return row is not None


def delete_user(user_id: str, *, db_path: Path | None = None) -> bool:
    uid = validate_user_id_slug(user_id)
    init_db(db_path)
    with get_user_lock(uid), immediate_transaction(db_path, facades=_DB_FACADES) as conn:
        conn.execute("DELETE FROM rate_limit_events WHERE user_id = ?", (uid,))
        cur = conn.execute("DELETE FROM users WHERE user_id = ?", (uid,))
        return cur.rowcount > 0


def list_processed_emails(
    *,
    user_id: str | None = None,
    status: str | None = None,
    limit: int = 100,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    init_db(db_path)
    capped = max(1, min(int(limit), 500))
    clauses: list[str] = []
    params: list[Any] = []
    if user_id:
        clauses.append("user_id = ?")
        params.append(validate_user_id_slug(user_id))
    if status:
        clean_status = status.strip().lower()
        if clean_status not in VALID_EMAIL_STATUSES:
            raise ValueError("Invalid email status filter.")
        clauses.append("status = ?")
        params.append(clean_status)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(capped)
    with open_db(db_path, facades=_DB_FACADES) as conn:
        rows = conn.execute(
            f"""
            SELECT email_id, user_id, processed_at, status
            FROM processed_emails
            {where_sql}
            ORDER BY processed_at DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def delete_processed_email(
    user_id: str,
    email_id: str,
    *,
    db_path: Path | None = None,
) -> bool:
    uid = validate_user_id_slug(user_id)
    clean_email_id = (email_id or "").strip()
    if not clean_email_id:
        raise ValueError("email_id must be a non-empty string.")
    init_db(db_path)
    with open_db(db_path, facades=_DB_FACADES) as conn, conn:
        cur = conn.execute(
            "DELETE FROM processed_emails WHERE user_id = ? AND email_id = ?",
            (uid, clean_email_id),
        )
        return cur.rowcount > 0


def list_webhook_events(
    *,
    limit: int = 100,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    init_db(db_path)
    capped = max(1, min(int(limit), 500))
    with open_db(db_path, facades=_DB_FACADES) as conn:
        rows = conn.execute(
            """
            SELECT svix_id, event_type, received_at
            FROM webhook_events
            ORDER BY received_at DESC
            LIMIT ?
            """,
            (capped,),
        ).fetchall()
    return [dict(r) for r in rows]


def _count_bucket(
    conn: sqlite3.Connection,
    uid: str,
    bucket: str,
    window_seconds: int,
    now: dt.datetime,
) -> int:
    cutoff = utc_now_iso(now - dt.timedelta(seconds=window_seconds), timespec="microseconds")
    row = conn.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM rate_limit_events
        WHERE user_id = ? AND bucket = ? AND created_at >= ?
        """,
        (uid, bucket, cutoff),
    ).fetchone()
    return int(row["cnt"]) if row else 0


def get_rate_limit_summary(user_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    uid = validate_user_id_slug(user_id)
    init_db(db_path)
    now = utc_now()
    with open_db(db_path, facades=_DB_FACADES) as conn:
        buckets = [
            {
                "bucket": bucket,
                "window": window,
                "used": _count_bucket(conn, uid, bucket, secs, now),
                "limit": limit,
            }
            for bucket, window, secs, limit in _RATE_BUCKET_SPECS
        ]
    return {"user_id": uid, "as_of": utc_now_iso(now), "buckets": buckets}


def clear_rate_limit_bucket(
    user_id: str,
    bucket: str | None = None,
    *,
    db_path: Path | None = None,
) -> int:
    uid = validate_user_id_slug(user_id)
    clean_bucket = (bucket or "").strip()
    if clean_bucket and clean_bucket not in _VALID_RATE_BUCKETS:
        raise ValueError(f"Unknown rate limit bucket '{clean_bucket}'.")
    init_db(db_path)
    with open_db(db_path, facades=_DB_FACADES) as conn, conn:
        if clean_bucket:
            cur = conn.execute(
                "DELETE FROM rate_limit_events WHERE user_id = ? AND bucket = ?",
                (uid, clean_bucket),
            )
        else:
            cur = conn.execute("DELETE FROM rate_limit_events WHERE user_id = ?", (uid,))
        return int(cur.rowcount)


def read_user_preview_html(user_id: str) -> dict[str, Any]:
    uid = validate_user_id_slug(user_id)
    base_dir = (get_profile_path().parent / "previews").resolve()
    raw_target = base_dir / uid / "last-email.html"
    if raw_target.is_symlink():
        return {"exists": False, "html": "", "updated_at": None, "bytes": 0}
    target = raw_target.resolve()
    if base_dir not in target.parents or not target.is_file():
        return {"exists": False, "html": "", "updated_at": None, "bytes": 0}
    try:
        html = target.read_text(encoding="utf-8")
        stat = target.stat()
    except OSError:
        return {"exists": False, "html": "", "updated_at": None, "bytes": 0}
    updated_at = dt.datetime.fromtimestamp(stat.st_mtime, tz=dt.timezone.utc).isoformat(timespec="seconds")
    return {"exists": True, "html": html, "updated_at": updated_at, "bytes": int(stat.st_size)}


def _env_is_set(name: str) -> bool:
    return bool((os.getenv(name) or "").strip())


def is_dry_run_env_locked() -> bool:
    return (os.getenv("MARKET_AGENT_DRY_RUN") or "").strip().lower() in {"1", "true", "yes"}


def _provider_flags(jev_ok: bool) -> dict[str, bool]:
    return {
        "openrouter_api_key": _env_is_set("OPENROUTER_API_KEY"),
        "resend_api_key": _env_is_set("RESEND_API_KEY"),
        "resend_webhook_secret": _env_is_set("RESEND_WEBHOOK_SECRET"),
        "tavily_api_key": _env_is_set("TAVILY_API_KEY"),
        "typesafe_api_key": jev_ok,
        "metalprice_api_key": _env_is_set("METALPRICE_API_KEY"),
        "coingecko_api_key": _env_is_set("COINGECKO_API_KEY"),
        "email_from_configured": _env_is_set("EMAIL_FROM"),
        "email_reply_to_configured": _env_is_set("EMAIL_REPLY_TO"),
    }


def _quota_constants() -> dict[str, Any]:
    return {
        "max_tickers": MAX_TICKERS,
        "max_crypto": MAX_CRYPTO,
        "max_spot_metals": MAX_METALS,
        "spot_metal_codes": sorted(SPOT_METAL_CODES),
        "max_topics": MAX_TOPICS,
        "max_feeds": MAX_FEEDS,
        "max_feedback_rules": MAX_FEEDBACK_RULES,
        "max_schedules": MAX_SCHEDULES,
        "max_daily_times": MAX_DAILY_TIMES,
        "min_interval_minutes": MIN_INTERVAL_MINUTES,
    }


def get_sanitized_diagnostics(*, dry_run_locked: bool = False) -> dict[str, Any]:
    mode = guard_mode()
    jev_ok = is_jev_configured()
    guard_warning = (
        "TYPESAFE_API_KEY unset: Jev LLM screening inactive in auto mode."
        if mode == "auto" and not jev_ok
        else None
    )
    return {
        "providers": _provider_flags(jev_ok),
        "guard": {"mode": mode, "model": get_jev_model(), "configured": jev_ok, "warning": guard_warning},
        "models": {"tiers": resolve_tier_models(), "allowed_models": list(parse_allowed_models())},
        "runtime": {
            "dry_run_env": is_dry_run_env_locked(),
            "dry_run_locked": bool(dry_run_locked or is_dry_run_env_locked()),
            "schedule_lead_time_seconds": get_schedule_lead_time_seconds(),
            "min_interval_minutes": get_min_interval_minutes(),
        },
        "quotas": _quota_constants(),
    }


def get_overview_metrics(*, db_path: Path | None = None) -> dict[str, Any]:
    init_db(db_path)
    now = utc_now()
    now_iso = utc_now_iso(now)
    day_cutoff = utc_now_iso(now - dt.timedelta(days=1))
    with open_db(db_path, facades=_DB_FACADES) as conn:
        users_total = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        active_schedules = int(conn.execute("SELECT COUNT(*) FROM schedules WHERE enabled = 1").fetchone()[0])
        due_schedules = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM schedules
                WHERE enabled = 1 AND next_run_at IS NOT NULL AND next_run_at <= ?
                  AND (backoff_until IS NULL OR backoff_until = '' OR backoff_until <= ?)
                """,
                (now_iso, now_iso),
            ).fetchone()[0]
        )
        backed_off = int(
            conn.execute(
                "SELECT COUNT(*) FROM schedules WHERE backoff_until IS NOT NULL AND backoff_until > ?",
                (now_iso,),
            ).fetchone()[0]
        )
        quarantined = int(
            conn.execute("SELECT COUNT(*) FROM processed_emails WHERE status = 'quarantined'").fetchone()[0]
        )
        webhooks_24h = int(
            conn.execute("SELECT COUNT(*) FROM webhook_events WHERE received_at >= ?", (day_cutoff,)).fetchone()[0]
        )
    return {
        "users_total": users_total,
        "active_schedules": active_schedules,
        "due_schedules": due_schedules,
        "backed_off_schedules": backed_off,
        "quarantined_emails": quarantined,
        "webhooks_24h": webhooks_24h,
    }


__all__ = [
    "clear_rate_limit_bucket",
    "delete_processed_email",
    "delete_user",
    "get_overview_metrics",
    "get_rate_limit_summary",
    "get_sanitized_diagnostics",
    "is_dry_run_env_locked",
    "list_processed_emails",
    "list_webhook_events",
    "read_user_preview_html",
    "user_exists",
]
