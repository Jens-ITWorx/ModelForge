from __future__ import annotations

import abc
import base64
import gc
import hashlib
import importlib.metadata
import io
import math
import os
import platform
import time
import wave
from pathlib import Path
from typing import Any, Literal


class RuntimeAdapter(abc.ABC):
    """Typed lifecycle boundary for one controlled model runtime."""

    load_time_ms: float
    before: dict[str, Any]
    loaded: dict[str, Any]
    during: dict[str, Any]

    @abc.abstractmethod
    def inspect_support(self, lease: dict[str, Any]) -> None: ...

    @abc.abstractmethod
    def prepare(self) -> None: ...

    @abc.abstractmethod
    def start(self, model_path: Path, profile: dict[str, Any]) -> None: ...

    @abc.abstractmethod
    def probe(self, probe_input: str) -> dict[str, Any]: ...

    @abc.abstractmethod
    def invoke(self, inputs: list[str], *, input_type: str = "raw") -> dict[str, Any]: ...

    def invoke_modality(self, payload: dict[str, Any]) -> dict[str, Any]:
        from modelforge_runtime_worker.probe import ProbeFailure

        raise ProbeFailure("RUNTIME_INCOMPATIBLE", "adapter has no modality invocation")

    @abc.abstractmethod
    def health(self) -> dict[str, str]: ...

    @abc.abstractmethod
    def stop(self) -> None: ...

    @abc.abstractmethod
    def unload(self) -> None: ...

    @abc.abstractmethod
    def collect_runtime_facts(self, lease: dict[str, Any]) -> dict[str, Any]: ...

    @abc.abstractmethod
    def measured_resources(self, profile: dict[str, Any]) -> dict[str, Any]: ...


class SentenceTransformersAdapter(RuntimeAdapter):
    def __init__(self) -> None:
        self.torch: Any | None = None
        self.model: Any | None = None
        self.load_time_ms = 0.0
        self.inference_latency_ms = 0.0
        self.before: dict[str, Any] = {}
        self.loaded: dict[str, Any] = {}
        self.during: dict[str, Any] = {}
        self.inference: dict[str, Any] = {}
        self.input_semantics: dict[str, Any] = {}

    def inspect_support(self, lease: dict[str, Any]) -> None:
        from modelforge_runtime_worker.probe import ProbeFailure

        if lease["runtime_profile"]["adapter"] != "sentence_transformers":
            raise ProbeFailure(
                "RUNTIME_INCOMPATIBLE", "sentence-transformers adapter was not selected"
            )
        if lease["runtime_profile"].get("trust_remote_code") is not False:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "remote repository code is forbidden")
        if lease["runtime_profile"].get("network_egress") is not False:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "runtime network egress is forbidden")

    def prepare(self) -> None:
        os.environ.update(
            {
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "HF_DATASETS_OFFLINE": "1",
                "TOKENIZERS_PARALLELISM": "false",
            }
        )

    def start(self, model_path: Path, profile: dict[str, Any]) -> None:
        import torch
        from sentence_transformers import SentenceTransformer

        from modelforge_runtime_worker.probe import deny_external_network, gpu_sample

        self.torch = torch
        torch.cuda.init()
        torch.cuda.empty_cache()
        self.before = gpu_sample()
        torch.cuda.reset_peak_memory_stats()
        started = time.perf_counter()
        launch_parameters = profile.get("launch_parameters", {})
        semantics = launch_parameters.get("embedding_input_semantics", {})
        if not isinstance(semantics, dict):
            raise ValueError("embedding_input_semantics must be an object")
        self.input_semantics = semantics
        output_dimension = launch_parameters.get("output_dimension")
        if output_dimension is not None and (
            not isinstance(output_dimension, int) or not 32 <= output_dimension <= 8192
        ):
            raise ValueError("output_dimension is outside the bounded range")
        tokenizer_kwargs: dict[str, Any] = {"local_files_only": True}
        padding_side = launch_parameters.get("padding_side")
        if padding_side in {"left", "right"}:
            tokenizer_kwargs["padding_side"] = padding_side
        constructor_kwargs = {"truncate_dim": output_dimension} if output_dimension else {}
        with deny_external_network():
            self.model = SentenceTransformer(
                str(model_path),
                device="cuda",
                trust_remote_code=False,
                local_files_only=True,
                model_kwargs={"torch_dtype": torch.bfloat16},
                tokenizer_kwargs=tokenizer_kwargs,
                **constructor_kwargs,
            )
            self.model.max_seq_length = int(profile["max_sequence_length"])
        torch.cuda.synchronize()
        self.load_time_ms = (time.perf_counter() - started) * 1000
        self.loaded = gpu_sample()

    def probe(self, probe_input: str) -> dict[str, Any]:
        from modelforge_runtime_worker.probe import ProbeFailure, deny_external_network, gpu_sample

        if self.model is None or self.torch is None:
            raise ProbeFailure("MODEL_LOAD_FAILED", "model was not loaded")
        started = time.perf_counter()
        with deny_external_network():
            vector = self.model.encode(
                [probe_input],
                batch_size=1,
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        self.torch.cuda.synchronize()
        self.inference_latency_ms = (time.perf_counter() - started) * 1000
        self.during = gpu_sample()
        shape = list(vector.shape)
        dimension = int(shape[-1]) if len(shape) == 2 and shape[0] == 1 else 0
        finite = bool(vector.size and all(math.isfinite(float(value)) for value in vector.flat))
        norm = float((vector[0] ** 2).sum() ** 0.5) if dimension else None
        self.inference = {
            "status": "passed" if finite and dimension > 0 else "failed",
            "output_type": "float_vector",
            "shape": shape,
            "dimension": dimension,
            "finite": finite,
            "l2_norm": norm,
            "latency_ms": self.inference_latency_ms,
            "input_sha256": hashlib.sha256(probe_input.encode()).hexdigest(),
        }
        del vector
        return self.inference

    def invoke(self, inputs: list[str], *, input_type: str = "raw") -> dict[str, Any]:
        from modelforge_runtime_worker.probe import ProbeFailure, deny_external_network, gpu_sample

        if self.model is None or self.torch is None:
            raise ProbeFailure("MODEL_LOAD_FAILED", "model was not loaded")
        if not inputs or len(inputs) > 8 or any(not value.strip() for value in inputs):
            raise ProbeFailure("INVALID_INPUT", "embedding input batch is invalid")
        prepared_inputs = self._apply_input_semantics(inputs, input_type)
        started = time.perf_counter()
        with deny_external_network():
            preprocess_started = time.perf_counter()
            tokenized = self.model.tokenize(prepared_inputs)
            attention_mask = tokenized.get("attention_mask")
            prompt_tokens = int(attention_mask.sum().item()) if attention_mask is not None else 0
            preprocess_ms = (time.perf_counter() - preprocess_started) * 1000
            inference_started = time.perf_counter()
            vectors = self.model.encode(
                prepared_inputs,
                batch_size=min(len(inputs), 8),
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        self.torch.cuda.synchronize()
        inference_ms = (time.perf_counter() - inference_started) * 1000
        self.inference_latency_ms = inference_ms
        self.during = gpu_sample()
        shape = list(vectors.shape)
        dimension = int(shape[-1]) if len(shape) == 2 and shape[0] == len(inputs) else 0
        finite = bool(vectors.size and all(math.isfinite(float(value)) for value in vectors.flat))
        normalized = bool(
            finite
            and dimension > 0
            and all(abs(float((vector**2).sum() ** 0.5) - 1.0) <= 0.02 for vector in vectors)
        )
        serialize_started = time.perf_counter()
        serialized_vectors = vectors.astype("float32").tolist()
        serialization_ms = (time.perf_counter() - serialize_started) * 1000
        worker_total_ms = (time.perf_counter() - started) * 1000
        result = {
            "vectors": serialized_vectors,
            "count": len(inputs),
            "shape": shape,
            "dimension": dimension,
            "finite": finite,
            "normalized": normalized,
            "prompt_tokens": prompt_tokens,
            "inference_time_ms": inference_ms,
            "timings": {
                "preprocess_ms": preprocess_ms,
                "inference_ms": inference_ms,
                "serialization_ms": serialization_ms,
                "worker_total_ms": worker_total_ms,
            },
        }
        self.inference = {
            "finite": finite,
            "dimension": dimension,
            "normalized": normalized,
        }
        del vectors
        return result

    def _apply_input_semantics(self, inputs: list[str], input_type: str) -> list[str]:
        if input_type not in {"raw", "query", "document"}:
            raise ValueError("unsupported embedding input type")
        if not self.input_semantics:
            return inputs
        if input_type == "raw":
            if self.input_semantics.get("raw_allowed") is not True:
                from modelforge_runtime_worker.probe import ProbeFailure

                raise ProbeFailure(
                    "INVALID_INPUT", "runtime profile requires typed input semantics"
                )
            return inputs
        key = "query_prefix" if input_type == "query" else "document_prefix"
        prefix = self.input_semantics.get(key)
        if not isinstance(prefix, str) or len(prefix) > 2048:
            from modelforge_runtime_worker.probe import ProbeFailure

            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "runtime input semantics are invalid")
        return [prefix + value for value in inputs]

    def health(self) -> dict[str, str]:
        valid = bool(self.inference.get("finite") and self.inference.get("dimension", 0) > 0)
        return {
            "process": "healthy",
            "runtime": "healthy" if self.model is not None else "unhealthy",
            "model": "healthy" if valid else "unhealthy",
            "capability": "not_routed_in_m4",
        }

    def stop(self) -> None:
        self.model = None

    def unload(self) -> None:
        self.stop()
        # Torch modules can form cycles; collect them before releasing the
        # CUDA cache in this long-lived serving process.
        gc.collect()
        if self.torch is not None:
            self.torch.cuda.synchronize()
            self.torch.cuda.empty_cache()

    def collect_runtime_facts(self, lease: dict[str, Any]) -> dict[str, Any]:
        if self.torch is None:
            return {}
        profile = lease["runtime_profile"]
        environment = lease["runtime_environment"]
        return {
            "adapter": "sentence_transformers",
            "runtime_version": importlib.metadata.version("sentence-transformers"),
            "transformers_version": importlib.metadata.version("transformers"),
            "torch_version": self.torch.__version__,
            "python_version": platform.python_version(),
            "cuda_runtime_version": self.torch.version.cuda,
            "image_digest": environment["image_digest"],
            "artifact_set_id": lease["artifact_set_id"],
            "revision_sha": lease["revision_sha"],
            "runtime_profile_id": profile["id"],
            "gpu_uuid": self.during["gpu_uuid"],
            "offline_local_only": True,
            "trust_remote_code": False,
            "network_attempts": 0,
        }

    def measured_resources(self, profile: dict[str, Any]) -> dict[str, Any]:
        peak = max(self.loaded["used_vram_bytes"], self.during["used_vram_bytes"])
        process_peak = int(self.torch.cuda.max_memory_allocated()) if self.torch else 0
        return {
            "kind": "measured",
            "samples": {
                "before_load": self.before,
                "loaded": self.loaded,
                "probe_peak": self.during,
            },
            "baseline_vram_bytes": self.before["used_vram_bytes"],
            "loaded_vram_bytes": self.loaded["used_vram_bytes"],
            "peak_vram_bytes": peak,
            "process_peak_allocated_vram_bytes": process_peak,
            "delta_peak_vram_bytes": max(0, peak - self.before["used_vram_bytes"]),
            "batch_size": 1,
            "max_sequence_length": int(profile["max_sequence_length"]),
        }


class QwenRerankerAdapter(RuntimeAdapter):
    """Offline Qwen3 causal-LM reranker with bounded pair scoring."""

    _SYSTEM = (
        "Judge whether the Document meets the requirements based on the Query and the "
        'Instruct provided. Note that the answer can only be "yes" or "no".'
    )
    _DEFAULT_INSTRUCTION = (
        "Given a web search query, retrieve relevant passages that answer the query"
    )

    def __init__(self) -> None:
        self.torch: Any | None = None
        self.model: Any | None = None
        self.tokenizer: Any | None = None
        self.load_time_ms = 0.0
        self.inference_latency_ms = 0.0
        self.before: dict[str, Any] = {}
        self.loaded: dict[str, Any] = {}
        self.during: dict[str, Any] = {}
        self.inference: dict[str, Any] = {}
        self.max_sequence_length = 8192
        self.batch_size = 8
        self.instruction = self._DEFAULT_INSTRUCTION
        self.yes_token_id = 0
        self.no_token_id = 0

    def inspect_support(self, lease: dict[str, Any]) -> None:
        from modelforge_runtime_worker.probe import ProbeFailure

        profile = lease["runtime_profile"]
        if profile["adapter"] != "qwen3_reranker":
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "Qwen3 reranker adapter was not selected")
        if profile.get("trust_remote_code") is not False:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "remote repository code is forbidden")
        if profile.get("network_egress") is not False:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "runtime network egress is forbidden")

    def prepare(self) -> None:
        os.environ.update(
            {
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "HF_DATASETS_OFFLINE": "1",
                "TOKENIZERS_PARALLELISM": "false",
            }
        )

    def start(self, model_path: Path, profile: dict[str, Any]) -> None:
        import torch
        from transformers import (  # type: ignore[import-not-found]
            AutoModelForCausalLM,
            AutoTokenizer,
        )

        from modelforge_runtime_worker.probe import deny_external_network, gpu_sample

        self.torch = torch
        torch.cuda.init()
        torch.cuda.empty_cache()
        self.before = gpu_sample()
        torch.cuda.reset_peak_memory_stats()
        parameters = profile.get("launch_parameters", {})
        self.max_sequence_length = int(profile["max_sequence_length"])
        self.batch_size = min(max(int(parameters.get("rerank_batch_size", 8)), 1), 8)
        instruction = parameters.get("rerank_instruction", self._DEFAULT_INSTRUCTION)
        if not isinstance(instruction, str) or not instruction.strip() or len(instruction) > 2000:
            raise ValueError("rerank_instruction is invalid")
        self.instruction = instruction
        started = time.perf_counter()
        with deny_external_network():
            self.tokenizer = AutoTokenizer.from_pretrained(
                str(model_path), trust_remote_code=False, local_files_only=True
            )
            self.model = AutoModelForCausalLM.from_pretrained(
                str(model_path),
                trust_remote_code=False,
                local_files_only=True,
                torch_dtype=torch.bfloat16,
            )
            self.model.to("cuda")
            self.model.eval()
        yes_tokens = self.tokenizer.encode("yes", add_special_tokens=False)
        no_tokens = self.tokenizer.encode("no", add_special_tokens=False)
        if len(yes_tokens) != 1 or len(no_tokens) != 1:
            raise ValueError("reranker yes/no score tokens are not singular")
        self.yes_token_id = int(yes_tokens[0])
        self.no_token_id = int(no_tokens[0])
        torch.cuda.synchronize()
        self.load_time_ms = (time.perf_counter() - started) * 1000
        self.loaded = gpu_sample()

    def _prompt(self, query: str, document: str) -> str:
        if self.tokenizer is None:
            raise RuntimeError("tokenizer is unavailable")
        messages = [
            {"role": "system", "content": self._SYSTEM},
            {
                "role": "user",
                "content": (
                    f"<Instruct>: {self.instruction}\n<Query>: {query}\n<Document>: {document}"
                ),
            },
        ]
        return str(
            self.tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
            )
        )

    def probe(self, probe_input: str) -> dict[str, Any]:
        result = self.rerank(
            probe_input,
            [{"id": "probe", "text": "ModelForge local reranking runtime probe"}],
            1,
        )
        score = float(result["results"][0]["score"])
        self.inference = {
            "status": "passed" if math.isfinite(score) else "failed",
            "output_type": "ranked_scores",
            "count": 1,
            "finite": math.isfinite(score),
            "score": score,
            "latency_ms": result["inference_time_ms"],
            "input_sha256": hashlib.sha256(probe_input.encode()).hexdigest(),
        }
        return self.inference

    def invoke(self, inputs: list[str], *, input_type: str = "raw") -> dict[str, Any]:
        from modelforge_runtime_worker.probe import ProbeFailure

        raise ProbeFailure("INVALID_INPUT", "reranker requires a typed query/document payload")

    def rerank(self, query: str, documents: list[dict[str, str]], top_n: int) -> dict[str, Any]:
        from modelforge_runtime_worker.probe import ProbeFailure, deny_external_network, gpu_sample

        if self.model is None or self.tokenizer is None or self.torch is None:
            raise ProbeFailure("MODEL_LOAD_FAILED", "model was not loaded")
        if (
            not query.strip()
            or not documents
            or len(documents) > 40
            or top_n < 1
            or top_n > min(10, len(documents))
        ):
            raise ProbeFailure("INVALID_INPUT", "reranking request is outside bounded limits")
        if len({document["id"] for document in documents}) != len(documents):
            raise ProbeFailure("INVALID_INPUT", "reranking document ids must be unique")
        prompts = [self._prompt(query, document["text"]) for document in documents]
        scores: list[float] = []
        prompt_tokens = 0
        started = time.perf_counter()
        preprocess_ms = 0.0
        inference_started = time.perf_counter()
        with deny_external_network(), self.torch.inference_mode():
            for offset in range(0, len(prompts), self.batch_size):
                batch = prompts[offset : offset + self.batch_size]
                preprocess_started = time.perf_counter()
                tokenized = self.tokenizer(
                    batch,
                    padding=True,
                    truncation=True,
                    max_length=self.max_sequence_length,
                    return_tensors="pt",
                )
                prompt_tokens += int(tokenized["attention_mask"].sum().item())
                tokenized = {key: value.to("cuda") for key, value in tokenized.items()}
                preprocess_ms += (time.perf_counter() - preprocess_started) * 1000
                logits = self.model(**tokenized).logits[:, -1, :]
                pair_logits = logits[:, [self.no_token_id, self.yes_token_id]].float()
                batch_scores = self.torch.softmax(pair_logits, dim=1)[:, 1].cpu().tolist()
                scores.extend(float(value) for value in batch_scores)
                del logits, pair_logits, tokenized
        self.torch.cuda.synchronize()
        inference_ms = (time.perf_counter() - inference_started) * 1000
        self.inference_latency_ms = inference_ms
        self.during = gpu_sample()
        if len(scores) != len(documents) or not all(math.isfinite(score) for score in scores):
            raise ProbeFailure("INVALID_OUTPUT", "reranker returned invalid scores")
        ordered = sorted(
            zip(documents, scores, range(len(documents)), strict=True),
            key=lambda item: (-item[1], item[2]),
        )[:top_n]
        serialize_started = time.perf_counter()
        results = [
            {"id": document["id"], "score": score, "rank": rank}
            for rank, (document, score, _index) in enumerate(ordered, 1)
        ]
        serialization_ms = (time.perf_counter() - serialize_started) * 1000
        return {
            "results": results,
            "count": len(documents),
            "top_n": top_n,
            "finite": True,
            "prompt_tokens": prompt_tokens,
            "inference_time_ms": inference_ms,
            "timings": {
                "preprocess_ms": preprocess_ms,
                "inference_ms": inference_ms,
                "serialization_ms": serialization_ms,
                "worker_total_ms": (time.perf_counter() - started) * 1000,
            },
        }

    def health(self) -> dict[str, str]:
        valid = bool(self.inference.get("finite"))
        return {
            "process": "healthy",
            "runtime": "healthy" if self.model is not None else "unhealthy",
            "model": "healthy" if valid else "unhealthy",
            "capability": "healthy" if valid else "unhealthy",
        }

    def stop(self) -> None:
        self.model = None
        self.tokenizer = None

    def unload(self) -> None:
        self.stop()
        gc.collect()
        if self.torch is not None:
            self.torch.cuda.synchronize()
            self.torch.cuda.empty_cache()

    def collect_runtime_facts(self, lease: dict[str, Any]) -> dict[str, Any]:
        if self.torch is None:
            return {}
        profile = lease["runtime_profile"]
        environment = lease["runtime_environment"]
        return {
            "adapter": "qwen3_reranker",
            "transformers_version": importlib.metadata.version("transformers"),
            "torch_version": self.torch.__version__,
            "python_version": platform.python_version(),
            "cuda_runtime_version": self.torch.version.cuda,
            "image_digest": environment["image_digest"],
            "artifact_set_id": lease["artifact_set_id"],
            "revision_sha": lease["revision_sha"],
            "runtime_profile_id": profile["id"],
            "gpu_uuid": self.during["gpu_uuid"],
            "offline_local_only": True,
            "trust_remote_code": False,
            "network_attempts": 0,
        }

    def measured_resources(self, profile: dict[str, Any]) -> dict[str, Any]:
        peak = max(self.loaded["used_vram_bytes"], self.during["used_vram_bytes"])
        process_peak = int(self.torch.cuda.max_memory_allocated()) if self.torch else 0
        return {
            "kind": "measured",
            "samples": {
                "before_load": self.before,
                "loaded": self.loaded,
                "probe_peak": self.during,
            },
            "baseline_vram_bytes": self.before["used_vram_bytes"],
            "loaded_vram_bytes": self.loaded["used_vram_bytes"],
            "peak_vram_bytes": peak,
            "process_peak_allocated_vram_bytes": process_peak,
            "delta_peak_vram_bytes": max(0, peak - self.before["used_vram_bytes"]),
            "batch_size": self.batch_size,
            "max_sequence_length": int(profile["max_sequence_length"]),
        }


class _CudaTransformersAdapter(RuntimeAdapter):
    adapter_name = ""

    def __init__(self) -> None:
        self.torch: Any | None = None
        self.model: Any | None = None
        self.processor: Any | None = None
        self.load_time_ms = 0.0
        self.inference_latency_ms = 0.0
        self.before: dict[str, Any] = {}
        self.loaded: dict[str, Any] = {}
        self.during: dict[str, Any] = {}
        self.inference: dict[str, Any] = {}
        self.batch_size = 1

    def inspect_support(self, lease: dict[str, Any]) -> None:
        from modelforge_runtime_worker.probe import ProbeFailure

        profile = lease["runtime_profile"]
        if profile.get("adapter") != self.adapter_name:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "specialized adapter was not selected")
        if profile.get("trust_remote_code") is not False:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "remote repository code is forbidden")
        if profile.get("network_egress") is not False:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "runtime network egress is forbidden")

    def prepare(self) -> None:
        os.environ.update(
            {
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "HF_DATASETS_OFFLINE": "1",
                "TOKENIZERS_PARALLELISM": "false",
            }
        )

    def _begin_load(self) -> float:
        import torch

        from modelforge_runtime_worker.probe import gpu_sample

        self.torch = torch
        torch.cuda.init()
        torch.cuda.empty_cache()
        self.before = gpu_sample()
        torch.cuda.reset_peak_memory_stats()
        return time.perf_counter()

    def _finish_load(self, started: float) -> None:
        from modelforge_runtime_worker.probe import gpu_sample

        if self.torch is None:
            raise RuntimeError("torch was not initialized")
        self.torch.cuda.synchronize()
        self.load_time_ms = (time.perf_counter() - started) * 1000
        self.loaded = gpu_sample()

    @staticmethod
    def _image(value: str) -> Any:
        from PIL import Image

        from modelforge_runtime_worker.probe import ProbeFailure

        try:
            raw = base64.b64decode(value, validate=True)
            opened = Image.open(io.BytesIO(raw))
            opened.load()
            image: Any = opened.convert("RGB")
        except Exception as exc:
            raise ProbeFailure("INVALID_INPUT", "image is not a valid PNG or JPEG") from exc
        if image.width > 4096 or image.height > 4096:
            raise ProbeFailure("INVALID_INPUT", "image dimensions exceed 4096x4096")
        return image

    def invoke(self, inputs: list[str], *, input_type: str = "raw") -> dict[str, Any]:
        from modelforge_runtime_worker.probe import ProbeFailure

        raise ProbeFailure("RUNTIME_INCOMPATIBLE", "adapter requires a typed modality payload")

    def health(self) -> dict[str, str]:
        valid = self.inference.get("status") == "passed"
        return {
            "process": "healthy",
            "runtime": "healthy" if self.model is not None else "unhealthy",
            "model": "healthy" if valid else "unhealthy",
            "capability": "healthy" if valid else "unhealthy",
        }

    def stop(self) -> None:
        self.model = None
        self.processor = None

    def unload(self) -> None:
        self.stop()
        gc.collect()
        if self.torch is not None:
            self.torch.cuda.synchronize()
            self.torch.cuda.empty_cache()

    def collect_runtime_facts(self, lease: dict[str, Any]) -> dict[str, Any]:
        if self.torch is None:
            return {}
        profile = lease["runtime_profile"]
        environment = lease["runtime_environment"]
        return {
            "adapter": self.adapter_name,
            "transformers_version": importlib.metadata.version("transformers"),
            "torch_version": self.torch.__version__,
            "python_version": platform.python_version(),
            "cuda_runtime_version": self.torch.version.cuda,
            "image_digest": environment["image_digest"],
            "artifact_set_id": lease["artifact_set_id"],
            "revision_sha": lease["revision_sha"],
            "runtime_profile_id": profile["id"],
            "gpu_uuid": self.during.get("gpu_uuid", self.loaded.get("gpu_uuid", "")),
            "offline_local_only": True,
            "trust_remote_code": False,
            "network_attempts": 0,
        }

    def measured_resources(self, profile: dict[str, Any]) -> dict[str, Any]:
        peak = max(
            int(self.loaded.get("used_vram_bytes", 0)),
            int(self.during.get("used_vram_bytes", 0)),
        )
        process_peak = int(self.torch.cuda.max_memory_allocated()) if self.torch else 0
        return {
            "kind": "measured",
            "samples": {
                "before_load": self.before,
                "loaded": self.loaded,
                "probe_peak": self.during,
            },
            "baseline_vram_bytes": self.before["used_vram_bytes"],
            "loaded_vram_bytes": self.loaded["used_vram_bytes"],
            "peak_vram_bytes": peak,
            "process_peak_allocated_vram_bytes": process_peak,
            "delta_peak_vram_bytes": max(0, peak - self.before["used_vram_bytes"]),
            "batch_size": self.batch_size,
            "max_sequence_length": int(profile.get("max_sequence_length", 1)),
        }


class TrOCRAdapter(_CudaTransformersAdapter):
    adapter_name = "transformers_trocr"

    def __init__(self) -> None:
        super().__init__()
        self.max_new_tokens = 256

    def start(self, model_path: Path, profile: dict[str, Any]) -> None:
        from transformers import TrOCRProcessor, VisionEncoderDecoderModel

        from modelforge_runtime_worker.probe import deny_external_network

        started = self._begin_load()
        if self.torch is None:
            raise RuntimeError("torch was not initialized")
        launch = profile.get("launch_parameters", {})
        self.max_new_tokens = int(launch.get("max_new_tokens", 256))
        with deny_external_network():
            self.processor = TrOCRProcessor.from_pretrained(
                str(model_path), local_files_only=True, trust_remote_code=False
            )
            self.model = VisionEncoderDecoderModel.from_pretrained(
                str(model_path),
                local_files_only=True,
                trust_remote_code=False,
                torch_dtype=self.torch.float16,
            ).to("cuda").eval()
        self._finish_load(started)

    def probe(self, probe_input: str) -> dict[str, Any]:
        from PIL import Image, ImageDraw

        image = Image.new("RGB", (640, 96), "white")
        ImageDraw.Draw(image).text((20, 30), "ModelForge OCR probe", fill="black")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        result = self.invoke_modality(
            {
                "content_base64": base64.b64encode(buffer.getvalue()).decode(),
                "media_type": "image/png",
                "language_hint": "en",
            }
        )
        self.inference = {
            "status": "passed" if isinstance(result.get("text"), str) else "failed",
            "output_type": "ocr_text",
            "text_present": bool(result.get("text")),
            "output_valid": isinstance(result.get("text"), str),
            "latency_ms": result["inference_time_ms"],
            "input_sha256": hashlib.sha256(probe_input.encode()).hexdigest(),
        }
        return self.inference

    def invoke_modality(self, payload: dict[str, Any]) -> dict[str, Any]:
        from modelforge_runtime_worker.probe import ProbeFailure, deny_external_network, gpu_sample

        if self.model is None or self.processor is None or self.torch is None:
            raise ProbeFailure("MODEL_LOAD_FAILED", "OCR model was not loaded")
        if payload.get("media_type") not in {"image/png", "image/jpeg"}:
            raise ProbeFailure("INVALID_INPUT", "OCR media type is unsupported")
        image = self._image(str(payload.get("content_base64", "")))
        started = time.perf_counter()
        preprocess_started = time.perf_counter()
        inputs = self.processor(images=image, return_tensors="pt")
        pixel_values = inputs.pixel_values.to(device="cuda", dtype=self.torch.float16)
        preprocess_ms = (time.perf_counter() - preprocess_started) * 1000
        inference_started = time.perf_counter()
        with deny_external_network(), self.torch.inference_mode():
            generated = self.model.generate(pixel_values, max_new_tokens=self.max_new_tokens)
        self.torch.cuda.synchronize()
        inference_ms = (time.perf_counter() - inference_started) * 1000
        text = str(self.processor.batch_decode(generated, skip_special_tokens=True)[0]).strip()
        self.inference_latency_ms = inference_ms
        self.during = gpu_sample()
        blocks = (
            [
                {
                    "text": text,
                    "order": 0,
                    "bbox": [0, 0, image.width, image.height],
                    "confidence": None,
                }
            ]
            if text
            else []
        )
        return {
            "output_type": "ocr_text",
            "text": text,
            "pages": [{"page": 1, "width": image.width, "height": image.height, "blocks": blocks}],
            "confidence": None,
            "inference_time_ms": inference_ms,
            "timings": {
                "preprocess_ms": preprocess_ms,
                "inference_ms": inference_ms,
                "serialization_ms": 0.0,
                "worker_total_ms": (time.perf_counter() - started) * 1000,
            },
        }


class Siglip2Adapter(_CudaTransformersAdapter):
    adapter_name = "transformers_siglip2"

    @staticmethod
    def item_modality(item: dict[str, Any]) -> Literal["image", "text"]:
        image = item.get("image_base64")
        text = item.get("text")
        if isinstance(image, str) and image:
            return "image"
        if isinstance(text, str) and text.strip():
            return "text"
        from modelforge_runtime_worker.probe import ProbeFailure

        raise ProbeFailure("INVALID_INPUT", "visual item has no supported content")

    def start(self, model_path: Path, profile: dict[str, Any]) -> None:
        from transformers import AutoModel, AutoProcessor

        from modelforge_runtime_worker.probe import deny_external_network

        started = self._begin_load()
        if self.torch is None:
            raise RuntimeError("torch was not initialized")
        with deny_external_network():
            self.processor = AutoProcessor.from_pretrained(
                str(model_path), local_files_only=True, trust_remote_code=False
            )
            self.model = AutoModel.from_pretrained(
                str(model_path),
                local_files_only=True,
                trust_remote_code=False,
                torch_dtype=self.torch.float16,
            ).to("cuda").eval()
        self._finish_load(started)

    def probe(self, probe_input: str) -> dict[str, Any]:
        from PIL import Image

        image = Image.new("RGB", (384, 384), (210, 20, 30))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        result = self.invoke_modality(
            {
                "items": [
                    {
                        "image_base64": base64.b64encode(buffer.getvalue()).decode(),
                        "media_type": "image/png",
                    }
                ]
            }
        )
        self.inference = {
            "status": "passed" if result.get("finite") is True else "failed",
            "output_type": "float_vector",
            "dimension": result["dimension"],
            "shape": [1, result["dimension"]],
            "finite": result["finite"],
            "normalized": result["normalized"],
            "latency_ms": result["inference_time_ms"],
            "input_sha256": hashlib.sha256(probe_input.encode()).hexdigest(),
        }
        return self.inference

    def invoke_modality(self, payload: dict[str, Any]) -> dict[str, Any]:
        from modelforge_runtime_worker.probe import ProbeFailure, deny_external_network, gpu_sample

        if self.model is None or self.processor is None or self.torch is None:
            raise ProbeFailure("MODEL_LOAD_FAILED", "vision model was not loaded")
        items = payload.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= 4:
            raise ProbeFailure("INVALID_INPUT", "visual embedding batch is invalid")
        started = time.perf_counter()
        preprocess_ms = 0.0
        inference_started = time.perf_counter()
        vectors: list[list[float]] = []
        with deny_external_network(), self.torch.inference_mode():
            for item in items:
                if not isinstance(item, dict):
                    raise ProbeFailure("INVALID_INPUT", "visual item is malformed")
                preprocess_started = time.perf_counter()
                modality = self.item_modality(item)
                if modality == "image":
                    image = self._image(str(item["image_base64"]))
                    inputs = self.processor(images=image, return_tensors="pt")
                    inputs = {key: value.to("cuda") for key, value in inputs.items()}
                    preprocess_ms += (time.perf_counter() - preprocess_started) * 1000
                    features = self.model.get_image_features(**inputs)
                elif modality == "text":
                    inputs = self.processor(
                        text=[str(item["text"])], padding="max_length", return_tensors="pt"
                    )
                    inputs = {key: value.to("cuda") for key, value in inputs.items()}
                    preprocess_ms += (time.perf_counter() - preprocess_started) * 1000
                    features = self.model.get_text_features(**inputs)
                normalized = self.torch.nn.functional.normalize(features.float(), dim=-1)
                vectors.append([float(value) for value in normalized[0].cpu().tolist()])
        self.torch.cuda.synchronize()
        inference_ms = (time.perf_counter() - inference_started) * 1000
        self.inference_latency_ms = inference_ms
        self.during = gpu_sample()
        dimension = len(vectors[0]) if vectors else 0
        finite = dimension > 0 and all(
            len(vector) == dimension and all(math.isfinite(value) for value in vector)
            for vector in vectors
        )
        return {
            "output_type": "float_vector",
            "vectors": vectors,
            "count": len(vectors),
            "dimension": dimension,
            "normalized": True,
            "finite": finite,
            "inference_time_ms": inference_ms,
            "timings": {
                "preprocess_ms": preprocess_ms,
                "inference_ms": inference_ms,
                "serialization_ms": 0.0,
                "worker_total_ms": (time.perf_counter() - started) * 1000,
            },
        }


class WhisperAdapter(_CudaTransformersAdapter):
    adapter_name = "transformers_whisper"

    def start(self, model_path: Path, profile: dict[str, Any]) -> None:
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

        from modelforge_runtime_worker.probe import deny_external_network

        started = self._begin_load()
        if self.torch is None:
            raise RuntimeError("torch was not initialized")
        with deny_external_network():
            self.processor = AutoProcessor.from_pretrained(
                str(model_path), local_files_only=True, trust_remote_code=False
            )
            self.model = AutoModelForSpeechSeq2Seq.from_pretrained(
                str(model_path),
                local_files_only=True,
                trust_remote_code=False,
                torch_dtype=self.torch.float16,
                low_cpu_mem_usage=True,
            ).to("cuda").eval()
        self._finish_load(started)

    @staticmethod
    def _wav(value: str) -> tuple[Any, float]:
        import numpy as np

        from modelforge_runtime_worker.probe import ProbeFailure

        try:
            raw = base64.b64decode(value, validate=True)
            with wave.open(io.BytesIO(raw), "rb") as stream:
                channels = stream.getnchannels()
                width = stream.getsampwidth()
                rate = stream.getframerate()
                frames = stream.getnframes()
                content = stream.readframes(frames)
        except Exception as exc:
            raise ProbeFailure("INVALID_INPUT", "audio is not a valid PCM WAV") from exc
        if channels not in {1, 2} or width != 2 or not 8000 <= rate <= 48000:
            raise ProbeFailure("INVALID_INPUT", "WAV must be mono/stereo 16-bit PCM at 8-48 kHz")
        duration = frames / rate
        if not 0 < duration <= 120:
            raise ProbeFailure("INVALID_INPUT", "audio duration exceeds 120 seconds")
        samples = np.frombuffer(content, dtype="<i2").astype("float32") / 32768.0
        if channels == 2:
            samples = samples.reshape(-1, 2).mean(axis=1)
        if rate != 16000:
            target_count = max(1, round(len(samples) * 16000 / rate))
            samples = np.interp(
                np.linspace(0, len(samples) - 1, target_count),
                np.arange(len(samples)),
                samples,
            ).astype("float32")
        return samples, duration

    def probe(self, probe_input: str) -> dict[str, Any]:
        import struct

        sample_rate = 16000
        samples = [
            int(500 * math.sin(2 * math.pi * 220 * index / sample_rate))
            for index in range(sample_rate)
        ]
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(sample_rate)
            stream.writeframes(b"".join(struct.pack("<h", value) for value in samples))
        result = self.invoke_modality(
            {
                "audio_base64": base64.b64encode(buffer.getvalue()).decode(),
                "media_type": "audio/wav",
                "language": "en",
            }
        )
        self.inference = {
            "status": "passed" if isinstance(result.get("text"), str) else "failed",
            "output_type": "transcription",
            "text_present": bool(result.get("text")),
            "output_valid": isinstance(result.get("text"), str),
            "latency_ms": result["inference_time_ms"],
            "input_sha256": hashlib.sha256(probe_input.encode()).hexdigest(),
        }
        return self.inference

    def invoke_modality(self, payload: dict[str, Any]) -> dict[str, Any]:
        from modelforge_runtime_worker.probe import ProbeFailure, deny_external_network, gpu_sample

        if self.model is None or self.processor is None or self.torch is None:
            raise ProbeFailure("MODEL_LOAD_FAILED", "speech model was not loaded")
        if payload.get("media_type") != "audio/wav":
            raise ProbeFailure("INVALID_INPUT", "only PCM WAV is supported")
        audio, duration = self._wav(str(payload.get("audio_base64", "")))
        language = str(payload.get("language", "auto"))
        started = time.perf_counter()
        preprocess_started = time.perf_counter()
        features = self.processor(audio, sampling_rate=16000, return_tensors="pt").input_features
        features = features.to(device="cuda", dtype=self.torch.float16)
        preprocess_ms = (time.perf_counter() - preprocess_started) * 1000
        generation: dict[str, Any] = {"task": "transcribe"}
        language_names = {"nl": "dutch", "en": "english", "fr": "french"}
        if language in language_names:
            generation["language"] = language_names[language]
        inference_started = time.perf_counter()
        with deny_external_network(), self.torch.inference_mode():
            token_ids = self.model.generate(features, **generation)
        self.torch.cuda.synchronize()
        inference_ms = (time.perf_counter() - inference_started) * 1000
        text = str(self.processor.batch_decode(token_ids, skip_special_tokens=True)[0]).strip()
        self.inference_latency_ms = inference_ms
        self.during = gpu_sample()
        return {
            "output_type": "transcription",
            "text": text,
            "language": language if language != "auto" else "und",
            "duration_seconds": duration,
            "segments": [],
            "inference_time_ms": inference_ms,
            "real_time_factor": inference_ms / 1000 / duration,
            "timings": {
                "preprocess_ms": preprocess_ms,
                "inference_ms": inference_ms,
                "serialization_ms": 0.0,
                "worker_total_ms": (time.perf_counter() - started) * 1000,
            },
        }


def adapter_for(name: str) -> RuntimeAdapter:
    from modelforge_runtime_worker.probe import ProbeFailure

    if name == "ollama":
        from modelforge_runtime_worker.ollama_assistant import OllamaAssistantAdapter

        return OllamaAssistantAdapter()

    if name == "sentence_transformers":
        return SentenceTransformersAdapter()
    if name == "qwen3_reranker":
        return QwenRerankerAdapter()
    if name == "transformers_trocr":
        return TrOCRAdapter()
    if name == "transformers_siglip2":
        return Siglip2Adapter()
    if name == "transformers_whisper":
        return WhisperAdapter()
    raise ProbeFailure("RUNTIME_INCOMPATIBLE", f"runtime adapter is not executable: {name}")
