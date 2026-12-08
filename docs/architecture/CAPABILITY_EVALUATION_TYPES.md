# Capability evaluation types

M9 adds immutable `CapabilityEvaluationSuite` and `CapabilityEvaluationRun` records alongside the retrieval-specific M6/M7 framework. A suite binds one exact capability contract, evaluation type, dataset revision, fixture digests, ground truth, metric definitions, thresholds and critical-case flags. A run binds the exact deployment and environment fingerprint and stores case/aggregate evidence without payload content.

Metric families are deliberately separate:

| Type | Metrics |
| --- | --- |
| retrieval | Recall@5/10, MRR, nDCG@10 |
| ocr | CER, WER, text/field/layout accuracy, latency, VRAM |
| visual-retrieval | Recall@1/5/10, MRR, latency, VRAM |
| asr | WER, real-time factor, latency, VRAM |
| tts | latency, real-time factor, VRAM |
| generation | latency, VRAM; later task-specific contracts |
| llm | task success, structured-output validity, latency, VRAM |

The API rejects a metric from another family, mismatched capability/deployment pairs, incomplete case sets, duplicate suite evidence and non-finite aggregate values. There is no universal composite score.

`/api/v1/capability-advisor` deterministically returns `REQUIRES_MORE_EVIDENCE`, `LAB_READY`, `PROMOTION_ELIGIBLE`, or `BLOCKED` from deployment, run, case and threshold evidence. It never promotes automatically. Existing retrieval comparisons retain their `KEEP_CURRENT` semantics.
