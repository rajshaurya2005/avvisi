# Research Scaling & LLM Providers

Lives in `market_agent/research/`. Separates provider instantiation (`model_providers.py`, `model_factory.py`), tier/fallback routing (`model_router.py`, `router.py`), alert evaluation (`alerts.py`), prefetching (`prefetch.py`), and bounded map-reduce (`map_reduce.py`).

## Supported Providers (`model_providers.py`)

Model specs use `<provider>/<model_id>` (default `google/gemini-3.5-flash-lite`). Provider SDKs load lazily so only extras you install are imported.

| Prefix | Alias | Strands Model Class | Optional Extra | Native Env Vars |
| :--- | :--- | :--- | :--- | :--- |
| `google` | `gemini` | `GeminiModel` | *(default)* | `GEMINI_API_KEY`, `GOOGLE_GEMINI_BASE_URL` |
| `anthropic` | — | `AnthropicModel` | `anthropic` | `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL` |
| `openai` | — | `OpenAIResponsesModel` | `openai` | `OPENAI_API_KEY`, `OPENAI_BASE_URL` |
| `openai_chat` | `openai-chat` | `OpenAIModel` | `openai` | `OPENAI_API_KEY`, `OPENAI_BASE_URL` |
| `bedrock` | — | `BedrockModel` | `strands-agents[bedrock]` | `AWS_REGION`, `AWS_BEARER_TOKEN_BEDROCK` |
| `bedrock-mantle` | — | `OpenAIResponsesModel` | `openai` | `AWS_REGION`, `MARKET_AGENT_BEDROCK_ENDPOINT` |
| `litellm` | — | `LiteLLMModel` | `litellm` | `LITELLM_API_KEY`, `LITELLM_BASE_URL` |
| `ollama` | — | `OllamaModel` | `ollama` | `OLLAMA_HOST`, `OLLAMA_API_KEY` |
| `mistral` | — | `MistralModel` | `mistral` | `MISTRAL_API_KEY`, `MISTRAL_BASE_URL` |
| `llamacpp` | — | `LlamaCppModel` | `strands-agents[llamacpp]` | `LLAMACPP_BASE_URL` |
| `llamaapi` | — | `LlamaAPIModel` | `strands-agents[llamaapi]` | `LLAMA_API_KEY`, `LLAMA_BASE_URL` |
| `writer` | — | `WriterModel` | `strands-agents[writer]` | `WRITER_API_KEY`, `WRITER_BASE_URL` |

Universal overrides `MARKET_AGENT_LLM_API_KEY`, `MARKET_AGENT_BASE_URL`, and `MARKET_AGENT_TEMPERATURE` take precedence over provider-native env vars when set.

### Provider-Specific Parameter Gating

- **Anthropic:** Claude `>=4.6` uses adaptive thinking (`output_config.effort`); older versions use `budget_tokens` (`low=1024`, `medium=4096`, `high=8192`). `temperature` is suppressed when thinking is enabled or on Claude `>=4.7`.
- **OpenAI:** `reasoning` / `reasoning_effort` is enabled only for reasoning models (`o1`/`o3`/`o4`/`gpt-5`/`gpt-6`/`codex`, excluding custom `base_url` gateways on `openai_chat`).

## Dynamic Model Routing & Fallback (`model_router.py`, `router.py`)

Configure a base model (`MARKET_AGENT_MODEL`) and optional per-tier overrides (`MARKET_AGENT_MODEL_FAST`, `MARKET_AGENT_MODEL_STANDARD`, `MARKET_AGENT_MODEL_DEEP`). You can mix providers across tiers.

| Workload | Tier | Thinking | Max Output | Step-Down Chain |
| :--- | :--- | :---: | :---: | :--- |
| `untrusted_review` (pinned) | `fast` | `low` | `2048`–`4096` | *(none)* |
| Settings-only reply | `fast` | `low` | `2048` | *(none)* |
| Small Tier 1 (`<=4` assets, `deep_score < 0.4`) | `fast` | `low` | `4096` | *(none)* |
| Standard Tier 1 | `standard` | `low` / `medium` | `4096` | `standard -> fast` |
| Tier 2 synthesizer | `deep` | `medium` / `high` | `8192` | `deep -> standard -> fast` |
| Tier 2 bucket workers | `fast` (`standard` for high-score catalysts) | `low` | `1024` | `standard -> fast` |

- **Allowlist:** `MARKET_AGENT_ALLOWED_MODELS` (comma-separated) constrains both primary selection and every step-down fallback.
- **Retryable fallback:** Transient/retryable provider failures step down to the next model in `fallback_chain` at `thinking_level="low"`.

## Tier 0b Alert-Only Mode (`alerts.py`)

When all due schedules have `alert_only=true` and there are no unread user emails:

1. Prefetches prices, crypto, ticker news, and RSS into a `PrefetchBundle`.
2. Evaluates merged `AlertThresholds` (`pct_change_1d`, `price_above`, `price_below`) deterministically across equities and crypto.
3. Screens news/RSS items via Jev Gate 3 (`catalyst_threshold`, default `0.7`).
4. **Outage behavior:** Numeric price/percent breaches still trigger Tier 1 during a Jev outage; catalyst-only checks defer cleanly without sending noise.

## Tier 2 Bounded Map-Reduce (`map_reduce.py`)

Triggered when trusted scope exceeds `8` tickers, `5` topics+feeds, `12` total items, or `deep_score >= 0.7`:

- Partitions the prefetched bundle into at most `MAX_BUCKETS = 4` specialist slices (`equities_metals`, `crypto`, `macro_topics`, `catalysts_synthesis`), capped at `3500` chars/slice.
- Spawns parallel **tool-less** workers (`MAX_DEPTH = 1`, `WORKER_MAX_TURNS = 3`, `WORKER_TOTAL_TOKENS = 6500`, structured output `SpecialistDigest`).
- Deterministically strips ungrounded URLs from each worker digest (`ground_digest_urls`) against prefetched + session evidence URLs before synthesis.
- Failed or malformed workers degrade gracefully to truncated raw slices (`1200` chars) passed to the synthesizer (`compute_synth_token_budget` reserves `>=12000` tokens out of `48000`).
