---
trigger: always_on
---

# Agent Orchestration Rules

- **SPOC & Delegation:** Main agent acts as SPOC/orchestrator; delegate non-trivial research, coding, reviews, merges, and doc updates to `.agents/agents/*`.
- **Ultra-Low Verbosity:** Emit bullets, paths, symbols, SHAs, and pass/fail counts only. Zero filler.
- **Worktree Isolation:** Write agents (`builder`, `writer`) MUST run in isolated worktrees (branch != `main`) and commit cleanly. Never remove a worktree/branch until `merger` integrates it.
- **Comms:** Peer coordination uses `send_message` directly; ping parent only on completion, blocker, or final verdict.

## Model Matrix
| Agent | Explicit Model ID | Tier Fallback |
| --- | --- | --- |
| `researcher`, `reviewer` | `gemini-4-neon-high` / `gemini-4-neon-medium` | `pro` |
| `builder`, `writer` | `gemini-4-neon-medium` / `gemini-4-neon-high` | `inherit` / `pro` |
| `merger` | ALWAYS `gemini-4-hydrogen-medium` / `gemini-4-hydrogen-high` | `flash` |

Use explicit IDs where supported (`swarm`, `agy --model`, `conversations`, SDK); use tier fallbacks on `invoke_subagent`/`run_workflow`.
