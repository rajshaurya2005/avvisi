# Architecture & Execution Flow

Core package lives in `market_agent/` with entrypoint [`run_market_agent.py`](../run_market_agent.py).

## Package DAG & Patch Seams

- **Strict acyclic DAG:** `core -> schemas -> storage / rendering / guards -> tools -> research -> dispatcher -> webui` (enforced by [`tests/test_code_quality.py`](../tests/test_code_quality.py)).
- **Facade patch seams:** Backward-compatible facades (`db.py`, `config_store.py`, `email_renderer.py`, `jev_guard.py`, subpackage `__init__.py`) resolve collaborators via `core.resolve_facade_attr` so `unittest.mock.patch` against facade modules continues to work cleanly.
- **Stable public surface:** `ALL_AGENT_TOOLS` (`13` tools) and `market_agent.__all__` (`57` symbols) are locked by unit tests.

## Harness Lockdown (`dispatcher/agent_factory.py`)

`build_agent` invokes `strands_harness.create_harness(...)` with every built-in capability locked down:

- `builtin_tools=[]`, `builtin_plugins=[]`, `background_tasks=False`, `caching=False`, `context_manager=False`, `memory=False`, `skills=False`.
- `session` defaults to `False` (explicit opt-in via `use_session=True`).
- Registers only the selected subset of `ALL_AGENT_TOOLS` (verified against `agent.tool_names`) and one `ExecutionBudgetHook`.

## 3-Tier Tick Lifecycle

```mermaid
flowchart TD
    Trigger["Webhook / Poll / Schedule Tick"] --> Triage["Fetch & Screen Inbound Mail (Jev Gate 1)"]
    Triage --> Fast{"Quick Command / Onboarding / Rate Limited?"}
    Fast -- "Yes" --> T0["Tier 0: Zero-LLM Reply / Cooldown / Intro"]
    Fast -- "No" --> Route["route_tick(profile, due_schedules, llm_emails, triage)"]
    Route --> T0b{"alert_only schedule & no emails?"}
    T0b -- "Yes" --> Prefetch0b["Tier 0b: Prefetch + Numeric & Jev Catalyst Check"]
    Prefetch0b -- "Not triggered" --> Idle["Skip email, advance schedule"]
    Prefetch0b -- "Triggered" --> T1["Tier 1: Single-Pass Research Agent"]
    T0b -- "No" --> Big{"Scope > threshold or deep_score >= 0.7 (and trusted)?"}
    Big -- "No" --> T1
    Big -- "Yes" --> T2["Tier 2: Bounded Parallel Workers (<=4 buckets, depth=1) + Synthesizer"]
    T1 --> Out["Structured Render -> Jev Gate 5 -> Resend / Dry-Run"]
    T2 --> Out
```

| Tier | Trigger | LLM Calls | Key Behavior |
| :--- | :--- | :---: | :--- |
| **Tier 0** | `PAUSE`, `RESUME`, `STATUS`, `SCHEDULES`, `HELP`, auto-reply, rate-limit cooldown, initial onboarding intro | `0` | Deterministic replies without touching an LLM |
| **Tier 0b** | `alert_only=true` schedule with no unread user emails | `0` (unless triggered) | Prefetches prices/news; escalates to Tier 1 only on numeric threshold breach or Jev catalyst trigger |
| **Tier 1** | Standard schedule, settings update, Q&A, or `untrusted_review` | Single agent | Single-pass research with `ExecutionBudgetHook` (`10` model / `20` tool calls) |
| **Tier 2** | `>8` tickers, `>5` topics+feeds, `>12` total items, or `deep_score >= 0.7` (trusted only) | Parallel workers + synth | Prefetches bundle, runs up to `4` tool-less specialist workers (`MAX_DEPTH=1`), grounds URLs, synthesizes (`18` model / `24` tool calls) |

## Concurrency & Coalescing (`dispatcher/pool.py`)

- `MultiUserDispatcher` runs a bounded thread pool (`--workers`, default `8`) with per-user single-flight execution.
- Overlapping triggers for the same user coalesce in priority order: **webhook > inbox poll > schedule tick**.
- Per-user context isolation uses `contextvars` (`use_user_context`, `evidence_scope`, `use_dry_run`, `use_prefetched_inbox`, `use_untrusted_review`, `use_scheduled_for`).

## Verified Operational Gotchas

- **Resend sandbox:** `onboarding@resend.dev` delivers only to the Resend account owner; multi-user deployments require distinct `reply_to` and verified domains/recipients.
- **Tavily auth:** `~/.tavily/config.json` does not authenticate `TavilyClient`; set `TAVILY_API_KEY=tvly-...`.
- **Jev calibration:** Pass flattened `evidence_lines` and keep search snippets bounded (`SEARCH_CONTENT_MAX_CHARS = 800`).
- **`python-dotenv`:** Call `load_dotenv('.env')` explicitly in ad-hoc scripts/heredocs.
- **Dry-run & restarts:** `--dry-run` / `MARKET_AGENT_DRY_RUN=1` writes local previews instead of sending via Resend; restart `--serve`/`--daemon` after code edits; mark stale Resend IDs processed via `mark_email_status` to avoid replay.
