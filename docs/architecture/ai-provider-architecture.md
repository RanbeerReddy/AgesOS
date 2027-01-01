# Unified AI Provider Architecture

## Overview
Both **Ollama** (`aegisos/llm/provider.py`) and **NVIDIA NIM** (`aegisos/llm/nim.py`) implement `UnifiedLLMProvider` (`aegisos/llm/base.py`):
- `chat(messages, tools=None, model=None)`
- `stream(messages, tools=None, model=None)`
- `list_models()`
- `health_check()`
- `get_capabilities(model=None)`

## Routing & Privacy
- `ProviderManager` (`aegisos/llm/router.py`) registers providers, tracks the active provider/model, and aggregates health checks.
- `ModelRouter` implements `LLMProvider` directly so `ReActExecutor` works identically with either provider.
- **Local-Only Privacy Mode (`privacy_local_only`):** Blocks routing to external cloud providers (NVIDIA NIM).
- **Configurable Fallback (`auto_fallback`):** Disabled by default; when enabled (and privacy mode is off), falls back to the alternate provider on failure with structured warning logs.
