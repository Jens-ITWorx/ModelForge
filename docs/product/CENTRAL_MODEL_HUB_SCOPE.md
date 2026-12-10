# Central model hub: authoritative RC scope refinement

Accepted user direction: 2026-09-09. This refinement takes precedence over broader
research-oriented requirements in the earlier RC roadmap and product contract.
It does not mark unimplemented or unqualified work as verified.

## Purpose

ModelForge centrally serves the selected models used by the owner's projects.
Projects retain stable capability contracts and credentials while an underlying
model can be replaced by a newer or more suitable model. Daily use prioritizes
projects, their capabilities, the selected models and operational health.

The replacement journey is: relevant update notice -> targeted comparison with
the current model -> explained keep/replace recommendation -> explicit permanent
replacement -> retained rollback. Newer does not mean better. Notification,
download, test, recommendation and production activation remain distinct actions.

## Bounded replacement contract

- Follow selected model repositories and explicitly chosen alternatives only.
  Do not crawl a broad catalog or automatically download/test popular models.
- Record the followed upstream reference and resolve exact immutable revisions.
  Deduplicate notices by watch and resolved candidate revision. Show last check
  and provider failure separately from an unchanged upstream revision.
- Show affected capabilities/projects and the current deployed revision. A new
  revision in the same repository and an alternative model are different cases.
- Compare one current deployment with one selected candidate using a small,
  representative, versioned project suite. Bound cases, duration, concurrency
  and GPU resources; preserve exact inputs and execution provenance.
- Derive improvement from project quality thresholds and operational requirements.
  Critical regressions, missing evidence or incompatible comparisons block an
  eligible recommendation. Metadata and popularity are not quality evidence.
- Reuse existing acquisition, scheduler, evaluation, advisor, lifecycle and
  migration engines. Do not add a second promotion engine or synthetic evidence.
- Replacement requires an explicit operator action, a fresh baseline, local
  validation/measurement evidence and a retained rollback target. A retry must
  not dispatch or replace twice. Existing project endpoints remain stable.
- Embedding-space changes require compatible migration/reindex and cutover;
  equal vector dimensions alone never establish compatibility.

## RC scope disposition

| Earlier area | Refined requirement |
| --- | --- |
| P02 discovery | Selected-model tracking and relevant update inbox; manual alternatives |
| P03 Model Lab | Bounded candidate check/execution supporting a replacement |
| P04 benchmarks | One current-versus-candidate project comparison, with saved results |
| P05 lifecycle | Explicit replacement, impact, rollback and necessary migration |
| P06/P07 operations | Serving health, capacity, actionable update/failure notices and audit |
| P08 recovery | Proven backup/restore and controlled platform upgrade |
| P09 UX | Project-first navigation and usable essential journeys |
| P10–P15 release | Retain security, isolation, actual integration and recovery evidence |

Broad multi-model tournaments, exhaustive benchmark matrices, generic experiment
management, automatic mass discovery and qualification of unused capability
families are outside this RC. Existing advanced tools may remain available as
secondary views. A capability without real qualification must remain explicitly
unsupported/LAB rather than gaining a production claim from narrowed scope.
Consumer-owned quality issues remain consumer blockers; they must not silently
expand into unrelated product development inside ModelForge.

The RC support manifest must explicitly list selected projects and production
capability families. Every declared production integration needs a representative
real gateway request and applicable project quality checks. Existing production
integrations must not be silently removed from support to obtain a passing release.
ExampleRAG, ExampleVision, OCR and ASR certification apply when the integration/capability
is declared supported. Missing owner fixtures block that specific certification
and production claim, not a global release for an unused capability. Consumer
application feature development remains outside ModelForge.

## Remaining implementation and acceptance

1. Persist selected-model watches and deduplicated notices, including checked/error
   state and dismiss controls. No notice changes downloads or serving state.
2. Finish the consumer adapter connecting candidate preparation to a bounded real comparison.
   Persisted paired intents, scoped claims, results, cancellation and restore interruption are
   implemented. Pending intents do not start inference automatically; fresh consumer execution
   and gateway provenance still need qualification.
3. Connect the recommendation to the existing approved replacement/rollback flow.
   Verify unchanged project calls reach the selected new model and rollback works.
4. Complete essential serving/operations/recovery journeys and actual project
   integration. Test failure, stale baseline, concurrency and credential boundaries.
5. Resolve the Node Agent image blocker or keep release blocked. Freeze all four
   exact images and qualify isolated install, actual-schema upgrade, restore,
   representative load and at least 60 minutes of soak before claiming RC-ready.

The historical 55-row ledger measures its original acceptance coverage, not code
completion. Reconcile each affected row with this disposition and retained proof
before final release; do not relabel deferred research work as VERIFIED.

## Evidence at this refinement

Main baseline: `9c4f53a94aedc2a277164d9b0706ced40af89dd8`.
Password sign-in was deployed as the bounded v1.2.3 API/web hotfix on schema0024;
that does not qualify the complete newer RC schema or all four images.
Project-first navigation, selected-model watches, metadata checks, a deduplicated
inbox, pause/resume, explicit tracking-baseline changes and daily production polling
are implemented locally, pending managed and deployed qualification. Notice review
selects the exact candidate in acquisition without starting a download. The
comparison intent/consumer protocol is implemented locally, including exact paired provenance,
server-computed outcomes and honest cancellation/expiry. The existing ExampleRAG CLI still needs an
adapter for the pinned ModelForge stable baseline and per-case gateway request evidence. Real
consumer execution, approved replacement/rollback and final RC qualification remain open. See
[comparison protocol](../operations/SELECTED_MODEL_COMPARISONS.md).
Project-first navigation is a local implementation pending integrated validation.
Since 2026-11-13 the console sidebar shows only the four model hub pages by default;
the Model updates and Administration groups are folded, open on one click (remembered
per browser) and open automatically for the page in view. No route or hash changed.
The update inbox and executable replacement coordinator are still open.
See [image investigation](../quality/RC_NODE_IMAGE_REMEDIATION.md).
