# Integrating an application with ModelForge

The contract an application depends on is a **capability**, never a model, a node, a file path or a
Hugging Face repository name. That is the whole design: what serves `rag.embedding@1` can be
replaced without the caller knowing, and the caller cannot accidentally couple to which model
answered.

## What your application needs to know

Three things, and nothing else:

```text
base URL          https://modelforge.example.internal:8000
credential        the bearer token issued for your service client
capability key    rag.embedding@1
```

If your integration needs a model name, a revision, a node hostname or an artifact path, something
has gone wrong — those are ModelForge's business, not yours.

For guided setup, use the [Projects workflow](operations/PROJECT_ONBOARDING.md). Official lightweight
[Python and TypeScript clients](../clients/README.md) ship in the release archive.

## Getting a credential

An administrator creates a service client scoped to your project and the capabilities you may call:

```bash
curl -s -X POST -H "X-ModelForge-Admin-Token: $KEY" -H "Content-Type: application/json" \
  -d '{"name":"examplerag-production",
       "allowed_capabilities":["rag.embedding@1"],
       "project_key":"examplerag",
       "integration_environment":"production",
       "purpose":"ExampleRAG production embedding"}' \
  http://127.0.0.1:8000/api/v1/admin/service-clients
```

The credential is returned **once**. Only a SHA-256 hash is stored, with a short prefix for
identification, so it cannot be read back — rotate if you lose it.

`integration_environment` is one of `production`, `shadow`, `evaluation` or `lab`.

## Calling a capability

```http
POST /api/v1/capabilities/rag.embedding@1/invoke
Authorization: Bearer mf_...
Content-Type: application/json

{"input": ["first text", "second text"]}
```

A successful response carries the result and an `execution` block describing what actually happened
— queue time, inference time, whether the deployment was already warm. Use it for your own
observability; do not branch on it.

## Chat (OpenAI format)

Chat capabilities are served through the OpenAI-format API, so any OpenAI client library works by
changing its base URL and key. The `model` field is a **capability key**, never a model name.

```text
base URL          https://<modelforge-host>/v1       (OpenAI clients append /chat/completions, /models)
credential        Authorization: Bearer <project key>
model             assistant.fast@1 | assistant.general@2 | assistant.creative@1 | assistant.code@1
```

The base URL includes `/v1`: OpenAI SDKs do not add it themselves.

```python
import os

from openai import OpenAI

client = OpenAI(base_url="https://<modelforge-host>/v1", api_key=os.environ["MODELFORGE_PROJECT_KEY"])
answer = client.chat.completions.create(
    model="assistant.general@2", messages=[{"role": "user", "content": "Hallo"}], timeout=180
)
```

| Capability | Use | Tools |
| --- | --- | --- |
| `assistant.fast@1` | short, latency-sensitive answers | yes |
| `assistant.general@2` | questions, writing, summaries, JSON | yes |
| `assistant.creative@1` | creative writing; granted to one project only | no |
| `assistant.code@1` | code and scripts | yes |

`GET /v1/models` lists the capabilities your key may call.

```bash
curl -s https://<modelforge-host>/v1/chat/completions \
  -H "Authorization: Bearer $MODELFORGE_PROJECT_KEY" -H "Content-Type: application/json" \
  -d '{"model":"assistant.general@2","messages":[{"role":"user","content":"Hallo"}]}'
```

Supported request fields: `model`, `messages` (roles `system`, `user`, `assistant`, `tool`; text
only), `stream`, `temperature`, `top_p`, `max_tokens` (default 1024, maximum 4096), `stop`,
`response_format` (`text` or `json_object`), `tools` and `tool_choice`. Anything else, image content,
or `tools` on `assistant.creative@1` is refused with 422; nothing is silently dropped.

**Context budget.** Before any GPU work the gateway estimates the input at one token per two UTF-8
bytes of message text, tool-call arguments and the `tools` JSON, rounded up. When that estimate plus
`max_tokens` plus a 512-token margin exceeds the deployment's context length, the request is
refused with 413 `INPUT_TOO_LONG`; it is never truncated. The runtime worker repeats the same check
and also refuses when the model's own prompt count shows the input did not fit. Lowering
`max_tokens` leaves more room for input.

**Streaming.** With `"stream": true` the response is server-sent events in OpenAI's format, ending
with `data: [DONE]`. While a model is loading from disk (up to about 80 s cold) the stream carries
`: keep-alive` comment lines every 15 s until the first token; ignore them (OpenAI clients do).
Closing the connection cancels generation. An error after streaming began arrives as a final
`data: {"error": {...}}` frame instead of a status code. Without streaming the call waits up to 180 s.

**Tools.** Pass `tools` in OpenAI format. A tool call comes back in
`choices[0].message.tool_calls`, each with an `id` and `function.arguments` as a JSON **string**.
Send the result back as a `tool` message whose `tool_call_id` is that `id`. Ids are unique per
answer (`call_<8 hex>_<n>`), so they do not repeat across turns of one conversation.

**Provenance.** The body never names a model. Which deployment answered is in the headers
`X-ModelForge-Request-Id`, `X-ModelForge-Deployment`, `X-ModelForge-Model-Revision` and
`X-ModelForge-Artifact-Digest`; log them, do not branch on them. `X-ModelForge-Cold-Load` is `true`
when the request waited for the model to load from disk and `false` when it was already loaded. A
streamed response carries it too: the load decision is made before the first frame (keep-alives
only start during a load), so it is known when the headers are sent; should it ever not be, the
header is left out rather than guessed.

| Status | Code | Meaning |
| --- | --- | --- |
| 401 | `CAPABILITY_NOT_AUTHORIZED` | key missing, invalid, not project-bound, or not scoped to this capability (a disabled client gets 403) |
| 404 | `CAPABILITY_NOT_FOUND` | `model` is not a chat capability |
| 413 | `INPUT_TOO_LONG` | the input does not fit the context budget (it is never truncated), or the body exceeds 64 KiB |
| 422 | validation | unsupported field, image content, or tools on a contract without them |
| 502 | `MODEL_OUTPUT_REJECTED`, `STREAM_DELIVERY_FAILED` | the answer was rejected, or could not be delivered |
| 503 | capability unavailable | no node or capacity right now; retry with backoff |
| 504 | `GENERATION_TIMEOUT` | generation did not finish in time |

Errors use the same `code`, `message` and `correlation_id` shape as above.

**Qualification.** A chat capability is approved automatically from one `llm` evaluation run: at
least three cases, every case completing without error within its limit, and a well-formed tool
call where a case expects one. `config/evaluation/chat/` holds the cases per capability and
`scripts/chat_qualification_eval.py` runs them and records the run in the shape the production
approval checks. Steps for an operator:

1. Register the model as a deployment candidate, run its runtime probe and create the capability
   deployment (the usual lifecycle). Note the deployment id and the candidate's probe id.
2. Give a project-bound credential access to the capability (`assistant.creative@1` only to
   `privatemuse`), and set the environment variables `MODELFORGE_PROJECT_KEY` (that key) and
   `MODELFORGE_OPERATOR_TOKEN` (an operator token that may record evaluation data). Nothing secret
   goes on the command line.
3. Check without changing anything, then run for real:

   ```bash
   python scripts/chat_qualification_eval.py --base-url https://<modelforge-host> \
     --capability assistant.general@2 --cases config/evaluation/chat/assistant.general.v2.json \
     --deployment-id <deployment id> --probe-id <probe id> --source-commit <commit>
   # add --execute to send the cases and record the run; --emit-suite prints the suite only
   ```

   With `--execute` the script registers the suite derived from the case file (one suite case per
   case `id`; its revision is `cases-` plus the first 12 hex of the case file's SHA-256, so the
   same file registers again idempotently and an edited file becomes a new revision under the same
   suite key), sends each case once through
   `/v1/chat/completions`, samples GPU telemetry meanwhile, and records one evaluation run with
   `task_success`, `latency_ms`, the larger of the probe's and the sampled `peak_vram_bytes`, and the
   probe's environment fingerprint. Exit code 0 means every case passed, 1 a case or threshold
   failed, 2 the run was refused before anything was sent, 3 an unexpected error (the outcome is
   unknown; check the evaluation runs before retrying). The JSON result holds identifiers, codes and
   output digests only.
4. Put the printed `evaluation_run_id` in the production approval's
   `deployment_config={"evaluation_run_id": "<id>"}`, as for `assistant.ops` (see
   [APPOPS_ASSISTANT.md](operations/APPOPS_ASSISTANT.md)), set the approval's `capability` and
   `contract_version` to the contract you qualified (`"capability": "assistant.general",
   "contract_version": 2` for `assistant.general@2`; the default `contract_version` 1 targets
   `assistant.general@1`, a different contract), and promote with that approval.

## Errors your integration must handle

| Status | Code | Meaning | What to do |
| --- | --- | --- | --- |
| 401 | `CAPABILITY_NOT_AUTHORIZED` | Missing, invalid, revoked, expired or out-of-scope credential | Do not retry; get a valid credential |
| 429 | rate limited | Your client's requests-per-minute or concurrency was exceeded | Back off |
| 503 | `NO_ELIGIBLE_NODE` | No online node can serve this capability | Retry with backoff; this is usually transient |
| 503 | `CAPACITY_CONSTRAINED` | A node exists but has no headroom | Retry with backoff; **this is a correct refusal, not an outage** |
| 422 | validation | Your request body does not match the contract | Fix the request |

Every error response is exactly `code`, `message` and `correlation_id`. Log the correlation id — it
is how an operator finds your request in the control-plane logs.

## Scope is exact

- `rag.embedding@1` does not grant `rag.embedding@2`;
- a Vision client cannot reach ASR, and an ASR client cannot reach Vision;
- case changes, appended whitespace, a second capability in the same string and zero-width
  characters do not widen a scope;
- a project-bound client cannot serve another project's binding;
- a deprecated binding stops serving immediately.

## Contract versions and migration

A capability contract version fixes the input and output schema. A change that keeps them compatible
happens behind the same version. A change that does not gets a new version, and your application
moves when it is ready.

The case that needs your attention is `REQUIRES_REINDEX`: the embedding space changed, so vectors
produced by the old deployment are not comparable with the new one. ModelForge will not swap an
alias underneath data that has not been reindexed, and your project binding has to declare that it
supports reindex migration before such a contract can be bound. See
[MIGRATION_RECOVERY.md](architecture/MIGRATION_RECOVERY.md).

## Batching and limits

| Limit | Default | Setting |
| --- | --- | --- |
| Inputs per invocation | 8 | `MODELFORGE_GATEWAY_MAX_BATCH_SIZE` |
| Characters per input | 8192 | `MODELFORGE_GATEWAY_MAX_INPUT_CHARACTERS` |
| Request body | 64 KiB | `MODELFORGE_GATEWAY_MAX_PAYLOAD_BYTES` |
| Total request time | 45 s | `MODELFORGE_GATEWAY_REQUEST_TIMEOUT_SECONDS` |
| Queue wait before rejection | 30 s | `MODELFORGE_GATEWAY_QUEUE_TIMEOUT_SECONDS` |

## Idempotency

Supply an idempotency key when a retry must not produce a second execution. Keys are unique in the
database rather than in a queue, so a retry storm converges on one row regardless of which component
retried — 24 concurrent requests on one key produce exactly one.

## What ModelForge will never do to your application

- serve a model you did not approve through the lifecycle;
- swap an embedding space underneath you without a reindex;
- fall back to a different artifact source when the recorded one is unavailable;
- return an answer built on telemetry it knows is stale.

Each of those is a refusal with a name instead.
