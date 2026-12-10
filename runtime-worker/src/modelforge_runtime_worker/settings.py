from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RuntimeWorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MODELFORGE_RUNTIME_WORKER_", env_file=".env", extra="ignore"
    )

    control_plane_url: str = "http://api:8000"
    credential_file: Path = Path("/run/secrets/node-credential")
    artifact_root: Path = Path("/models/model-registry")
    request_timeout_seconds: float = Field(default=30, gt=0, le=300)
    poll_interval_seconds: int = Field(default=5, ge=1, le=60)
    serving_long_poll_seconds: float = Field(default=1.0, ge=0.1, le=5.0)
    idle_retry_seconds: float = Field(default=0.05, ge=0.01, le=1.0)
    max_backoff_seconds: int = Field(default=60, ge=1, le=300)
    tls_verify: bool = True
    child_timeout_seconds: int = Field(default=300, ge=30, le=900)
    reclaim_tolerance_bytes: int = Field(default=134217728, ge=0)
    # Host default Ollama model kept loaded while the GPU has room (ADR 0062); unset disables it.
    ollama_default_model: str | None = None
    ollama_default_num_ctx: int = Field(default=8192, ge=512, le=131072)
    ollama_default_check_seconds: float = Field(default=30, ge=5, le=600)
    ollama_default_yield_free_bytes: int = Field(default=1610612736, ge=0)
    ollama_default_restore_headroom_bytes: int = Field(default=2147483648, ge=0)
    ollama_default_restore_stable_checks: int = Field(default=2, ge=1, le=20)
    # Host RAM (MemAvailable): yield below the first while the model is loaded, restore only when
    # MemAvailable minus the model's own host RAM is at or above the second, and not sooner than
    # the hold after a host-memory yield.
    ollama_default_yield_host_available_bytes: int = Field(default=8589934592, ge=0)
    ollama_default_restore_host_available_bytes: int = Field(default=12884901888, ge=0)
    ollama_default_host_yield_hold_seconds: float = Field(default=600, ge=0, le=86400)
    # How often the shared Ollama's stored and resident models are reported; 0 disables it.
    ollama_inventory_seconds: float = Field(default=60, ge=0, le=3600)
