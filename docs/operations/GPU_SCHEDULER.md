# GPU Scheduler Design

## M6 reindex QoS

The database claim order remains production, interactive, background, benchmark. ExampleRAG shadow
jobs are stamped `background` from their scoped identity. External Ollama/Tdarr VRAM remains
observed capacity pressure. The one exception is the host's default model in the shared Ollama,
which the runtime worker keeps loaded while the GPU and host RAM have room and unloads when other work
needs the GPU memory, an external creative allocation is waiting or the host's available memory drops below 8 GiB ([ADR 0062](../architecture/adr/0062-ollama-default-model.md)); ModelForge manages no other
external model or process.

## M10 operational objective

Admit capability requests on one finite GPU without letting ModelForge or experimental work disrupt
production or unmanaged workloads.

## Priority classes

1. production
2. interactive
3. background
4. benchmark
5. maintenance

Priority is not identical to preemption support. Some runtimes/jobs cannot be safely interrupted and must be drained instead.

## Residency policies

- `always_warm`
- `keep_warm` with TTL
- `load_on_demand`
- `exclusive` and `lab_only` remain future policy values, not M5 serving choices.

Consumer tools request a versioned capability through the gateway. Multiple authorised clients
that resolve to the same deployment share its resident model. The first cold request creates a
load job in the same transaction as the residency transition. Other admitted requests wait for
that job. A failed native load leaves the failure attached to its own job. A subsequent admitted
request can create a fresh load attempt under a new residency generation.

Use the gateway's `execution.cold`, `execution.load_count` and `execution.timings` fields to
compare cold load with warm reuse. For embeddings, check `embedding_space_id` against the
consumer's configured index before writing vectors. On GPU Node, two ExampleRAG requests on
2 December 2026 returned 1,024-dimensional vectors in the same space. The cold request
took 13.41 seconds end to end. The next request took 0.71 seconds and reported the same
load count.

### ExampleRAG batch and residency measurements — 2026-12-04

Four synthetic documents sent separately through the GPU Node gateway took 4.55
seconds in total with a resident model. Sending the same documents in one
request took 0.75 seconds. The minimum cosine similarity was 0.999826. Eight
documents in one request took 0.62 seconds and returned eight valid vectors.
The gateway returned HTTP 422 when the request exceeded the versioned limit
of eight inputs. Use batches of up to eight documents for indexing and send
interactive queries immediately.

The candidate ExampleRAG adapter (`a8ba17c`) capped older profiles and submitted
17 documents in three requests of eight, eight and one. The live gateway
returned all 17 embeddings in space `326075d3-c75f-402e-b1b4-4d243c6a9ca2`.
The requests were `27154d73-0810-4a0a-a9ab-372925a91ce4`,
`461cb14f-683f-4567-af97-60c9d45ce9e1` and
`799b2ec2-7645-45fc-a9b3-606a5acfa7da`. The candidate ran in a separate
process using the existing shadow reindex identity. Its regular ExampleRAG
deployment is pending.

The ExampleRAG telemetry available before this probe comprised 11 completed
requests on the shadow reindex identity. Two cold starts followed idle gaps
of 1,006 and 1,056 seconds during known smoke checks. There was insufficient
representative indexing traffic to choose a longer production timeout.
GPU Node's measured residency policy remains `keep_warm` for 901 seconds.

An isolated RTX 3050 Ti replay coupled the shipping planner to measured CUDA
residency under a capped scheduling budget. It used checksum-verified Qwen3
Embedding 0.6B (`97b0c614`) and multilingual E5 Base (`d1287505`), with each
model's own output dimension. In both directions an active resident forced
`QUEUE` and an idle resident yielded `ADMIT_AFTER_EVICTION`. The harness
applied the decision, reclaimed 530 MiB for E5 and 1,140 MiB for Qwen, and
loaded and invoked the next model successfully. After the initial CUDA
allocation the process returned to its 20 MiB allocator baseline on each
unload. The workstation run covers placement decisions and physical reclaim
with an isolated driver harness. The 41 focused scheduler and serving tests
also passed. The full GPU Node gateway and worker lifecycle under concurrent
production model switching remains outside this replay.

## Resource leases

Inference begins only when the scheduler issues a lease for required accelerator resources.

Lease evaluation considers:

- target accelerator compatibility;
- latest total NVML usage, including unmanaged processes;
- reserved safety margin;
- deployment resource envelope;
- current leases;
- queue priority;
- model load/sleep/unload cost;
- production eligibility and exact measured compatibility.

M5 never silently falls back to CPU, another model, a workstation or cloud inference.

The pre-M10 budget was:

```text
total VRAM - external usage - ModelForge residency - active leases - 1 GiB reserve
```

Rows are aggregated once per accelerator. M10's authoritative invariant, dynamic reserve,
multi-resident placement, hysteresis and typed failure behavior are specified in
`docs/architecture/ADVANCED_GPU_SCHEDULER.md`. GPU Node is eligible; the DESKTOP workstation is explicitly
rejected because `production_eligible=false`. The accelerator row is locked while a lease is granted.

## Resource envelope

Memory is not a single static number. Record measured profiles across:

- context length;
- concurrency;
- batch size;
- idle vs peak VRAM;
- runtime version/configuration.

External creative allocations (`creative.resource@1`) reserve the largest of the requested bytes,
the approved configured profile and the stored measured peak. For elastic runtimes such as ComfyUI,
which claim whatever VRAM is free, the measured peak is telemetry only and the configured profile
decides (ADR 0063, `MODELFORGE_EXTERNAL_CREATIVE_ELASTIC_PROVIDERS`).

## M5 embedding decision

```text
Request: rag.embedding@1
Deployment: stable and cold
Envelope: 1,216,348,160 process-reserved bytes
Policy: KEEP_WARM 901s, concurrency 1, queue 16

Decision: lock GPU Node GPU, account unmanaged VRAM and reserve, grant a lease, load once, run a
functional health check, invoke, release the request lease and retain residency.
```

## Failure classes

- MODEL_LOAD_FAILED
- GPU_OOM
- RUNTIME_CRASH
- TIMEOUT
- HEALTHCHECK_FAILED
- INVALID_OUTPUT
- ARTIFACT_CORRUPT
- CAPABILITY_UNAVAILABLE
- DRIVER_ERROR
- SCHEDULER_STATE_STALE
- INSUFFICIENT_SCHEDULABLE_VRAM
- EXTERNAL_GPU_PRESSURE
- RESIDENCY_CONFLICT
- EVICTION_NOT_ALLOWED
- DEADLINE_CANNOT_BE_MET
- LEASE_CONFLICT
- GPU_MEMORY_NOT_RECLAIMED
- QUEUE_FULL
- LEASE_TIMEOUT

Failures must produce structured events. No silent retry loop may hide prolonged capability degradation.

## M14 operational telemetry

The Operations plane samples the existing NVML/scheduler truth once per minute. A retained snapshot
separates total, NVML-observed, ModelForge resident, active leased, reserve, external and schedulable
bytes and carries observed/received freshness. `GPU_PRESSURE` uses the existing hysteresis state;
`CAPABILITY_CAPACITY` compares a measured production ResourceEnvelope with known headroom. Neither
alert authorizes control of Ollama, Plex, Tdarr or another external GPU process. See
`docs/architecture/CAPACITY_TRENDS.md` and `docs/operations/RUNBOOK_GPU_PRESSURE.md`.

Runtime adapters own model load, crash and invalid-output detection. The scheduler owns VRAM
reservation, OOM recovery and lease release. The gateway owns bounded retries and only contract-
approved fallback/degradation. The control plane blocks corrupt artifacts and records state changes.
