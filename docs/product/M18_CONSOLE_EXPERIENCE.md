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

No third-party font request, chart library or UI framework is introduced.

### Chain-map revision (1.3 line)

The overview was reworked into one *ketenkaart*: Project → AI-taak → route → model → GPU, derived
by a single pure function (`frontend/src/lib/chain.ts`). Every counter on the overview (column
counts, focus-lens counts, work list) is read from that one result, and a lane that the backend
does not report a link for ends in a visible gap instead of a guessed connection.

The token roles changed with it, and these replace the colours listed above:

- deep neutral base with 1px hairlines; 2–4px radii; no card shadows;
- **copper** (`--accent`) is the only focus/selection/primary-action colour;
- **verdigris** (`--ok`, also behind the legacy cyan and violet names) marks live and healthy state;
- amber and red are signal colours for real warnings and failures only;
- weights 300–560, numbered section heads and uppercase micro-labels.

Rest-state budget: at rest the overview shows names, deviations and counts that need action, nothing more. Healthy nodes carry no mark,
routes are junction diamonds whose label appears on hover/focus/selection, work-list reasons appear on hover/focus, and totals, register
count, usage, source freshness and source caveats live in the chain detail drawer (its button carries a pip while caveats exist).
Theme, contrast, environment/version and Vergrendelen live in the session panel. The 2026-12-11 pass cut visible text elements and marks
at 1440×900 from 162 to 113 (−30 %). High-contrast mode shows all hidden detail permanently.

Failure and empty rules (review 2026-12-11): the strip always names the state in a word (In rust / Onder druk / Storing / Verouderd) next to
its dot; a failed poll keeps the last known routes and GPU budget in both the strip and the chain and labels them "stand van hh:mm", with an
amber banner naming the unreachable sources; a failed load is red, said once, in Dutch (network and 5xx causes are translated, the raw cause
is the tooltip). With no projects there are no lenses and no green all-clear: only the onboarding action. Work-list lines lead with the
action ("Route kiezen", "Applicatietoegang instellen") followed by project · AI-taak.

A fixed status strip replaces the toolbar and page header (state, GPU pressure and free VRAM,
freshness). The inspector is a fixed slot beside the map, closed with Escape. Details appear on
hover, focus, selection or an active focus lens (Alles, Aandacht, Wijzigingen, Capaciteit).

Motion is allowed only where it carries state: a pulse on an edge means the backend saw use in the
last five minutes (`residency.last_used_at`, active requests or a client's `last_used_at`); it never
represents traffic volume. The ambient light follows the system state. The **Motion** switch in the
strip pauses every animation loop, and its default follows `prefers-reduced-motion`. A high-contrast
switch serves as presentation mode. Dark is the default theme; light remains available.

Audit pass 2026-12-12 (correctness, accessibility, finish, pages):

- *Not loaded is not missing.* A requirement whose route the backend names but did not deliver
  ends in a dotted "?" stub ("GPU niet geladen"), not in a gap; gaps mean the backend reported no
  link. A lane keeps every open model change (newest first); changes whose task is not in the
  loaded projects are listed separately. The work list is derived in `buildWorkList` from the same
  chain result, so its items, the lens counts and the map cannot disagree.
- *Keyboard.* The map is one tab stop with arrow/Home/End navigation between nodes; each node has a
  full spoken name (column, name, owner, state, gap, free VRAM). Closing the inspector returns focus
  to the node that opened it; after sign-in focus lands on the page title. Escape closes the
  innermost layer first (session panel, then inspector, then detail drawer).
- *Motion.* Everything animates with transform/opacity: a one-time build-up of the map per browser
  session (columns left to right, lines drawing in), one copper trace along the selected lanes,
  exit animations for the inspector and drawer, a hover crosshair to the column head, a short glow
  on a value that changed, a slide-in for new work items, cross-fades between pages (View
  Transitions) and a breathing ring instead of an animated shadow. The ambient colour is a
  registered property, so a state change cross-fades. The Motion switch and
  `prefers-reduced-motion` remove all of it. The status strip is opaque (no backdrop blur).
- *Freshness.* The strip's sources are polled on every page (10 s on the overview and nodes, 20 s
  elsewhere), so "Verouderd" always means a real failure, never an idle page.
- *Pages.* Projecten, Modellen and Updates use the same hairline rows, copper selection edge,
  numbered heads and vocabulary as the map ("In orde", "Aandacht nodig"). Projecten opens on the
  project that needs attention most; no empty state is shown next to a load error; loading lists
  keep their final shape. Updates never shows a raw model id. Every date in the console goes through
  `lib/format` (nl-BE, Europe/Brussels; the year only when it is not the current one). The shared
  Ollama panel and the sign-in availability line are Dutch.
- *Geavanceerd (phase 3).* The hub is a numbered list of modules with no second page title. All
  technical screens (routing, runtime, Lab, comparisons, advice, rollout, migrations, hardware and
  node enrolment, system status, portfolio, back-ups, settings) speak Dutch; raw backend values
  (status codes, reason codes, metric keys) are shown as delivered. Their panels, tab strips,
  tables and unstyled buttons follow the same hairline, copper-underline language via shared
  rules in `forge.css`. One label is used for the operator key everywhere ("API-sleutel operator").
  The overview's project status is re-read every 20 s, so a failure is visible within one strip
  cycle.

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

### Identity "Gietgang" (2026-12-14)

The console now has an identity of its own, taken from the foundry the product is named after: a
*model* is the pattern metal is cast from, and the *gietgang* is the runner that carries the metal
to the mould. This section replaces the colours, type and shell described above; the behaviour of
the chain (single derivation, gaps, lenses, inspector, keyboard, rest-state budget) is unchanged.

- **Colour has one meaning each.** Iron blue is the ground. Chalk (`--accent`) is what you operate.
  Heat (`--heat`) is work that runs now, plus the brand mark; no control or ornament uses it. Cool
  steel (`--ok`) is in order, yellow and red are warnings and failures and always carry a word or
  icon. A healthy overview shows no glow; pressure or failure tints the top of the page.
- **Type.** Mona Sans (OFL-1.1), self-hosted from the npm package as two variable woff2 files
  (latin, latin-ext). The wide cut names places and states facts; the normal cut does the rest.
  Labels are written in sentence case; no CSS or copy sets labels in capitals.
- **Mark.** An M cut from two mating mould halves with a parting line (`BrandMark.tsx`, favicon).
- **Chain.** Links are channels whose width follows the number of AI-taken they carry. A channel in
  recent use heats up towards the GPU; an idle one is steel; a missing link runs into a plug. A route
  is a gate across the channel. The GPU is a crucible whose level is the share of VRAM the scheduler
  can no longer plan; without a measurement it says so and draws no level.
- **Shell.** On wide screens the sidebar is a top bar shared with the status signals, so the map has
  the full width; narrow screens keep the drawer. The collapse control is gone with the sidebar.
- **Numbering.** Section numbers were dropped because they counted nothing. The five chain columns
  and the three steps for a new model are real sequences and keep theirs.
- **Figures** use the Belgian decimal comma on every screen through `formatDecimal` and `formatGiB`.
