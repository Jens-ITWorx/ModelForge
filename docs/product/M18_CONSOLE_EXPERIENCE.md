# M18 — Premium Operator Console Experience

## Purpose

M18 turns the ModelForge web console from a collection of technically complete workspaces into one
coherent operator product. It changes neither the capability-first domain model nor the API
contracts. The console continues to render backend-authoritative state, keeps privileged evidence
behind the admin boundary, and never creates optimistic or synthetic production state.

The design was developed with the private Stitch project
`ITWorx ModelForge — M18 Premium Operator Console` (`2097992886920933011`). The production
translation is based on the Stitch `ModelForge M18` design system and three generated flows:

- Production Command Center (`74fcdae8ca7c43dc8adb0e6f55230297`)
- Mobile Production Command Center (`797eb73662984a97b16ce0e4ceb0b04a`)
- Model Registry Workspace (`b36d125d8e344cbc939f9457986d8dfd`)

Generated layouts were treated as a design contract, then rewritten as typed, maintainable React
components that reuse the existing API layer and workspace vocabulary.

## Operator principles

1. **Overview first, depth on demand.** After one memory-only operator unlock, the command center
   summarizes authenticated control-plane evidence, while
   tabs, split panes and evidence details expose the full record.
2. **Explainability by default.** A warning always includes the observed condition and the workspace
   where an operator can verify or resolve it.
3. **Action safety.** Destructive registry actions first show identity, dependency posture and
   permanent impact, then require explicit acknowledgement. Production approval records only
   supply-chain claims the operator actively affirmed.
4. **Dense but calm.** Surfaces use compact rows, quiet borders, a restrained status palette and
   predictable hierarchy instead of decorative effects.
5. **No invented truth.** The locked surface exposes only the public version and health contract.
   All model, project, hardware, scheduler, alert and recovery state loads after one operator unlock;
   the legacy admin token remains only in page memory and is cleared on lock, reload or credential
   invalidation.
6. **Keyboard and narrow-screen parity.** Every route remains reachable in the mobile drawer. Quick
   jump, tab roving, Escape dismissal, focus restoration and 44px mobile targets support keyboard,
   touch and assistive-technology use.

## Information architecture

Stable route hashes are preserved and presented through one canonical navigation record:

| Domain | Workspaces |
| --- | --- |
| Command | Dashboard |
| Model supply | Discover, Registry |
| Serving | Capabilities, Runtime |
| Infrastructure | Nodes, Operations |
| Assurance | Evaluation, Advisor, Lifecycle, Migrations, Recovery |
| Projects | Projects, bindings, credentials and integration fit |

Scheduler remains an operational view inside Capabilities, where its placement decisions and
residency impact are understood in context. GPU and capacity history remain in Operations and node
detail. Artifact/storage provenance remains in the Registry split-pane. This avoids placeholder
routes while giving every existing feature a clear operator home.

## Design system

The existing token layer remains the single source of truth and is refined around these roles:

- calm navy surface ramp in dark mode and clean cool neutrals in light mode;
- primary blue `#4f7cff`, capacity cyan `#1ab7c9` and reservation violet `#8b7cff`;
- semantic success, warning, danger and information roles that always include text;
- 4px spacing grid, 8–14px surface radii, quiet one-pixel elevation and explicit focus rings;
- Geist-first system typography with durable platform fallbacks;
- reduced-motion and forced-colour support;
- shared panel, status, table, tab, timeline, safety-dialog and command-control patterns.

No runtime font download, chart library or UI framework is introduced.

## Command center truth model

After the page-level operator session is unlocked, the dashboard combines authenticated read-only
data from system metadata, hardware inventory, scheduler budgets, capability deployments, registry
models, projects and integration state. It derives recommendations only from explicit facts such as
offline production compute, scheduler pressure, absent production deployments, unverified registry
candidates and stale recovery evidence. The console never stores the credential or sends it to
public health/version, node-agent, enrollment or capability-client routes.

## Accessibility contract

- a skip link targets the main workspace landmark;
- all controls retain visible `:focus-visible` treatment;
- the command palette is a modal dialog with focus containment, Escape dismissal and direct Enter
  navigation;
- capability and registry tabs expose tablist/tab/selected semantics and Left/Right/Home/End roving;
- the mobile drawer retains its existing inert background, focus restoration and Escape behavior;
- status is never encoded by colour alone;
- reduced-motion preferences collapse animation and transition durations;
- essential mobile controls and navigation rows have at least 44px targets.

## Release classification

M18 is a backwards-compatible, substantive product feature. It adds a new command center,
information architecture, interaction system and safety workflows without changing data schemas,
API protocols or runtime behavior. When the protected PR passes repository and browser acceptance
gates, it warrants a minor release (`v1.2.0`), not a patch release.
