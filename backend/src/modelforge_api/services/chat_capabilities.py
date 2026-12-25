"""Chat capability catalog derived from the capability contract manifests."""

from __future__ import annotations

from dataclasses import dataclass

from modelforge_api.services.manifest_registry import ManifestRegistry

_CHAT_STABILITY = {"stable", "experimental"}
_RESTRICTED_CAPABILITIES = {"assistant.creative", "assistant.vision"}
_BOUNDED_CAPABILITY = "assistant.ops"
_DEFAULT_MAX_OUTPUT_TOKENS = 1024


@dataclass(frozen=True)
class ChatCapability:
    key: str
    version: int
    tools: bool
    streaming: bool
    max_output_tokens: int
    allowed_projects: frozenset[str] | None

    @property
    def qualified(self) -> str:
        return f"{self.key}@{self.version}"


def _is_assistant(manifest_category: str, stability: str) -> bool:
    return manifest_category == "ASSISTANTS" and stability in _CHAT_STABILITY


def _max_output_tokens(input_schema: dict[str, object]) -> int:
    properties = input_schema.get("properties")
    if isinstance(properties, dict):
        for name in ("max_tokens", "max_output_tokens"):
            spec = properties.get(name)
            if isinstance(spec, dict) and isinstance(spec.get("maximum"), int):
                return int(spec["maximum"])
    return _DEFAULT_MAX_OUTPUT_TOKENS


def chat_capabilities(registry: ManifestRegistry) -> dict[str, ChatCapability]:
    catalog: dict[str, ChatCapability] = {}
    for manifest in registry.capabilities():
        if manifest.capability == _BOUNDED_CAPABILITY:
            continue
        if not _is_assistant(str(manifest.estate.category), str(manifest.estate.stability)):
            continue
        restricted = manifest.capability in _RESTRICTED_CAPABILITIES
        capability = ChatCapability(
            key=manifest.capability,
            version=manifest.version,
            tools="tool_call" in manifest.modalities.output,
            streaming=manifest.streaming,
            max_output_tokens=_max_output_tokens(manifest.input_schema),
            allowed_projects=frozenset(manifest.estate.consumers) if restricted else None,
        )
        catalog[capability.qualified] = capability
    return catalog


def chat_capability(registry: ManifestRegistry, qualified: str) -> ChatCapability | None:
    return chat_capabilities(registry).get(qualified)


def is_chat_capability(key: str, registry: ManifestRegistry) -> bool:
    """True for an unqualified key served by the chat path (assistant.ops included)."""
    return any(
        manifest.capability == key
        and _is_assistant(str(manifest.estate.category), str(manifest.estate.stability))
        for manifest in registry.capabilities()
    )
