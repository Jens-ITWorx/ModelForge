"""The closed set of settings with a proven per-request serving consumer."""

SERVING_OVERRIDE_KEYS = frozenset(
    {
        "gateway_max_batch_size",
        "gateway_max_input_characters",
        "gateway_request_timeout_seconds",
        "gateway_queue_timeout_seconds",
        "scheduler_telemetry_stale_seconds",
    }
)

CONFIGURATION_FORMAT = "modelforge.serving-configuration.v1"
CONFIGURATION_CONSUMER = "control_plane.serving"
