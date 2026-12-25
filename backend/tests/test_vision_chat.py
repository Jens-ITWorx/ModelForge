import pytest
from pydantic import ValidationError

from modelforge_api.domain.openai_chat import ChatCompletionRequest

URL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAEUlEQVR4nGNgGAWjYBQwQAEAAxAAAXyL/2UAAAAASUVORK5CYII="


def parts(url: str) -> list[dict[str, object]]:
    return [
        {"type": "text", "text": "Which colour?"},
        {"type": "image_url", "image_url": {"url": url}},
    ]


def test_inline_vision_only() -> None:
    def request(
        url: str, model: str = "assistant.vision@1", stream: bool = False
    ) -> ChatCompletionRequest:
        return ChatCompletionRequest.model_validate(
            {
                "model": model,
                "messages": [{"role": "user", "content": parts(url)}],
                "stream": stream,
            }
        )

    assert request(URL).input_bytes() > len(URL)
    for url in [
        "https://example.org/a.png",
        "file:///a",
        "data:image/png;base64,abc!",
        "data:image/png;base64,QQ==",
    ]:
        with pytest.raises(ValidationError):
            request(url)
    with pytest.raises(ValidationError):
        request(URL, "assistant.general@2")
    with pytest.raises(ValidationError):
        request(URL, stream=True)
