from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class RuntimeWorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MODELFORGE_RUNTIME_WORKER_", env_file=".env", extra="ignore"
    )

    control_plane_url: str = "http://api:8000"
    credential_file: Path = Path("/run/secrets/node-credential")
    artifact_root: Path = Path("/models/model-registry")
    request_timeout_seconds: float = Field(default=30, gt=0, le=300)
    # How often runtime probes (operator-started compatibility checks) are asked for.
    poll_interval_seconds: int = Field(default=10, ge=1, le=60)
    # The serving long poll is the idle loop's wait: a queued job wakes it at once, so a longer
    # wait costs no latency, only fewer empty round trips. The control plane caps it at 5 s.
    serving_long_poll_seconds: float = Field(default=5.0, ge=0.1, le=5.0)
    # An unchanged serving state is re-sent this often; any change is sent on the next pass.
    serving_state_heartbeat_seconds: float = Field(default=15, ge=1, le=120)
    idle_retry_seconds: float = Field(default=0.05, ge=0.01, le=1.0)
    max_backoff_seconds: int = Field(default=60, ge=1, le=300)
    tls_verify: bool = True
    child_timeout_seconds: int = Field(default=300, ge=30, le=900)
    reclaim_tolerance_bytes: int = Field(default=134217728, ge=0)
    # Host default Ollama model kept loaded while the GPU has room (ADR 0062); unset or empty
    # disables it.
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

    @field_validator("ollama_default_model", mode="before")
    @classmethod
    def _empty_default_model_disables_the_keeper(cls, value: object) -> object:
        # Compose passes ${MODELFORGE_OLLAMA_DEFAULT_MODEL:-}, so an unset model arrives as "".
        if isinstance(value, str) and not value.strip():
            return None
        return value
