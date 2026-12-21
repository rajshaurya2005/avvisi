# Storage & Scheduling

Persistence lives in `market_agent/storage/` (facade: `market_agent/db.py`, `market_agent/config_store.py`) and scheduling logic in `market_agent/scheduler.py`.

## SQLite WAL Schema (`storage/migrations.py`)

Configured with `PRAGMA journal_mode = WAL;` and `PRAGMA synchronous = NORMAL;`. Database path defaults to `data/agent.db` (overridable via `AGENT_DB_PATH`).

| Table | Primary Key | Purpose |
| :--- | :--- | :--- |
| `users` | `user_id` | Isolated per-user `email`, `reply_to` (unique when non-empty), `profile_json`, timestamps |
| `schedules` | `(user_id, schedule_id)` | Indexed due-time queries `(enabled, next_run_at)`, `config_json`, `failure_count`, `backoff_until` |
| `processed_emails` | `(user_id, email_id)` | Decoupled inbox deduplication (`status`: `processed` or `quarantined`) |
| `webhook_events` | `svix_id` | Replay protection for Resend/Svix webhooks (pruned after `7` days) |
| `rate_limit_events` | `id` | Per-user sliding-window buckets (pruned after `48` hours) |

Legacy `config/profile.yaml` files are auto-migrated into `users`, `schedules`, and `processed_emails` on first initialization of an empty DB.

## Atomic Profile Mutations & Protected Fields

- `mutate_profile(fn, user_id=...)` executes an atomic read-modify-write inside `BEGIN IMMEDIATE` under a per-user `RLock`, keeping `users.profile_json` and `schedules` rows consistent.
- **Protected fields:** LLM tools (`update_profile`, `remove_from_profile`) cannot mutate `user.email`, `inbox`, `schedules`, or `processed_email_ids`.
- **Decoupled inbox state:** `load_profile()` returns `processed_email_ids: []`; processed IDs are queried directly from `processed_emails`.

### Profile & Schedule Limits (`core/constants.py`)

| Resource | Cap |
| :--- | :---: |
| Tickers / Crypto / Spot metals | `25` / `15` / `5` |
| Topics / Custom RSS feeds / Feedback rules | `15` / `5` / `15` |
| Active schedules per user | `8` |
| Daily times per schedule | `4` |
| Minimum interval schedule cadence | `30` min (`MIN_SCHEDULE_INTERVAL_MINUTES`) |

## Deterministic Scheduling (`scheduler.py`)

Supports three schedule kinds, each resolved in the schedule's IANA `timezone` (falling back to the user's profile timezone, then `UTC`):

| Kind | Required Fields | Optional Controls |
| :--- | :--- | :--- |
| `interval` | `every_minutes` (`>=30`) or `every_hours` | `days` (`all`, `market_days`, or weekdays), `window_start`/`window_end` (`HH:MM`) |
| `daily` | `times` (`1..4` `HH:MM` entries) | `days` |
| `once` | `run_at` (ISO 8601 timestamp) | Disables itself (`enabled=false`, `next_run_at=None`) after running |

### Scope, Alerts, Lead Time & Backoff

- **Scoped schedules:** Optional `scope` (`tickers`, `crypto_ids`, `spot_metals`, `topics`, `instructions`) restricts a scheduled run to a subset of assets; empty `scope` inherits the user's full profile tracking list.
- **Alert-only schedules:** `alert_only` and `alert_thresholds` (`pct_change_1d`, `price_above`, `price_below`, `catalyst_threshold`) are stored inside `schedules.config_json` with no extra schema migration.
- **Lead-time anchoring:** `get_due_schedules` triggers up to `SCHEDULE_LEAD_TIME_SECONDS` (default `60s`) early and holds until the scheduled slot. `mark_schedules_run` anchors the next run to `max(ran_at, existing_next)` to prevent double-firing.
- **Failure backoff:** Failed scheduled runs increment `failure_count` and set `backoff_until` using escalating delays: `5m -> 15m -> 60m -> 240m -> 360m`. A successful run resets `failure_count = 0` and clears backoff.
