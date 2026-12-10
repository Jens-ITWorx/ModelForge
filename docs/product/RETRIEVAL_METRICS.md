# Retrieval metrics

- `Recall@K`: relevant chunk IDs present in the first K divided by all relevant chunk IDs.
- `MRR`: reciprocal rank of the first relevant chunk, or zero for a miss.
- `nDCG@10`: graded gain `(2^grade - 1) / log2(rank + 1)`, normalized by the ideal ordering.

Aggregates are arithmetic means over the same immutable suite revision. Every aggregate remains
traceable to bounded top-K chunk/document IDs, scores, relevant hits, first-relevant rank, metric
contribution, latency and error. Latency and GPU operations are reported separately from quality;
M6 defines no synthetic winner score.
