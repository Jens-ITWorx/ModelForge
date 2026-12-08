from enum import StrEnum


class ModelLifecycle(StrEnum):
    DISCOVERED = "discovered"
    CANDIDATE = "candidate"
    DOWNLOADING = "downloading"
    QUARANTINED = "quarantined"
    VERIFIED = "verified"
    TESTING = "testing"
    APPROVED = "approved"
    STANDBY = "standby"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    ARCHIVED = "archived"
    REJECTED = "rejected"
    INCOMPATIBLE = "incompatible"
    SECURITY_BLOCKED = "security_blocked"
    LICENSE_BLOCKED = "license_blocked"


class UpgradeClass(StrEnum):
    TRANSPARENT = "transparent"
    BEHAVIORAL = "behavioral"
    REQUIRES_REINDEX = "requires_reindex"
    SCHEMA_BREAKING = "schema_breaking"


class DeploymentChannel(StrEnum):
    STABLE = "stable"
    CANDIDATE = "candidate"
    EXPERIMENTAL = "experimental"
    ARCHIVE = "archive"


class ResidencyPolicy(StrEnum):
    ALWAYS_WARM = "always_warm"
    KEEP_WARM = "keep_warm"
    LOAD_ON_DEMAND = "load_on_demand"
    EXCLUSIVE = "exclusive"
    LAB_ONLY = "lab_only"


class WorkloadPriority(StrEnum):
    PRODUCTION = "production"
    INTERACTIVE = "interactive"
    BACKGROUND = "background"
    BENCHMARK = "benchmark"
    MAINTENANCE = "maintenance"


class VerificationStatus(StrEnum):
    UNKNOWN = "unknown"
    UNVERIFIED = "unverified"
    QUARANTINED = "quarantined"
    VERIFIED = "verified"
    BLOCKED = "blocked"


class LicenseStatus(StrEnum):
    UNKNOWN = "unknown"
    REVIEW_REQUIRED = "review_required"
    APPROVED = "approved"
    BLOCKED = "blocked"


class ArtifactStatus(StrEnum):
    REMOTE = "remote"
    LOCAL = "local"
    VERIFYING = "verifying"
    VERIFIED = "verified"
    MISSING = "missing"
    CORRUPT = "corrupt"
    QUARANTINED = "quarantined"
    ARCHIVED = "archived"
    UNREACHABLE = "unreachable"


class StorageRootStatus(StrEnum):
    UNKNOWN = "unknown"
    READY = "ready"
    READ_ONLY = "read_only"
    CAPACITY_BLOCKED = "capacity_blocked"
    UNAVAILABLE = "unavailable"
    DEPRECATED = "deprecated"


class DeploymentStatus(StrEnum):
    DRAFT = "draft"
    VALIDATING = "validating"
    READY = "ready"
    ACTIVE = "active"
    UNHEALTHY = "unhealthy"
    RETIRED = "retired"


class MigrationStatus(StrEnum):
    PLANNED = "planned"
    BACKFILLING = "backfilling"
    VALIDATING = "validating"
    SHADOWING = "shadowing"
    READY = "ready"
    PROMOTED = "promoted"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"


class HealthStatus(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


class FailureCode(StrEnum):
    MODEL_LOAD_FAILED = "MODEL_LOAD_FAILED"
    GPU_OOM = "GPU_OOM"
    RUNTIME_CRASH = "RUNTIME_CRASH"
    TIMEOUT = "TIMEOUT"
    INVALID_OUTPUT = "INVALID_OUTPUT"
    HEALTHCHECK_FAILED = "HEALTHCHECK_FAILED"
    ARTIFACT_CORRUPT = "ARTIFACT_CORRUPT"
    DRIVER_ERROR = "DRIVER_ERROR"
    CAPABILITY_UNAVAILABLE = "CAPABILITY_UNAVAILABLE"
    RUNTIME_INCOMPATIBLE = "RUNTIME_INCOMPATIBLE"
    ARTIFACT_INCOMPLETE = "ARTIFACT_INCOMPLETE"
    EXECUTION_NOT_APPROVED = "EXECUTION_NOT_APPROVED"
    RUNTIME_DEPENDENCY_MISSING = "RUNTIME_DEPENDENCY_MISSING"
    OFFLINE_LOAD_VIOLATION = "OFFLINE_LOAD_VIOLATION"
    UNLOAD_FAILED = "UNLOAD_FAILED"
    GPU_MEMORY_NOT_RECLAIMED = "GPU_MEMORY_NOT_RECLAIMED"
    NO_ELIGIBLE_NODE = "NO_ELIGIBLE_NODE"
    INSUFFICIENT_SCHEDULABLE_VRAM = "INSUFFICIENT_SCHEDULABLE_VRAM"
    QUEUE_FULL = "QUEUE_FULL"
    LEASE_TIMEOUT = "LEASE_TIMEOUT"
    RESIDENCY_LOAD_FAILED = "RESIDENCY_LOAD_FAILED"
    RESIDENCY_UNLOAD_FAILED = "RESIDENCY_UNLOAD_FAILED"
    AUTHORIZATION_DENIED = "AUTHORIZATION_DENIED"
    RATE_LIMITED = "RATE_LIMITED"
    EXTERNAL_GPU_PRESSURE = "EXTERNAL_GPU_PRESSURE"
    STALE_RESOURCE_ENVELOPE = "STALE_RESOURCE_ENVELOPE"


class FailureOwner(StrEnum):
    RUNTIME_ADAPTER = "runtime_adapter"
    SCHEDULER = "scheduler"
    GATEWAY = "gateway"
    CONTROL_PLANE = "control_plane"
    OPERATOR = "operator"


class Availability(StrEnum):
    KNOWN = "known"
    UNKNOWN = "unknown"
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"
    TEMPORARILY_FAILED = "temporarily_failed"


class HardwareStatus(StrEnum):
    UNKNOWN = "unknown"
    ACTIVE = "active"
    MISSING = "missing"
    UNAVAILABLE = "unavailable"
    DEGRADED = "degraded"
    PENDING = "pending"
    DECOMMISSIONED = "decommissioned"


class InventorySource(StrEnum):
    HOST = "host"
    NVIDIA_NVML = "nvidia_nvml"


class InventoryRunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    DEGRADED = "degraded"
    FAILED = "failed"


class NodeLiveness(StrEnum):
    ONLINE = "online"
    STALE = "stale"
    OFFLINE = "offline"
    DISABLED = "disabled"
    DECOMMISSIONED = "decommissioned"


class AgentHealth(StrEnum):
    HEALTHY = "healthy"
    INCOMPATIBLE = "incompatible"
    REVOKED = "revoked"
    UNKNOWN = "unknown"


class ObservationSource(StrEnum):
    LOCAL_CONTROL_PLANE = "local_control_plane"
    REMOTE_AGENT = "remote_agent"
