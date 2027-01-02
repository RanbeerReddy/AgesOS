"""Centralized application configuration loaded from environment variables and .env."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AegisOS"
    debug: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    database_url: str = "sqlite+aiosqlite:///./aegisos.db"
    redis_url: str = "redis://localhost:6379/0"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    ollama_timeout_seconds: float = 30.0
    max_reasoning_iterations: int = 10
    max_execution_seconds: float = 60.0
    agent_tool_permissions: dict[str, dict[str, str]] = {}
    sandbox_image: str = "aegisos-sandbox:latest"
    sandbox_cpus: str = "0.5"
    sandbox_memory: str = "128m"
    sandbox_pids_limit: int = 32
    sandbox_timeout_seconds: float = 10.0
    sandbox_tmpfs_size: str = "16m"
    sandbox_max_output_bytes: int = 65536
    sandbox_max_source_bytes: int = 16384
    ollama_embed_model: str = "nomic-embed-text"
    chroma_persist_dir: str = "./chroma_db"
    memory_recent_limit: int = 3
    memory_semantic_top_k: int = 3
    memory_max_combined: int = 5
    context_max_tokens: int = 4096
    context_reserved_output_tokens: int = 512
    context_memory_budget_tokens: int = 1024
    aging_interval_seconds: float = 30.0
    max_runtimes: int = 5
    max_concurrent_llm_calls: int = 2
    max_concurrent_tool_calls: int = 2
    approval_timeout_seconds: float = 120.0
    operator_token: str | None = None
    operator_token_path: str = "./.aegisos_operator_token"
    native_pipe_name: str = r"\\.\pipe\aegisos_native_ipc"
    native_auth_token: str | None = None
    native_timeout_seconds: float = 30.0
    native_executable_path: str = "./native/build/Release/aegisos_native.exe"
    native_auto_start: bool = False
    nvidia_nim_api_key: str | None = None
    nvidia_nim_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_nim_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"


settings = Settings()
