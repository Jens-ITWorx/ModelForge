"""OpenAI-format chat request and response models for /v1/chat/completions.

These models are the authoritative request validator; the contract manifest
``input_schema`` is metadata only.
"""

from __future__ import annotations

import base64
import json
import math
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import Field, model_validator

from modelforge_api.domain.serving import ServingModel

if TYPE_CHECKING:
    from modelforge_api.services.chat_capabilities import ChatCapability

MAX_INPUT_BYTES = 65536
# Tokens kept free next to input and max_tokens; the runtime worker uses the same margin.
CHAT_CONTEXT_MARGIN_TOKENS = 512
_TOOL_NAME = r"^[A-Za-z0-9_-]{1,64}$"


class ChatToolFunction(ServingModel):
    name: str = Field(pattern=_TOOL_NAME)
    description: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)


class ChatTool(ServingModel):
    type: Literal["function"]
    function: ChatToolFunction


class ChatNamedToolChoiceFunction(ServingModel):
    name: str = Field(pattern=_TOOL_NAME)


class ChatNamedToolChoice(ServingModel):
    type: Literal["function"]
    function: ChatNamedToolChoiceFunction


class ChatToolCallFunction(ServingModel):
    name: str
    arguments: str


class ChatToolCall(ServingModel):
    id: str
    type: Literal["function"]
    function: ChatToolCallFunction


class VisionImage(ServingModel):
    url: str = Field(max_length=8388608)
    detail: Literal["auto", "low", "high"] = "auto"


class VisionPart(ServingModel):
    type: Literal["image_url"]
    image_url: VisionImage


class PromptPart(ServingModel):
    type: Literal["text"]
    text: str = Field(min_length=1, max_length=2048)


class ChatMessage(ServingModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[VisionPart | PromptPart] | None = None
    tool_calls: list[ChatToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None

    @model_validator(mode="after")
    def _check_role_rules(self) -> ChatMessage:
        if self.role == "tool":
            if not self.tool_call_id:
                raise ValueError("tool message requires tool_call_id")
            if self.content is None:
                raise ValueError("tool message requires string content")
        elif self.role == "assistant":
            if self.content is None and not self.tool_calls:
                raise ValueError("assistant message requires content or tool_calls")
        elif not self.content:
            raise ValueError(f"{self.role} message requires non-empty string content")
        if self.role != "assistant" and self.tool_calls:
            raise ValueError("tool_calls are only allowed on assistant messages")
        if self.role != "tool" and self.tool_call_id is not None:
            raise ValueError("tool_call_id is only allowed on tool messages")
        return self


class ChatResponseFormat(ServingModel):
    type: Literal["text", "json_object"]


class ChatCompletionRequest(ServingModel):
    model: str = Field(min_length=1, max_length=128)
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1)
    stop: str | list[Annotated[str, Field(min_length=1)]] | None = None
    response_format: ChatResponseFormat | None = None
    tools: list[ChatTool] | None = Field(default=None, min_length=1)
    tool_choice: Literal["auto", "none", "required"] | ChatNamedToolChoice | None = None

    @model_validator(mode="after")
    def _check_conversation(self) -> ChatCompletionRequest:
        vision = self.model == "assistant.vision@1"
        for message in self.messages:
            if isinstance(message.content, list) != vision:
                raise ValueError("multipart input requires assistant.vision@1")
            if isinstance(message.content, list):
                images = [p.image_url.url for p in message.content if isinstance(p, VisionPart)]
                if (
                    len(self.messages) != 1
                    or message.role != "user"
                    or len(message.content) != 2
                    or len(images) != 1
                    or self.stream
                    or self.tools
                    or self.tool_choice
                    or self.response_format
                ):
                    raise ValueError("one prompt and one inline screenshot required")
                header, _, data = images[0].partition(",")
                if header not in {"data:image/png;base64", "data:image/jpeg;base64"}:
                    raise ValueError("only inline PNG or JPEG permitted")
                raw = base64.b64decode(data, validate=True)
                if not raw.startswith(
                    bytes.fromhex("89504e470d0a1a0a" if "png" in header else "ffd8ff")
                ):
                    raise ValueError("invalid image header")
        if not any(message.role == "user" for message in self.messages):
            raise ValueError("at least one user message is required")
        if isinstance(self.stop, list) and len(self.stop) > 4:
            raise ValueError("stop accepts at most 4 sequences")
        return self

    def input_bytes(self) -> int:
        total = 0
        for message in self.messages:
            if isinstance(message.content, list):
                total += len(message.model_dump_json().encode())
            else:
                total += len((message.content or "").encode("utf-8"))
            for call in message.tool_calls or []:
                total += len(call.function.name.encode("utf-8"))
                total += len(call.function.arguments.encode("utf-8"))
        for tool in self.tools or []:
            total += len(tool.model_dump_json().encode("utf-8"))
        return total

    def validate_for(self, capability: ChatCapability) -> None:
        # Local import: the domain layer must not import services at module load.
        from modelforge_api.services.serving import ServingError

        if self.model != capability.qualified:
            raise ServingError(
                422,
                "UNSUPPORTED_FIELD",
                "model does not match the selected capability",
                {"field": "model"},
            )
        if (self.tools is not None or self.tool_choice not in (None, "none")) and (
            not capability.tools
        ):
            raise ServingError(
                422,
                "TOOLS_NOT_SUPPORTED",
                f"{capability.qualified} does not support tools",
                {"field": "tools"},
            )
        if self.tool_choice not in (None, "none", "auto") and self.tools is None:
            raise ServingError(
                422,
                "UNSUPPORTED_FIELD",
                "tool_choice requires tools",
                {"field": "tool_choice"},
            )
        if isinstance(self.tool_choice, ChatNamedToolChoice) and self.tools is not None:
            names = {tool.function.name for tool in self.tools}
            if self.tool_choice.function.name not in names:
                raise ServingError(
                    422,
                    "UNSUPPORTED_FIELD",
                    "tool_choice names a tool that is not in tools",
                    {"field": "tool_choice"},
                )
        if self.stream and not capability.streaming:
            raise ServingError(
                422,
                "UNSUPPORTED_FIELD",
                f"{capability.qualified} does not support streaming",
                {"field": "stream"},
            )
        if self.max_tokens is not None and self.max_tokens > capability.max_output_tokens:
            raise ServingError(
                422,
                "UNSUPPORTED_FIELD",
                "max_tokens exceeds the capability limit",
                {"field": "max_tokens", "maximum": capability.max_output_tokens},
            )
        limit = 8388608 if capability.key == "assistant.vision" else MAX_INPUT_BYTES
        if self.input_bytes() > limit:
            raise ServingError(
                413,
                "INPUT_TOO_LONG",
                "input does not fit the context budget",
                {"maximum_bytes": limit},
            )


def estimated_input_tokens(messages: list[dict[str, Any]], tools: Any) -> int:
    """Conservative token estimate: two UTF-8 bytes per token, rounded up.

    The runtime worker's `_estimated_input_tokens` (ollama_assistant.py) over the same chat
    payload, byte for byte: message contents, tool-call arguments and the compact tools JSON.
    The gateway refuses with it before any GPU work; the worker keeps it as its backstop.
    """

    size = 0
    for item in messages:
        if isinstance(item.get("content"), list):
            size += 8192 + sum(
                len(p["text"].encode()) for p in item["content"] if p["type"] == "text"
            )
        if isinstance(item.get("content"), str):
            size += len(item["content"].encode())
        for call in item.get("tool_calls") or []:
            arguments = call.get("function", {}).get("arguments")
            if isinstance(arguments, str):
                size += len(arguments.encode())
    if tools:
        size += len(json.dumps(tools, separators=(",", ":")).encode())
    return math.ceil(size / 2)


class ChatUsage(ServingModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatResponseMessage(ServingModel):
    role: Literal["assistant"] = "assistant"
    content: str | None = None
    tool_calls: list[ChatToolCall] | None = None


class ChatCompletionChoice(ServingModel):
    index: int
    message: ChatResponseMessage
    finish_reason: Literal["stop", "length", "tool_calls"]


class ChatCompletion(ServingModel):
    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int
    model: str
    choices: list[ChatCompletionChoice]
    usage: ChatUsage


class ChatDeltaToolCallFunction(ServingModel):
    name: str | None = None
    arguments: str | None = None


class ChatDeltaToolCall(ServingModel):
    index: int
    id: str | None = None
    type: Literal["function"] | None = None
    function: ChatDeltaToolCallFunction | None = None


class ChatDelta(ServingModel):
    role: Literal["assistant"] | None = None
    content: str | None = None
    tool_calls: list[ChatDeltaToolCall] | None = None


class ChatCompletionChunkChoice(ServingModel):
    index: int
    delta: ChatDelta
    finish_reason: Literal["stop", "length", "tool_calls"] | None = None


class ChatCompletionChunk(ServingModel):
    id: str
    object: Literal["chat.completion.chunk"] = "chat.completion.chunk"
    created: int
    model: str
    choices: list[ChatCompletionChunkChoice]
    usage: ChatUsage | None = None


class ModelCard(ServingModel):
    id: str
    object: Literal["model"] = "model"
    owned_by: Literal["modelforge"] = "modelforge"


class ModelList(ServingModel):
    object: Literal["list"] = "list"
    data: list[ModelCard]
