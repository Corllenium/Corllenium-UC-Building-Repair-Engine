# Providers & Model Aliases

Set via `hermes model` (picker) or `hermes setup`. 35+ provider profiles ship as
plugins under `plugins/model-providers/`; user plugins of the same name override.
Full docs: https://hermes-agent.nousresearch.com/docs/integrations/providers

### Providers

| Provider | Auth | Key env var(s) |
|----------|------|----------------|
| openrouter | API key | `OPENROUTER_API_KEY` |
| anthropic | API key | `ANTHROPIC_API_KEY` (also `CLAUDE_CODE_OAUTH_TOKEN`) |
| nous | OAuth device code | `hermes auth add nous` (or `NOUS_API_KEY`) |
| openai-codex | OAuth | `hermes auth add openai-codex` |
| qwen-oauth | OAuth | `hermes auth add qwen-oauth` |
| minimax-oauth | OAuth | `hermes auth add minimax-oauth` |
| copilot | Token | `COPILOT_GITHUB_TOKEN` / `GH_TOKEN` (Copilot device flow — `gh auth login` tokens do NOT work) |
| copilot-acp | External CLI | Copilot CLI on PATH or `COPILOT_CLI_PATH` |
| gemini | API key | `GOOGLE_API_KEY` or `GEMINI_API_KEY` |
| xai | API key | `XAI_API_KEY` (SuperGrok OAuth also supported) |
| deepseek | API key | `DEEPSEEK_API_KEY` |
| zai (GLM) | API key | `GLM_API_KEY` / `ZAI_API_KEY` |
| minimax / minimax-cn | API key | `MINIMAX_API_KEY` / `MINIMAX_CN_API_KEY` |
| kimi-coding / -cn | API key | `KIMI_API_KEY` / `KIMI_CN_API_KEY` |
| alibaba (+coding-plan) | API key | `DASHSCOPE_API_KEY` / `ALIBABA_CODING_PLAN_API_KEY` |
| xiaomi | API key | `XIAOMI_API_KEY` |
| huggingface | Token | `HF_TOKEN` |
| fireworks / novita / nvidia / deepinfra / gmi / arcee / stepfun / upstage / kilocode / ai-gateway / opencode-zen / opencode-go / ollama-cloud | API key | `<NAME>_API_KEY` |
| bedrock / vertex / azure-foundry | Cloud SDK / key | AWS SDK creds / Vertex ADC / `AZURE_FOUNDRY_API_KEY` |
| custom | Config | `model.base_url` + `model.api_key` in config.yaml |

Multiple credentials per provider pool and rotate automatically (`hermes auth`).
Fallback chain when the primary fails: `hermes fallback add|remove|list`.

### User-defined model aliases

Work with `/model <name>` in CLI and every gateway platform. Resolved by
`hermes_cli/model_switch.py::resolve_alias()`; user aliases are checked BEFORE
the built-in table, so a user `sonnet`/`grok` shadows the built-in.

```yaml
# Full form
model_aliases:
  fav:
    model: claude-sonnet-4.6
    provider: anthropic
  local-qwen:
    model: qwen3.5:397b
    provider: custom
    base_url: "https://ollama.com/v1"
  theta:
    model: theta-1
    provider: custom
    base_url: "https://theta.example.com/v1"
    key_env: THETA_API_KEY        # or: api_key: "${THETA_API_KEY}"

# Short form ("provider/model"), also via CLI:
#   hermes config set model.aliases.fav openrouter/anthropic/claude-sonnet-4.6
model:
  aliases:
    fav: openrouter/anthropic/claude-sonnet-4.6
```

`/model fav` — session-scoped; add `--global` to persist as default.

An alias with its own `base_url` authenticates with its own credential
(`api_key`, which also accepts a `"${VAR}"` reference, or `key_env`). With
neither set the key is resolved from the alias HOST, never carried over from
the provider that was active before the switch.

Built-in aliases (catalog-resolved against the active provider): `sonnet`,
`opus`, `haiku`, `claude`, `gpt5`, `gpt`, `codex`, `o3`, `o4`, `gemini`,
`deepseek`, `grok`, `llama`, `qwen`, `minimax`, `nemotron`, `kimi`, `glm`,
`step`, `mimo`, `trinity`.

### LiteLLM Local Proxy (GCP Vertex AI & Custom Provider Bridge)

When routing Hermes through a local LiteLLM proxy (e.g. `http://127.0.0.1:4000/v1`) to access GCP Vertex AI models (such as `vertex_ai/claude-opus-5-5` or `vertex_ai/claude-3-5-sonnet`):

1. **LiteLLM `master_key` & `UnsafeMasterKeyError` Invariant**: 
   - In LiteLLM 1.105+, booting without a master key raises `UnsafeMasterKeyError` and crashes on startup.
   - Setting a `master_key` WITHOUT a connected Postgres/Prisma database causes LiteLLM to fail all unauthenticated or mismatched client calls with `HTTP 400 Bad Request: {"error": {"message": "No connected db.", "type": "no_db_connection"}}`.
   - **The working configuration:** Set both the master key AND the weak-key bypass flag in `general_settings`:
     ```yaml
     general_settings:
       master_key: sk-litellm-master-proxy
       dangerously_permit_weak_or_unset_master_key: true
       public_routes: ["/health/liveliness", "/health/readiness"]
     ```
   - Ensure the client's Bearer token in Hermes (`custom_providers[].api_key`) matches `master_key` exactly.
2. **Model Name Prefix & Wildcard Mapping**:
   - LiteLLM strictly checks `model_list` for the requested model name. When Hermes sends `model: "litellm/opus"`, LiteLLM returns `HTTP 400 Bad Request` if only `opus` is registered.
   - Always define both bare and prefixed aliases in `litellm-config.yaml` (`opus`, `litellm/opus`, `claude-opus-5-5`, `litellm/claude-opus-5-5`), and append a wildcard fallback:
     ```yaml
     - model_name: "*"
       litellm_params:
         model: vertex_ai/claude-opus-5-5
         vertex_project: <project-id>
         vertex_location: global
         vertex_credentials: <absolute-path-to-gcp-key.json>
     ```
3. **Reasoning / Thinking Token Budget Trap**: Advanced reasoning models on Vertex AI generate internal `thinking_blocks` before producing text. If a request sets a low `max_tokens` (e.g. 50), the budget is exhausted on reasoning tokens alone, returning `finish_reason: "length"` with `"content": null`. Always supply a sufficient completion token budget (at least 500-1000 tokens).
4. **Absolute Credential Path**: Use an absolute path for `vertex_credentials: <absolute-path>/gcp-key.json` in `litellm-config.yaml`. Relative paths resolve against the launcher's current working directory and fail if LiteLLM is started from another folder or as a background service.
5. **Windows Trampoline Bypass & Direct Invocation**:
   - Standalone CLI scripts like `litellm.exe` created by package managers may crash with `error: uv trampoline failed to spawn Python child process (entity not found os error 2)`.
   - Invoke LiteLLM via pure Python directly:
     ```bat
     python.exe -c "from litellm.proxy.proxy_cli import run_server; run_server.main(['--config', 'litellm-config.yaml', '--port', '4000'])"
     ```
6. **Daemon Persistence Lifecycle & Session 0 Boundaries**:
   - When launching LiteLLM from terminal tools, ALWAYS supply `persist_on_release=True` alongside `background=True`. Without it, child processes terminate during turn cleanup.
   - In Windows, non-interactive subprocesses calling `cmd.exe /c start` will be rejected with `Access is denied` due to Session 0/1 desktop isolation boundaries. Provide a direct desktop batch launcher (`.bat`) so the user can launch a persistent console window in Session 1 if desired.
7. **Desktop UI Model Dropdown & Discovery Cache**: Hermes Desktop populates the model dropdown and "New Session" dialog from `~/.hermes/provider_models_cache.json` (and per-profile caches). Adding custom models in LiteLLM or `config.yaml` requires:
   - LiteLLM's `GET /v1/models` returns the model ID (e.g. `claude-opus-5-5`, `opus`).
   - `provider_models_cache.json` under `custom:<base_url>` lists the exact model IDs.
   - `config.yaml` has `models_discovered: true` and the models registered under `custom_providers[].models`.
   - Reload/refresh the desktop app (`Ctrl+R`) to re-render the dropdown.
   - Per-profile configs (`~/.hermes/profiles/<name>/config.yaml`) must explicitly mirror the `custom_providers` block; profiles do not inherit custom providers from the default profile automatically.
8. **Provider Prefix Disambiguation (Rate Limit False Positives)**: In Hermes, custom models hosted on LiteLLM must be addressed with their provider prefix (e.g. `/model litellm/opus` or `/model litellm/claude-opus-5-5`). Invoking `/model opus` without a configured user alias causes Hermes to query public Anthropic/OpenRouter endpoints directly, triggering spurious `rate limited — resets in ~1.5d, retrying in 600s` quota errors instead of routing to the local Vertex AI proxy.
9. **Google Gemini API Key Types & Always-Thinking Models (`gemini-4-argon`)**:
   - Google issues `AQ.`-prefixed keys for both Google AI Studio and Vertex AI express mode. AI Studio keys must target the default endpoint `https://generativelanguage.googleapis.com/v1beta` (or omit `base_url`). Pointing an AI Studio key at `aiplatform.googleapis.com` causes `403 PERMISSION_DENIED`.
   - Always route native Gemini models via `provider: gemini` (which uses Hermes's `GeminiNativeClient` in `agent/gemini_native_adapter.py`) rather than an OpenAI-compatible `custom` provider pointed at Google's URL. `GeminiNativeClient` preserves required `thoughtSignature` metadata on `functionCall` parts and handles `thinkingConfig` natively during multi-turn tool use.
   - Models like `gemini-4-argon` are **always-thinking models** (`thinking: true`, 1M input context, 64k output limit). In Hermes, thinking tokens bill against `maxOutputTokens`. Requests with small token ceilings (<200) can exhaust their budget on hidden reasoning and return empty answers; use a standard token ceiling (≥500-1000) or strip thinking parameters via proxy.
   - For dedicated routing to Gemini models with a specific key, define both a direct alias and a short alias in `config.yaml`:
     ```yaml
     model:
       default: gemini-4-argon
       provider: gemini
       aliases:
         argon: gemini-4-argon
     model_aliases:
       argon:
         model: gemini-4-argon
         provider: gemini
         api_key: <key>
     ```
     Note that editing `model.default` in `config.yaml` applies only to *new* sessions; existing open chats stay locked to their starting model until switched explicitly via `/model argon`.
