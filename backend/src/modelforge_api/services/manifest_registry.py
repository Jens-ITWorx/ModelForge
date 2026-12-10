from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

import yaml  # type: ignore[import-untyped]

from modelforge_api.domain.contracts import (
    BenchmarkSuiteManifest,
    CandidateRegistryManifest,
    CapabilityContractManifest,
    PolicyDefaults,
    ProjectManifest,
)
from modelforge_api.domain.ollama_estate import SharedOllamaManifest
from modelforge_api.settings import get_settings

PROJECT_ROOT = Path(__file__).resolve().parents[4]


class ManifestRegistry:
    """Validated, read-only M0 registry backed by version-controlled manifests.

    Parsed manifests are memoised for the lifetime of the instance. They are read-only
    configuration mounted into the container and cannot change without restarting the process, so
    re-reading them per call bought nothing and cost a great deal: one readiness probe used to
    perform 77 YAML reads across 14 files — one file ten times — and take 528 ms. That was the whole
    of the 638 ms p50 M16 measured on /api/v1/health/ready under load, which is a real operational
    risk for an orchestrator with a tight probe timeout.

    The cache is per-instance rather than global so a test pointing at a temporary directory still
    gets what is on disk when it builds its own registry.
    """

    def __init__(self, config_root: Path | None = None) -> None:
        self.config_root = config_root or get_settings().config_root
        self._cache: dict[str, Any] = {}

    def _memoised(self, key: str, produce: Callable[[], Any]) -> Any:
        if key not in self._cache:
            self._cache[key] = produce()
        return self._cache[key]

    @staticmethod
    def _read_yaml(path: Path) -> dict[str, Any]:
        with path.open("r", encoding="utf-8") as handle:
            payload = yaml.safe_load(handle)
        if not isinstance(payload, dict):
            raise TypeError(f"manifest must be an object: {path}")
        return payload

    def capabilities(self) -> list[CapabilityContractManifest]:
        return cast(
            "list[CapabilityContractManifest]", self._memoised("capabilities", self._capabilities)
        )

    def _capabilities(self) -> list[CapabilityContractManifest]:
        manifests = [
            CapabilityContractManifest.model_validate(self._read_yaml(path))
            for path in sorted((self.config_root / "capabilities").glob("*.yaml"))
        ]
        identities = [(item.capability, item.version) for item in manifests]
        if len(identities) != len(set(identities)):
            raise ValueError("duplicate capability contract identity")
        return manifests

    def projects(self) -> list[ProjectManifest]:
        return cast("list[ProjectManifest]", self._memoised("projects", self._projects))

    def _projects(self) -> list[ProjectManifest]:
        manifests = [
            ProjectManifest.model_validate(self._read_yaml(path))
            for path in sorted((self.config_root / "projects").glob("*.yaml"))
        ]
        project_ids = [item.project.id for item in manifests]
        if len(project_ids) != len(set(project_ids)):
            raise ValueError("duplicate project manifest identity")

        capabilities = self.capabilities()
        by_identity = {(item.capability, item.version): item for item in capabilities}
        capability_versions = set(by_identity)
        for project in manifests:
            for key, binding in project.bindings.items():
                if (key, binding.contract_version) not in capability_versions:
                    raise ValueError(
                        f"{project.project.id} binds missing capability contract {key}@{binding.contract_version}"
                    )
                contract = by_identity[key, binding.contract_version]
                if (
                    contract.upgrade_class.value == "requires_reindex"
                    and binding.migration_support != "reindex"
                ):
                    raise ValueError(
                        f"{project.project.id}/{key} must declare reindex migration support"
                    )
        return manifests

    def shared_ollama(self) -> SharedOllamaManifest:
        return cast("SharedOllamaManifest", self._memoised("shared_ollama", self._shared_ollama))

    def _shared_ollama(self) -> SharedOllamaManifest:
        # Optional: an installation without directly-used Ollama models declares nothing.
        path = self.config_root / "estate" / "shared-ollama.yaml"
        if not path.is_file():
            return SharedOllamaManifest()
        manifest = SharedOllamaManifest.model_validate(self._read_yaml(path))
        names = [item.name for item in manifest.models]
        if len(names) != len(set(names)):
            raise ValueError("duplicate shared Ollama model declaration")
        return manifest

    def candidates(self) -> CandidateRegistryManifest:
        return cast("CandidateRegistryManifest", self._memoised("candidates", self._candidates))

    def _candidates(self) -> CandidateRegistryManifest:
        path = self.config_root / "models" / "initial-candidates.yaml"
        return CandidateRegistryManifest.model_validate(self._read_yaml(path))

    def benchmarks(self) -> list[BenchmarkSuiteManifest]:
        return cast("list[BenchmarkSuiteManifest]", self._memoised("benchmarks", self._benchmarks))

    def _benchmarks(self) -> list[BenchmarkSuiteManifest]:
        return [
            BenchmarkSuiteManifest.model_validate(self._read_yaml(path))
            for path in sorted((self.config_root / "benchmarks").glob("*.yaml"))
        ]

    def policies(self) -> PolicyDefaults:
        return cast("PolicyDefaults", self._memoised("policies", self._policies))

    def _policies(self) -> PolicyDefaults:
        return PolicyDefaults.model_validate(
            self._read_yaml(self.config_root / "policies" / "defaults.yaml")
        )


@lru_cache
def get_manifest_registry() -> ManifestRegistry:
    return ManifestRegistry()
