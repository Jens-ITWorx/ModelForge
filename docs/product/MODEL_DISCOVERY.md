# Model Discovery

Discovery is an upstream observation workflow, not a recommendation engine.

The Discover workspace searches Hugging Face by text and optional pipeline, with downloads, likes,
or last-modified sorting. Results show upstream-only versus registered state, access, task, library,
tags and popularity. An operator may register an upstream result as an unverified `candidate`, or
select an already registered candidate for refresh. Registration does not approve, download,
deploy, benchmark or run a model.

Refreshing a candidate records a time-bounded `UpstreamSnapshot`, an exact `ModelRevision`, the
complete upstream file inventory, license/card evidence, scanner evidence, and one inspectable
artifact selection. Repeating a refresh at the same commit creates new observation evidence while
reusing the immutable revision and variant identity. A changed commit creates a new revision.

The initial 15 candidates remain local governance records. M3 refreshed all 15; only the selected
Qwen3-Embedding-0.6B artifact set became locally verified. Its model lifecycle remains `candidate`,
and its supply-chain approval remains unevaluated.
