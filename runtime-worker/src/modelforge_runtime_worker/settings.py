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
