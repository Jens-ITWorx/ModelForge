from __future__ import annotations

from typing import Any


def ollama_resource_failure(
    resources: dict[str, Any],
    runtime_facts: dict[str, Any],
    unload: dict[str, Any],
    *,
    gpu: dict[str, Any] | None,
    max_sequence_length: int,
) -> str | None:
    """Validate observed Ollama residency; a static file lower bound cannot qualify it."""
    invalid = "OLLAMA_RESOURCE_EVIDENCE_INVALID"
    if not isinstance(gpu, dict):
        return invalid
    capacity, gpu_uuid = gpu.get("total_vram_bytes"), gpu.get("uuid")
    if type(capacity) is not int or capacity <= 0 or not gpu_uuid:
        return invalid
    if (resources.get("kind") != "measured" or type(resources.get("batch_size")) is not int
        or resources.get("batch_size") != 1
        or type(resources.get("max_sequence_length")) is not int
        or resources.get("max_sequence_length") != max_sequence_length
        or runtime_facts.get("gpu_uuid") != gpu_uuid):
        return invalid
    samples = resources.get("samples")
    if not isinstance(samples, dict):
        return invalid
    summaries = {
        "before_load": "baseline_vram_bytes",
        "loaded": "loaded_vram_bytes",
        "probe_peak": "peak_vram_bytes",
        "after_unload": "after_unload_vram_bytes",
    }
    for phase, key in summaries.items():
        sample, amount = samples.get(phase), resources.get(key)
        if (not isinstance(sample, dict) or sample.get("gpu_uuid") != gpu_uuid
            or type(amount) is not int or amount < 0
            or type(sample.get("used_vram_bytes")) is not int
            or not 0 <= sample["used_vram_bytes"] < capacity):
            if (isinstance(sample, dict) and type(sample.get("used_vram_bytes")) is int
                and sample["used_vram_bytes"] >= capacity):
                return "INSUFFICIENT_MEASURED_VRAM"
            return invalid
        # The recorded peak is the maximum of the loaded and inference samples.
        if phase != "probe_peak" and sample["used_vram_bytes"] != amount:
            return invalid
    loaded, during = samples["loaded"], samples["probe_peak"]
    peak = resources["peak_vram_bytes"]
    if peak != max(loaded["used_vram_bytes"], during["used_vram_bytes"]) or peak <= 0:
        return invalid
    if peak >= capacity:
        return "INSUFFICIENT_MEASURED_VRAM"
    for sample in (loaded, during):
        resident = sample.get("process_used_vram_bytes")
        model_size = sample.get("resident_model_size_bytes")
        if (type(resident) is not int or type(model_size) is not int or model_size <= 0
            or resident > sample["used_vram_bytes"]
            or sample.get("process_vram_source") != "dedicated_ollama_reported_residency"):
            return invalid
        if model_size >= capacity:
            return "INSUFFICIENT_MEASURED_VRAM"
        if resident <= 0 or resident * 100 < model_size * 98:
            return "CPU_FALLBACK_FORBIDDEN"
    tolerance = unload.get("baseline_tolerance_bytes")
    if (unload.get("status") != "passed" or unload.get("reclaimed") is not True
        or type(tolerance) is not int or not 0 <= tolerance <= 134217728):
        return invalid
    if resources["after_unload_vram_bytes"] > resources["baseline_vram_bytes"] + tolerance:
        return "GPU_MEMORY_NOT_RECLAIMED"
    return None
