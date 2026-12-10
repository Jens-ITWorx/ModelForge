# Benchmarking Strategy

## Evidence hierarchy

A. Local project-specific benchmark
B. Local generic capability benchmark
C. Independent external benchmark
D. Upstream/model-card benchmark
E. Popularity/download/trending signal

Lower evidence levels may discover candidates; they should not outweigh clear project regressions.

## Required execution provenance

Every benchmark run must record at least:

- deployment ID
- model revision SHA
- artifact digest
- runtime and image/version digest
- launch arguments
- CUDA/runtime versions
- driver version
- accelerator model/UUID
- context/batch/concurrency profile
- benchmark suite + dataset revisions
- random seed where relevant
- timestamps

## Cross-capability performance metrics

- cold load time
- warm resume/load time
- TTFT where meaningful
- p50/p95/p99 latency
- throughput
- idle/peak VRAM
- host RAM
- GPU utilization
- average/peak power
- temperature
- failure/OOM rate

## Domain metrics

### LLM / general

- task success
- instruction following
- structured output validity
- tool selection/argument correctness

### Coding

- tests passed
- compilation/lint success
- patch correctness

### Embeddings

- Recall@K
- MRR
- nDCG

### Reranking

- MRR
- nDCG
- pair/ranking accuracy

### OCR

- CER/WER
- field accuracy
- table/layout accuracy

### Visual retrieval

- Recall@K
- MRR

### ASR

- WER
- real-time factor
- language identification accuracy

### Image/TTS subjective tasks

Pair deterministic checks with blind human preference where no trustworthy automated metric exists.

## Benchmark freshness

Hardware, driver, CUDA, runtime or major launch-profile changes can make historical comparisons stale. Preserve them, but mark cross-environment comparisons accordingly and propose revalidation.
