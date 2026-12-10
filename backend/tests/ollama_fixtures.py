from modelforge_api.domain.runtime import AgentRuntimeProbeComplete


def measured_ollama_completion(lease_token: str) -> AgentRuntimeProbeComplete:
    before = {"gpu_uuid": "GPU-test", "used_vram_bytes": 1130168320,
              "process_used_vram_bytes": 0}
    loaded = {"gpu_uuid": "GPU-test", "used_vram_bytes": 2610036736,
              "process_used_vram_bytes": 1479868416,
              "resident_model_size_bytes": 1479868416,
              "process_vram_source": "dedicated_ollama_reported_residency"}
    peak = {**loaded, "used_vram_bytes": 2668756992}
    after = {**before}
    return AgentRuntimeProbeComplete(
        lease_token=lease_token,
        load_result={"status": "passed", "load_time_ms": 200},
        health_result={key: "healthy" for key in ("process", "runtime", "model", "capability")},
        inference_result={"status": "passed", "output_type": "assistant_text",
                          "output_valid": True, "latency_ms": 20},
        unload_result={"status": "passed", "reclaimed": True,
                       "baseline_tolerance_bytes": 134217728},
        measured_resources={
            "kind": "measured",
            "samples": {"before_load": before, "loaded": loaded,
                        "probe_peak": peak, "after_unload": after},
            "baseline_vram_bytes": 1130168320,
            "loaded_vram_bytes": 2610036736,
            "peak_vram_bytes": 2668756992,
            "after_unload_vram_bytes": 1130168320,
            "batch_size": 1,
            "max_sequence_length": 4096,
        },
        runtime_facts={"offline_local_only": True, "trust_remote_code": False,
                       "gpu_uuid": "GPU-test"},
        environment_fingerprint="e" * 64,
    )
