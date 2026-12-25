# ADR 0064: Local AI only through ModelForge

## Status

Accepted on 2026-12-15 by the owner. Supersedes the application-facing part of
[ADR 0061](0061-single-shared-ollama.md) and [ADR 0062](0062-ollama-default-model.md), which let
applications call the shared Ollama directly with a model name of their own. The runtime boundary of
those ADRs (one shared Ollama, digest-named aliases, fail-closed digest and version checks, the
default-model keeper) and the governed `assistant.ops@1` contract of
[ADR 0060](0060-governed-operations-assistant.md) stay as they are.

## Context

About ten applications on the host call the shared Ollama directly with a fixed model name, so
ModelForge could neither say which project uses which model nor replace a model without the project
changing. All registered models were `candidate` although two served daily.

## Decision

Owner decisions of 2026-12-15:

1. All local AI goes through ModelForge. An application no longer names a model; it names a
   capability.
2. Cloud AI stays outside ModelForge: no cloud provider, no cloud key, no cloud fallback.
3. The permanent integration is an OpenAI-format endpoint (`POST /v1/chat/completions`,
   `GET /v1/models`) where `model` is a capability key. A temporary Ollama-compatible bridge may let
   an application move first by changing its base URL and adding a credential; it has an end
   condition and is not part of this ADR's gateway work.
4. A few general AI tasks, shared by the applications that need them.

Chat capabilities and their initial models:

| Capability | Model | Tools |
| --- | --- | --- |
| `assistant.fast@1` | `qwen3.5:4b` | yes |
| `assistant.general@2` | `gemma4:12b` | yes |
| `assistant.creative@1` | the uncensored Gemma variant of the one project that uses it | no |
| `assistant.code@1` | `qwen2.5-coder:14b` | yes |

`assistant.general@2` is served by `gemma4:12b`, chosen by the owner after a side-by-side
measurement against `qwen3.5:9b`:
fewer errors that break a caller, about 100 against 60 tokens per second, about 2.5 GB more VRAM
(9.6 GB measured) and a 77 s cold load. `assistant.general@1` stays an immutable, planned contract
(it promises image input); the text and tool-call task is the new version 2.
`assistant.creative@1` may only be granted to the project `privatemuse`.

Rules of the gateway:

- Responses never name a concrete model. Provenance is in the headers `X-ModelForge-Request-Id`,
  `X-ModelForge-Deployment`, `X-ModelForge-Model-Revision` and `X-ModelForge-Artifact-Digest`.
- Only the documented request fields are accepted. Anything else, image content, or `tools` on a
  contract without tool calls is a 422 in the existing error shape.
- Contexts stay within ADR 0060's 4096-8192-token profiles. An input that does not fit is refused
  with `INPUT_TOO_LONG`, never truncated.
- `trust_remote_code=false`, `network_egress=false`, and the digest-alias identity check before and
  after every load and request (ADR 0061) apply to every chat model.
- Approval is automatic: an `llm` evaluation run of at least three cases per capability
  (`config/evaluation/chat/`, run with `scripts/chat_qualification_eval.py`) in which every case
  completes without error within its limit and each tool case returns a well-formed tool call. No
  human review of answer quality is part of the gate.
- The four chat models together need about 28 GB on a 16 GiB GPU, so they cannot all stay
  resident. The scheduler's existing budget decides; `gemma4:12b` is both the keeper's default model
  and `assistant.general@2`'s model, so it stays warm, and the others load on demand.

## Consequences

- ModelForge knows from its own records which project reaches which model, and can replace a model
  behind a capability without the project changing. A model change that alters behaviour is a
  `behavioral` upgrade the owner accepts per project.
- Applications that today use another model (for example `qwen3.5:9b`) get a behavioural change when
  they convert.
- A cold load of the general model takes about 77 s; streaming clients receive keep-alive comments
  meanwhile, non-streaming calls use the 180 s chat deadline.
- Closing the shared Ollama to everything except ModelForge is a later step; this ADR makes it
  possible, it does not do it.
