from __future__ import annotations

import pytest
from pydantic import ValidationError

from modelforge_api.api.authorization import (
    AccessBoundary,
    access_boundary_for_request,
    required_capability_for_request,
)
from modelforge_api.domain.serving import AssistantInvokeRequest


def test_assistant_scope_uses_machine_boundary() -> None:
    for method, suffix in (("GET", "check"), ("POST", "invoke")):
        path = f"/api/v1/capabilities/assistant.ops@1/{suffix}"
        assert access_boundary_for_request(method, path) == AccessBoundary.CAPABILITY_CLIENT
        assert required_capability_for_request(method, path) == "assistant.ops@1"


def test_assistant_contract_is_bounded_text_only() -> None:
    request = AssistantInvokeRequest(
        messages=[{"role": "user", "content": "Controleer de status."}],
        max_output_tokens=768,
        temperature=0,
    )
    assert request.messages[0].content == "Controleer de status."
    for extra in ("model", "stream", "tools", "response_schema", "origin"):
        with pytest.raises(ValidationError):
            AssistantInvokeRequest(messages=[{"role": "user", "content": "vraag"}], **{extra: True})


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [{"role": "tool", "content": "x"}],
        [{"role": "user", "content": " "}],
        [{"role": "user", "content": "x" * 8193}],
        [{"role": "user", "content": "Ã©" * 8192}] * 3,
    ],
)
def test_assistant_contract_rejects_invalid_messages(messages: list[dict[str, str]]) -> None:
    with pytest.raises(ValidationError):
        AssistantInvokeRequest(messages=messages)


@pytest.mark.parametrize("value", [0, 1025, True])
def test_assistant_output_tokens_are_strictly_bounded(value: int) -> None:
    with pytest.raises(ValidationError):
        AssistantInvokeRequest(
            messages=[{"role": "user", "content": "vraag"}], max_output_tokens=value
        )
