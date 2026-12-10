from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any


@dataclass
class InspectionResult:
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    requires_probe: bool = False


class CompatibilityInspector(abc.ABC):
    @abc.abstractmethod
    def inspect(
        self,
        artifact: dict[str, Any],
        supported_model_types: list[str],
    ) -> InspectionResult: ...


class TransformersInspector(CompatibilityInspector):
    def __init__(self, *, sentence_transformers: bool) -> None:
        self.sentence_transformers = sentence_transformers

    def inspect(
        self,
        artifact: dict[str, Any],
        supported_model_types: list[str],
    ) -> InspectionResult:
        files = set(artifact["files"])
        required = {"config.json", "model.safetensors"}
        if self.sentence_transformers:
            required |= {"modules.json", "1_Pooling/config.json"}
        missing = sorted(required - files)
        blockers = ["MISSING_REQUIRED_FILES:" + ",".join(missing)] if missing else []
        tokenizer_evidence = {
            "tokenizer.json",
            "tokenizer_config.json",
            "sentencepiece.bpe.model",
            "spiece.model",
            "vocab.json",
            "vocab.txt",
        }
        if not files.intersection(tokenizer_evidence):
            blockers.append("MISSING_TOKENIZER_EVIDENCE")
        if "safetensors" not in artifact["formats"]:
            blockers.append("UNSUPPORTED_WEIGHT_FORMAT")
        model_types = set(artifact["model_types"])
        if model_types and not model_types.intersection(supported_model_types):
            blockers.append("MODEL_ARCHITECTURE_UNSUPPORTED")
        warnings = [] if model_types else ["MODEL_ARCHITECTURE_EVIDENCE_UNKNOWN"]
        return InspectionResult(
            blockers=blockers,
            warnings=warnings,
            requires_probe=not model_types,
        )


class VllmInspector(TransformersInspector):
    def __init__(self) -> None:
        super().__init__(sentence_transformers=False)

    def inspect(
        self,
        artifact: dict[str, Any],
        supported_model_types: list[str],
    ) -> InspectionResult:
        result = super().inspect(artifact, supported_model_types)
        result.warnings.append("VLLM_TASK_SUPPORT_REQUIRES_LOCAL_PROBE")
        result.requires_probe = True
        return result


class LlamaCppInspector(CompatibilityInspector):
    def inspect(
        self,
        artifact: dict[str, Any],
        _supported_model_types: list[str],
    ) -> InspectionResult:
        if not any(name.lower().endswith(".gguf") for name in artifact["files"]):
            return InspectionResult(blockers=["NO_GGUF_ARTIFACT_VARIANT"])
        return InspectionResult(requires_probe=True)


class DiffusersInspector(CompatibilityInspector):
    def inspect(
        self,
        artifact: dict[str, Any],
        _supported_model_types: list[str],
    ) -> InspectionResult:
        if "model_index.json" not in artifact["files"]:
            return InspectionResult(blockers=["NOT_A_DIFFUSION_PIPELINE"])
        return InspectionResult(requires_probe=True)


class CustomInspector(CompatibilityInspector):
    def inspect(
        self,
        _artifact: dict[str, Any],
        _supported_model_types: list[str],
    ) -> InspectionResult:
        return InspectionResult(
            warnings=["CUSTOM_ADAPTER_SUPPORT_NOT_DECLARED"],
            requires_probe=True,
        )


INSPECTORS: dict[str, CompatibilityInspector] = {
    "ollama": LlamaCppInspector(),
    "sentence_transformers": TransformersInspector(sentence_transformers=True),
    "qwen3_reranker": TransformersInspector(sentence_transformers=False),
    "transformers_trocr": TransformersInspector(sentence_transformers=False),
    "transformers_siglip2": TransformersInspector(sentence_transformers=False),
    "transformers_whisper": TransformersInspector(sentence_transformers=False),
    "transformers": TransformersInspector(sentence_transformers=False),
    "vllm": VllmInspector(),
    "llama_cpp": LlamaCppInspector(),
    "diffusers": DiffusersInspector(),
    "custom": CustomInspector(),
}


def inspect_runtime_support(
    adapter: str,
    artifact: dict[str, Any],
    supported_model_types: list[str],
) -> InspectionResult:
    return INSPECTORS.get(adapter, CustomInspector()).inspect(artifact, supported_model_types)
