from __future__ import annotations

import pytest
from pydantic import ValidationError

from modelforge_api.domain.openai_chat import (
    ChatCompletion,
    ChatCompletionChunk,
    ChatCompletionRequest,
    ModelCard,
    ModelList,
)
from modelforge_api.services.chat_capabilities import chat_capabilities
from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.services.serving import ServingError

USER = {"role": "user", "content": "hallo"}
TOOL = {
    "type": "function",
    "function": {"name": "get_weather", "parameters": {"type": "object", "properties": {}}},
}


def _capability(qualified: str):  # type: ignore[no-untyped-def]
    return chat_capabilities(ManifestRegistry())[qualified]


def test_image_content_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ChatCompletionRequest(
            model="assistant.general@2",
            messages=[{"role": "user", "content": [{"type": "image_url"}]}],
        )


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ChatCompletionRequest(model="assistant.general@2", messages=[USER], logprobs=True)


def test_tool_message_needs_tool_call_id() -> None:
    with pytest.raises(ValidationError):
        ChatCompletionRequest(
            model="assistant.code@1", messages=[USER, {"role": "tool", "content": "{}"}]
        )


def test_assistant_message_needs_content_or_tool_calls() -> None:
    with pytest.raises(ValidationError):
        ChatCompletionRequest(
            model="assistant.code@1", messages=[USER, {"role": "assistant", "content": None}]
        )


def test_assistant_tool_calls_with_null_content_is_accepted() -> None:
    request = ChatCompletionRequest(
        model="assistant.code@1",
        messages=[
            USER,
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "{}"},
        ],
    )
    assert request.messages[1].content is None


def test_user_message_needs_nonempty_content_and_a_user_exists() -> None:
    with pytest.raises(ValidationError):
        ChatCompletionRequest(
            model="assistant.code@1", messages=[{"role": "user", "content": ""}]
        )
    with pytest.raises(ValidationError):
        ChatCompletionRequest(
            model="assistant.code@1", messages=[{"role": "system", "content": "x"}]
        )


def test_tool_name_pattern_is_enforced() -> None:
    bad = {"type": "function", "function": {"name": "bad name!", "parameters": {}}}
    with pytest.raises(ValidationError):
        ChatCompletionRequest(model="assistant.code@1", messages=[USER], tools=[bad])


def test_tools_refused_for_creative() -> None:
    request = ChatCompletionRequest(
        model="assistant.creative@1", messages=[USER], tools=[TOOL]
    )
    with pytest.raises(ServingError) as error:
        request.validate_for(_capability("assistant.creative@1"))
    assert error.value.status_code == 422 and error.value.code == "TOOLS_NOT_SUPPORTED"


def test_tools_accepted_for_code() -> None:
    request = ChatCompletionRequest(
        model="assistant.code@1", messages=[USER], tools=[TOOL], tool_choice="auto"
    )
    request.validate_for(_capability("assistant.code@1"))


def test_max_tokens_over_capability_cap_is_refused() -> None:
    capability = _capability("assistant.general@2")
    request = ChatCompletionRequest(
        model="assistant.general@2",
        messages=[USER],
        max_tokens=capability.max_output_tokens + 1,
    )
    with pytest.raises(ServingError) as error:
        request.validate_for(capability)
    assert error.value.status_code == 422 and error.value.code == "UNSUPPORTED_FIELD"


def test_model_must_match_capability() -> None:
    request = ChatCompletionRequest(model="assistant.code@1", messages=[USER])
    with pytest.raises(ServingError) as error:
        request.validate_for(_capability("assistant.general@2"))
    assert error.value.status_code == 422 and error.value.code == "UNSUPPORTED_FIELD"


def test_oversized_input_is_refused_not_truncated() -> None:
    request = ChatCompletionRequest(
        model="assistant.general@2",
        messages=[{"role": "user", "content": "x" * 32768}] * 3,
    )
    with pytest.raises(ServingError) as error:
        request.validate_for(_capability("assistant.general@2"))
    assert error.value.status_code == 413 and error.value.code == "INPUT_TOO_LONG"


def test_response_models_serialise() -> None:
    completion = ChatCompletion.model_validate(
        {
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "created": 1,
            "model": "assistant.general@2",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "hoi"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
    )
    assert completion.choices[0].message.content == "hoi"
    chunk = ChatCompletionChunk.model_validate(
        {
            "id": "chatcmpl-1",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "assistant.general@2",
            "choices": [{"index": 0, "delta": {"content": "h"}, "finish_reason": None}],
        }
    )
    assert chunk.choices[0].delta.content == "h"
    card = ModelCard(id="assistant.code@1", object="model", owned_by="modelforge")
    assert ModelList(object="list", data=[card]).data[0].id == "assistant.code@1"
