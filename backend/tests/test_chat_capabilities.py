from __future__ import annotations

from modelforge_api.services.chat_capabilities import (
    chat_capabilities,
    chat_capability,
    is_chat_capability,
)
from modelforge_api.services.manifest_registry import ManifestRegistry


def test_catalog_contains_the_five_chat_capabilities() -> None:
    catalog = chat_capabilities(ManifestRegistry())
    assert set(catalog) == {
        "assistant.fast@1",
        "assistant.general@2",
        "assistant.creative@1",
        "assistant.code@1",
        "assistant.vision@1",
    }


def test_catalog_excludes_planned_general_v1_and_ops() -> None:
    catalog = chat_capabilities(ManifestRegistry())
    assert "assistant.general@1" not in catalog
    assert "assistant.ops@1" not in catalog


def test_tools_follow_the_contract() -> None:
    catalog = chat_capabilities(ManifestRegistry())
    assert catalog["assistant.creative@1"].tools is False
    assert all(
        catalog[k].tools for k in ("assistant.fast@1", "assistant.general@2", "assistant.code@1")
    )


def test_creative_is_restricted_to_privatemuse() -> None:
    catalog = chat_capabilities(ManifestRegistry())
    assert catalog["assistant.creative@1"].allowed_projects == frozenset({"privatemuse"})
    assert catalog["assistant.fast@1"].allowed_projects is None


def test_general_v1_contract_is_unchanged() -> None:
    manifest = next(
        m
        for m in ManifestRegistry().capabilities()
        if (m.capability, m.version) == ("assistant.general", 1)
    )
    assert manifest.estate.stability == "planned"
    assert "image" in manifest.modalities.input


def test_lookup_helpers() -> None:
    registry = ManifestRegistry()
    found = chat_capability(registry, "assistant.code@1")
    assert found is not None
    assert found.qualified == "assistant.code@1"
    assert found.streaming is True
    assert found.max_output_tokens == 4096
    assert chat_capability(registry, "assistant.ops@1") is None
    assert is_chat_capability("assistant.fast", registry)
    assert is_chat_capability("assistant.ops", registry)
    assert not is_chat_capability("embedding.text", registry)


def test_vision_restricted_and_non_streaming() -> None:
    route = chat_capabilities(ManifestRegistry())["assistant.vision@1"]
    assert route.allowed_projects == frozenset({"example-agent", "examplevision", "example-ops"})
    assert not route.tools and not route.streaming
