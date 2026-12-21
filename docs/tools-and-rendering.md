# Tools & Email Rendering

Tool inventory lives in `market_agent/tools/` (`ALL_AGENT_TOOLS`, exactly `13` tools); structured HTML rendering and sanitization live in `market_agent/rendering/`.

## Agent Tool Inventory (`ALL_AGENT_TOOLS`)

Every tool validates inputs with strict Pydantic v2 models (`extra="forbid"` in `market_agent/schemas/`) and scopes all reads/writes to the active `user_id` contextvar.

| Category | Tool | Purpose & Source |
| :--- | :--- | :--- |
| **Profile** | `read_profile` | Load sanitized per-user profile, watchlist, strategy, schedules, and feedback rules |
| **Profile** | `update_profile` | Apply distilled profile/watchlist/strategy edits (blocks protected fields; Jev Gate 4 screened) |
| **Profile** | `remove_from_profile` | Remove specific tickers, crypto IDs, metals, topics, feeds, or feedback rules |
| **Schedules** | `upsert_schedule` | Create/update `interval`, `daily`, or `once` schedules (only on explicit user request) |
| **Schedules** | `remove_schedule` | Delete a user schedule by slug `schedule_id` |
| **Market Data** | `get_market_snapshot` | Equities/ETFs via `yfinance` + spot metals (`XAU`, `XAG`, `XPT`, `XPD`, `HG`) |
| **Market Data** | `get_crypto_pulse` | Coin prices, 24h changes, and optional trending via CoinGecko |
| **News** | `get_ticker_news` | Per-ticker headlines via `yfinance` + Jev Gate 2 screening |
| **News** | `get_topic_news` | Topic & profile RSS feeds via SSRF-safe `safe_fetch_bytes` + `feedparser` + Jev Gate 2 |
| **Search** | `web_search` | Live search via Tavily (rate-limited, query-scrubbed, disabled under `untrusted_review`) |
| **Email** | `check_inbox` | Read prefetched/screened unread emails for the active user |
| **Email** | `mark_emails_processed` | Persist handled email IDs to `processed_emails` |
| **Email** | `send_email` | Render `OutboundEmailContent`, validate HTML + URLs + leaks + Jev Gate 5, send via Resend (or save preview in `--dry-run`) |

### Mode-Based Tool Exposure (`research/router.py`)

- **Tier 0b (`alert_only`):** Zero tools.
- **Settings-only replies:** Profile, schedule, and email tools (`8` tools; no market data or `web_search`).
- **Tier 1:** All structured market/news tools + profile/schedule/email (`web_search` added only when trusted and requested/needed).
- **Tier 2 synthesizer:** Drops redundant bulk fetchers (`get_market_snapshot`, `get_topic_news`, `get_crypto_pulse`) since data is prefetched and digested by specialist workers; retains `get_ticker_news` and optional `web_search`.

## Structured Email Rendering (`market_agent/rendering/`)

LLMs never author raw HTML, recipients, or delivery flags. `send_email` accepts structured `OutboundEmailContent`:

| Field | Constraints |
| :--- | :--- |
| `title` | Required, `1..160` chars |
| `subtitle` | Optional, `<=200` chars |
| `summary` | Optional, `<=1500` chars |
| `metrics` | Up to `30` rows (`label`, `value`, `change`) |
| `sections` | Up to `12` sections (`heading`, up to `20` bullets `<=600` chars each, optional `note <=1000` chars) |
| `links` | Up to `20` items (`title`, public `http`/`https` `url <=500` chars) |

### Sanitization & Single-Thread RFC 5322 Delivery

- **HTML sanitizer (`rendering/sanitizer.py`):** Escapes all text and rejects banned tags (`script`, `iframe`, `object`, `embed`, `form`, `input`, `button`, `style`, `link`, `meta`, `base`, `svg`, `applet`, `math`, `template`, `noscript`), `on*` event attributes, banned attributes (`srcdoc`, `background`, `dynsrc`, `lowsrc`, `formaction`), unsafe CSS tokens (`url(`, `expression(`, `@import`, `behavior:`, `-moz-binding`), unsafe URI schemes (`javascript:`, `data:`, `vbscript:`, `file:`), and any `href`/`src` missing from the verified session allowlist.
- **Single-thread continuity (`tools/threading_utils.py`, `tools/mail_delivery.py`):** Tracks root subject and up to `20` RFC 5322 `References` + `In-Reply-To` message IDs per user so every scheduled briefing and ad-hoc reply lands in one clean email thread.
- **Dry-run previews:** With `--dry-run` or `MARKET_AGENT_DRY_RUN=1`, validated HTML is written locally under `data/previews/<user_id>/last-email.html` with zero Resend outbound traffic.
