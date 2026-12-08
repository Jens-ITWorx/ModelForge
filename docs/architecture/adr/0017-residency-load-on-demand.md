# ADR-0017 — Explicit load-on-demand residency

Status: accepted (M5)

Long-lived residency and short request leases are separate objects. A typed outbound worker owns one
resident deployment slot, serializes transitions and reuses it within its measured envelope.
Keep-warm limits load thrashing; controlled drain/unload measures allocator-owned reclaim.

