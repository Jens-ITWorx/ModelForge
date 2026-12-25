import pytest

from modelforge_runtime_worker.ollama_assistant import _validated_chat_payload
from modelforge_runtime_worker.probe import ProbeFailure

URL = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAA"
    "EUlEQVR4nGNgGAWjYBQwQAEAAxAAAXyL/2UAAAAASUVORK5CYII="
)


def parts(url: str) -> list[dict[str, object]]:
    return [
        {"type": "text", "text": "Which colour?"},
        {"type": "image_url", "image_url": {"url": url}},
    ]


def test_vision_conversion() -> None:
    def convert(url: str) -> object:
        return _validated_chat_payload(
            dict(kind="chat", messages=[dict(role="user", content=parts(url))], max_tokens=20), 8192
        )

    assert convert(URL) == (
        [{"role": "user", "content": "Which colour?", "images": [URL.split(",")[1]]}],
        20,
    )
    for url in [
        "https://example.org/a.png",
        "data:image/png;base64,iVBORw0KGgo=",
        URL.replace("png", "jpeg"),
    ]:
        with pytest.raises(ProbeFailure):
            convert(url)
