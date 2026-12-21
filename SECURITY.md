# Security Policy

## Security Model & Built-in Defenses

`avvisi` processes untrusted inbound emails, live market/news feeds, and web search results on behalf of isolated users. Unlike a bare agent harness, it enforces defense-in-depth across every boundary (see [`docs/security-and-guardrails.md`](docs/security-and-guardrails.md)):

- **Network & SSRF isolation (`market_agent/net_safety.py`):** Public HTTPS FQDNs/IPs only, DNS resolution checks blocking private/loopback/link-local/CGNAT/NAT64/mapped ranges, bounded hop-by-hop redirects, and a hard 1 MB response cap.
- **Inbound email authentication:** Bounded webhook payload (`256 KB`), Svix HMAC-SHA256 signature verification, `svix-id` replay deduplication, auto-reply filtering, exact `to == user.reply_to` and `from == user.email` matching, and SPF/DKIM/DMARC `fail`/`softfail` rejection.
- **5-gate TypeSafe AI (Jev) guardrails:** Screens inbound mail + triage, external/search snippets, alert catalysts, prompt-shaping profile mutations, and outbound briefings. `--serve` forces `JEV_GUARD_MODE=required`.
- **Outbound rendering & leak prevention:** LLM tools emit structured `OutboundEmailContent` only (never raw HTML, recipient overrides, or dry-run toggles). Rendered HTML is validated against banned tags, `on*` handlers, unsafe CSS/URIs, ungrounded URLs, live secret env vars, token patterns, and local paths.
- **Execution containment:** Locked-down Strands harness (no built-in shell/file tools or memory), per-tier `ExecutionBudgetHook` call caps, `untrusted_review` downgrade pinning (Tier 1 / `fast` / no `web_search`), optional `MARKET_AGENT_ALLOWED_MODELS` allowlist, and per-user sliding-window rate limits.

## Production Hardening Checklist

1. Run `--serve` behind TLS (reverse proxy) with `RESEND_WEBHOOK_SECRET` and `TYPESAFE_API_KEY` set; keep `JEV_GUARD_MODE=required`.
2. Pin `MARKET_AGENT_ALLOWED_MODELS` to your approved primary and fallback models.
3. Keep `.env` and `data/` outside version control with restrictive filesystem permissions (`0600` / `0700`).
4. Use distinct verified `email` and `reply_to` addresses per user; avoid sharing Resend sandbox addresses in multi-user deployments.

## Supported Versions

| Version | Supported |
| :--- | :---: |
| `0.1.x` | Yes |

## Reporting a Vulnerability

Do **not** open a public GitHub issue for security vulnerabilities. Report privately via:
- **GitHub Security Advisories:** <https://github.com/rajshaurya2005/avvisi/security/advisories/new>
- **Email:** rajshaurya.online@gmail.com

Include reproduction steps, affected version, and impact. Expect an initial response within 72 hours.
