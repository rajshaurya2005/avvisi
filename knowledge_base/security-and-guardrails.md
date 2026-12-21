# Security & Guardrails

Exact numeric limits, quotas, and `_SECRET_ENV_VARS` live in `market_agent/core/constants.py`, `market_agent/net_safety.py`, and `market_agent/guards/scanners.py`.

## Network & Input Boundaries

- **SSRF & size cap (`net_safety.py`):** Public HTTPS FQDNs/IPs only (resolves DNS; blocks private/loopback/link-local/CGNAT/NAT64/mapped ranges, embedded credentials, `.localhost`/`.local`/`.internal`), bounded hop-by-hop redirects, and hard 1 MB response cap.
- **Strict schemas (`schemas/`):** Pydantic v2 `extra="forbid"` everywhere except inbound `ResendWebhook*` (`extra="ignore"`).
- **Outbound mail safety (`tools/outbound_mail.py`, `rendering/`):** LLM can only emit structured `OutboundEmailContent` (no raw HTML, recipient, or dry-run override). Renderer escapes content and rejects unsafe tags, `on*` handlers, `srcdoc`, `url(`, and unverified/unsafe URIs.

## TypeSafe Jev & Grounding (`guards/`, `research/`)

- `guard_mode` is `auto` | `required` | `off` (`--serve` forces `required`).
- **5 Jev gates:**
  1. **Inbound + triage:** Classifies `allow` / `review` / `quarantine` / `defer` and attaches triage scores.
  2. **External / search content:** Strips prompt-injection and low-relevance items.
  3. **Alert catalysts:** Scores news catalysts; numeric price/pct breaches still wake on Jev outage, while catalyst-only checks defer.
  4. **State mutations:** Screens prompt-shaping profile fields before DB write.
  5. **Outbound email:** Deterministic ungrounded-link + secret/path leak scan, then fail-closed Jev check.
- **Grounding:** `evidence_scope` tracks fetched URLs thread-safely; Tier 2 digests strip ungrounded citations deterministically before synthesis.
- **Security pins:** `untrusted_review` pins execution to `fast` / `low` / Tier 1 and disables `web_search`. `MARKET_AGENT_ALLOWED_MODELS` restricts both primary and fallback models.

## Auth, Rate Limits & Leak Prevention

- **Webhook & inbound auth:** Bounded payload size, Svix HMAC-SHA256 verification, `svix_id` deduplication, auto-reply filtering, exact `to == user.reply_to` + `from == user.email` matching, and SPF/DKIM/DMARC fail/softfail rejection.
- **Leak scrubbing:** Outbound checks scrub all provider/core secret env vars, token patterns, and local DB/filesystem paths.
- **Rate limits (`storage/events.py`):** Per-user sliding-window limits on inbound LLM runs, outbound emails, `web_search`, and cooldown notices.
