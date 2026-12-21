# Security & Guardrails

Exact numeric limits, quotas, and `_SECRET_ENV_VARS` live in [`market_agent/core/constants.py`](../market_agent/core/constants.py), [`market_agent/net_safety.py`](../market_agent/net_safety.py), and [`market_agent/guards/scanners.py`](../market_agent/guards/scanners.py). For vulnerability disclosure, see [`SECURITY.md`](../SECURITY.md).

## Network & Input Boundaries

- **SSRF & response size cap (`net_safety.py`):**
  - Public `https` FQDNs/IPs only (rejects non-canonical numeric IPs, control chars, embedded credentials, backslashes, zone IDs, and `.localhost`/`.local`/`.internal` suffixes).
  - Resolves DNS via `socket.getaddrinfo` and blocks private, loopback, link-local, multicast, reserved, unspecified, CGNAT (`100.64.0.0/10`), NAT64 (`64:ff9b::/96`, `64:ff9b:1::/48`), site-local, and IPv4-mapped/6to4/Teredo IPv6 addresses.
  - Enforces bounded hop-by-hop redirects (`max_redirects=3`, re-validating DNS on every hop) and a hard `1 MB` (`1,048,576` bytes) cap on declared `Content-Length` and streamed body size.
- **Strict schemas (`schemas/`):** Pydantic v2 `extra="forbid"` everywhere except inbound `ResendWebhook*` (`extra="ignore"`).
- **Outbound HTML safety (`tools/outbound_mail.py`, `rendering/sanitizer.py`):** Structured `OutboundEmailContent` only; HTML parser rejects banned tags, `on*` handlers, `srcdoc`, unsafe CSS (`url(`, `expression(`, `@import`), unsafe URI schemes, and any unverified `href`/`src`.

## TypeSafe AI (Jev) 5-Gate Pipeline (`guards/`)

`JEV_GUARD_MODE` accepts `auto` | `required` | `off` (`--serve` forces `required`).

| Gate | Stage | Behavior |
| :---: | :--- | :--- |
| **1** | **Inbound + triage** | Classifies mail as `allow` / `review` (`untrusted_review`) / `quarantine` / `defer` and attaches triage scores (`deep_research`, `settings_only`, `multi_question`) |
| **2** | **External & search content** | Strips prompt-injection attempts and low-relevance snippets from news, RSS, and Tavily results |
| **3** | **Alert catalysts** | Scores news catalysts in Tier 0b; numeric price/pct breaches still wake on Jev outage while catalyst-only checks defer |
| **4** | **State mutations** | Screens prompt-shaping profile fields before SQLite writes |
| **5** | **Outbound email** | Runs deterministic ungrounded-link + secret/path leak scan, then fail-closed Jev approval before delivery |

- **Evidence URL grounding:** Thread-safe `evidence_scope` records URLs returned by tools during a run; Tier 2 digests strip ungrounded citations deterministically before synthesis, and Gate 5 blocks ungrounded links in outbound HTML.
- **Security pinning:** Any tick with `untrusted_review` mail pins execution to Tier 1, `fast` model, `low` thinking, and disables `web_search`. `MARKET_AGENT_ALLOWED_MODELS` restricts both primary and fallback models.

## Webhook Auth, Email Auth & Leak Scrubbing

- **Webhook boundary (`webhook_server.py`):** `256 KB` (`262,144` bytes) body cap, Svix HMAC-SHA256 verification (`RESEND_WEBHOOK_SECRET`), `svix-id` replay deduplication in SQLite, and auto-reply filtering (`Auto-Submitted`, `Precedence`, `mailer-daemon`, `postmaster`).
- **Local Web UI boundary (`webui/app.py`):** Binds strictly to `127.0.0.1` (`--ui`); `LoopbackGuardMiddleware` enforces loopback `Host` headers, exact `(host, port)` `Origin`/`Referer` matching on mutating requests, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and strict CSP (`frame-ancestors 'none'`). Supports `--dry-run` lock (`403` on live sends), symlink-safe preview reads, and scrubbed job output/errors.
- **Inbound user matching (`tools/inbound_filters.py`):** Requires exact `to == user.reply_to` and `from == user.email` matching and rejects SPF/DKIM/DMARC `fail`/`softfail` authentication results.
- **Leak scrubbing (`guards/scanners.py`):** Scans raw, HTML-unescaped, and tag-stripped text for all live secret env vars (`_SECRET_ENV_VARS`), token patterns (`tvly-`, `re_`, `AIza`, `sk-`, `whsec_`), and local paths (`/Users/...`, `/home/...`, Windows user dirs, `data/agent.db`, `*.sqlite*`, `.env*`). Search queries are scrubbed of secrets and email addresses before leaving the host.

## Execution Budgets & Rate Limits

| Control | Scope | Limit |
| :--- | :--- | :---: |
| `ExecutionBudgetHook` (Tier 1) | Per tick | `10` model / `20` tool / `3` `web_search` / `2` `send_email` attempts (`1` success) |
| `ExecutionBudgetHook` (Tier 2) | Per tick | `18` model / `24` tool / `3` `web_search` / `2` `send_email` attempts (`1` success) |
| Inbound LLM runs | Per user | `5` / hour, `20` / day |
| Outbound emails | Per user | `20` / day |
| `web_search` calls | Per user | `15` / day |
| Rate-limit cooldown notices | Per user | `1` / hour |
