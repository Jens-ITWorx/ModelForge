# ModelForge: uitvoeringsroadmap naar RC-ready

Actuele reconciliatie 25 september 2026: de sourceversie is `1.3.0-rc.1` met
schema-target `20260924_0039`. Er is nog geen finale vier-image-kandidaat voor de
geïntegreerde bron gekwalificeerd. `scripts/rc_readiness.py` rapporteert 55 vereiste
rows, 10 VERIFIED en 45 outstanding. ExampleRAG en ExampleVision hebben nog geen verse
RC-consumerequest. Controleer GPU Node-capaciteit opnieuw vóór een P12-start. Zie de
[huidige source-, runtime- en candidate-grens](../quality/CURRENT_STATE_RECONCILIATION_2026-09-25.md).

De onderstaande peildata, branches en runnummers zijn historische uitvoeringscontext tenzij een
latere actuele reconciliatie expliciet anders vermeldt.

Scopewijziging 9 september: [centrale modelhub](CENTRAL_MODEL_HUB_SCOPE.md) is de
leidende productafbakening. P02–P05 richten zich op gekozen modellen volgen,
relevante updates melden, één gerichte vergelijking en gecontroleerd vervangen
met rollback. Brede onderzoeks- en benchmarkfuncties zijn geen RC-doel meer.
Onderstaande historische pakketdetails blijven referentie; waar ze breder zijn,
geldt de nieuwe afbakening. Bewijs- en beveiligingsblokkades blijven open.

Actuele installatie-observatie op 9 september: API-image `modelforge-api:dfec816` en schema `20260909_0032`. De onderstaande 0024-baseline is historisch. Integratie volgt de daadwerkelijk uitgerolde migratiehistoriek met aanvullende 0033; zie [ADR 0057](../architecture/adr/0057-deployed-lineage-convergence.md). Een merge is geen productie-upgrade of RC-kwalificatie.

Peildatum: 8 september 2026. Startbron: `master` op
`9b61f23ea3ed102ec58c9966c027b50ebd6a22b6` (PR #29).

Dit is het uitvoeringsplan voor `v1.3.0-rc.1`. De opdracht omvat zowel deze roadmap
als de daaropvolgende implementatie, review en verificatie. De
[productcontracten](RC_PRODUCT_CONTRACT.md), [architectuurregels](../../CONTRIBUTING.md#design-rules)
en oorspronkelijke acceptatiecriteria in de [gapmatrix](../quality/RC_GAP_MATRIX.md)
blijven bindend. Deze roadmap vervangt verouderde uitvoeringsvolgordes, niet de
acceptatiecriteria. Historische milestone-statussen bewijzen geen RC-kwalificatie.

## 1. Wat RC-ready betekent

Een operator kan de twaalf productjourneys uitvoeren vanuit een schoon geïnstalleerd
pakket, met verklaarbare toestanden, echte gegevens, passende bevoegdheden en
controleerbaar bewijs. De release heeft vier geïdentificeerde images, een volledig
installatiearchief, SBOM, hashes, migratie- en herstelbewijs. Iedere vereiste
niet-POST-RC gap is geverifieerd; geen kritieke bevinding of onbehandelde hoge
releaseblocker blijft over. Een groene build of gemergde branch volstaat niet.

RC-publicatie en productiepromotie zijn verschillende beslissingen. De gecontroleerde
API/web-wachtwoordhotfix draait sinds 9 september op **v1.2.3**, bron `be94ff2`,
schema `20260830_0024`. De gemergde RC-bron `9c4f53a` bevat schema `20260908_0028`;
nieuwe migraties worden afzonderlijk gekwalificeerd. Oude versieclaims zijn historische
baselines. Kwalificatie dekt de ondersteunde v1.2.1-upgrade en de werkelijke actuele
productie-uitgangssituatie af. Geen automatische productie-update,
productiemigratie, wijziging van productiesleutels of modelpromotie hoort bij een merge.

### Bestaande basis die wordt behouden

- Capability-first domein, immutable model/artifact/revision-provenance en private workers.
- Expliciete routebeveiliging, auditketen en beveiligde releasepipeline uit de foundation.
- Configuratiecatalogus, vijf werkelijk geconsumeerde serving-overrides, preview/CAS,
  audit, rollback en veilige import/export (PR #27).
- Persoonlijke viewer/operator/admin-sleutels en begrensde Console-sessie (PR #28).
- Projectaanmaak, requirements, servicekey-rotatie met overlap, intrekken,
  gatewaycontrole en Python/TypeScript-clients (PR #29).
- Bestaande lifecycle-, migratie-, scheduler-, recovery- en evaluatie-engines.
- Self Check en release-identiteit bestaan al; resterende integratie/UX/evidence wordt
  beoordeeld op actuele code in plaats van opnieuw gebouwd vanaf oude ledgerteksten.

Bewijs van PR #29: managed run 9263 full/security en PR-run 9262 op
`8f6e51437e3f17eb55d958ea8d329b08329254b5`; identieke mergeboom. Functionele run
9256 rapporteerde 1.018 backendpasses, één optionele live-provider-skip en 116
Consolepasses. Dit is softwarebewijs, geen echte GPU- of consumentencertificatie.

## 2. Werkorganisatie met Astra Orchestrator Plus

De root beheert architectuur, integratie, acceptatie en communicatie. Explorers
brengen uitsluitend hun toegewezen gebied in kaart. Workers wijzigen uitsluitend
afgesproken bestanden. Een reviewer leest de gecombineerde diff onafhankelijk;
bevindingen worden opgelost vóór de definitieve validatie.

- Maximaal drie gelijktijdige subtaken naast de root; minder wanneer er onvoldoende
  onafhankelijk werk is. Geen recursieve agentteams.
- Eén schrijver per bestand. API-schema's, migraties, gedeelde types, `App.tsx`,
  styles, lockfiles en CI zijn expliciete gedeelde grenzen met één integratie-eigenaar.
- Eerst interface en domeincontract vastleggen, dan backend/frontend parallel waar
  mogelijk. Geen frontend bouwen op een gegokt API-contract.
- Iedere opdracht vermeldt doel, afhankelijkheden, bestandseigendom, acceptatietests,
  verbod op neveneffecten en terugrapportage. Een agentmelding is geen verificatiebewijs.
- Modelkeuze volgt de runtimeconfiguratie; de skillnaam is geen bewijs dat een
  ander model is gestart. Geen automatische model-escalaties of kostengaranties.
- Tijdelijke checkpoints staan onder genegeerd `tmp/`; geen sleutels, volledige logs
  of privéconsumentendata in Git. Na een onderbreking eerst echte agent- en Gitstatus lezen.
- Per samenhangend pakket: `work/`-branch, lokale relevante tests, browser indien
  toepasselijk, beschermde PR, full/security op exacte eindcommit, gecontroleerde merge,
  identieke-boomcontrole, branch opruimen. Productiepromotie blijft afzonderlijk.

## 3. Pakketten en afhankelijkheden

Uitvoeringsupdate 8 september: PR #30 is geïntegreerd als
`4be1fc242ab1efcd5f4506b91a2d950118ff1cbd`, met identieke boom aan de gevalideerde
bron `b13e4e05de8ede9506ab8fd56bb3f69d2c9f80f8`. Managed run 9297 heeft full
(14600) en security (14601) succesvol afgerond. Daarmee zijn roadmapvalidatie,
HTTP-testisolatie en de begrenzing van handmatig canarybewijs geïntegreerd;
de volledige P00-gapkwalificatie blijft open. P01 voert nu online persoonlijk
identiteitsbeheer uit, zie [voortgang en bewijs](../quality/RC_P01_MANAGED_IDENTITIES.md).
Secretbeheer en uiteindelijke provider-/journeykwalificatie blijven open.

PR #31 is inmiddels geïntegreerd als `f6fd8cf00fb33f5fb91019c5f6e25d86612508b9`,
met succesvolle managed run9310 op identieke bronboom. Het vervolgincrement voor
één beheerde HF-control-plane-slot staat beschreven in de
[secret-kwalificatie](../quality/RC_P01_SECRET_SLOTS.md). Live providerbewijs,
externe root-key-provisioning en node-credentialbeheer sluiten hierdoor niet automatisch.

PR #32 is geïntegreerd als `44ca19dca415e588172979669acade7923d27b78`, met identieke
bronboom aan `a5e02974e6719fb696111afc4077204f6903963d`. Managed run9327 heeft full
en security succesvol afgerond. Het eerste P02-increment richt zich nu op consistente
kandidaat-/revisieselectie en bescherming tegen verouderde acquisitionantwoorden.

Historische status bij opstellen: P00 werd uitgevoerd en overige pakketten waren gepland. Bestaande
implementatie wordt per pakket hergebruikt. Een pakket is pas `VERIFIED` na de
toepasselijke tests, bewijsinspectie en integratie; `BLOCKED` vermeldt een concrete
afhankelijkheid en laat onafhankelijk werk doorgaan.

| Pakket | Resultaat | Vereist vooraf | Omvang / splitsing |
| --- | --- | --- | --- |
| P00 | Actuele bewijslijn, betrouwbare testisolatie en directe bewijsintegriteitsfixes | Startbron | 1–3 kleine PR's |
| P01 | Afgerond identiteit- en secretbeheer | P00 | ADR, backend, UI/kwalificatie afzonderlijk |
| P02 | Capabilitycatalogus en doorlopende modelaanvoer | P00; P01 voor secrets | Catalogus en supply afzonderlijk |
| P03 | Echte begrensde Model Lab-uitvoering | P02, schedulercontract uit P06 | Uitvoering, API, UI afzonderlijk |
| P04 | Persistente benchmarks en eerlijke vergelijking | P03 | Benchmarkrunner en vergelijking afzonderlijk |
| P05 | Onderbouwde lifecycle, canary, rollback en migratie | P04 | Bewijscontract vóór bedieningsworkflow |
| P06 | Node-onboarding, scheduling en residency-bediening | P00; P01 voor credentials | Node en scheduler afzonderlijk |
| P07 | Operations, audit, diagnose en meldingen | P00, P01; adapters P03/P06 | Audit/cockpit, meldingen afzonderlijk |
| P08 | Recoveryconfiguratie en updateplanning | P01, P07 | Recovery en updateplanner afzonderlijk |
| P09 | Consistente UX, entiteitszoekfunctie en toegankelijkheid | Stabiele interfaces P01–P08 | Herbruikbare componenten per workflow |
| P10 | API-contracten en gemeten performance | P01–P08 | Alleen aangetoonde knelpunten |
| P11 | Eindcontrole security en supply chain | P01–P10 | Bevindingen elk gericht herstellen |
| P15A | Exacte kandidaatartifacts bouwen en bevriezen | P11 software-/sourcegate | Vier images, archive, image-security en origin |
| P12 | Geïsoleerde RC-omgeving met echte runtime | P00 ontwerp; P01/P06/P11/P15A voor gebruik | Compose, identiteit, runtimebewijs |
| P13 | ExampleRAG/ExampleVision-certificatie | P02–P06, P12, echte fixtures | Eén certificatie per consument |
| P14 | Journeys, races, storingen, herstel en soak | P07–P13 | Herhaalbare scenario's en bewijs |
| P15 | Reproduceerbare RC-artifacts en publicatiebesluit | P11–P14 | Bouwbewijs, packageacceptatie, prerelease |

De kritieke keten is P00 → P01/P02/P06 → P03 → P04 → P05 → P11/P15A/P12 →
P13 → P14 → P15. P07/P08 en UX-basis kunnen naast onafhankelijke stukken lopen.
P12-isolatieontwerp en fixture-inventarisatie starten vroeg; echte workloaduitvoering
wacht op de vereiste grenzen. Omvang is een werkindeling, geen kalender- of kostenbelofte.

De machineleesbare mapping staat in `config/release/rc-program.json`. `depends_on`
betekent dat de benodigde interface/implementatie geïntegreerd moet zijn; het is geen
claim dat alle latere hardwarekwalificatie al gebeurd is. Zo kan P04 voortbouwen op
de contractueel geteste P03-runner, terwijl beide pas na P12/P14 echte GPU-kwalificatie
krijgen. Een dependency mag niet als reden worden gebruikt om die kwalificatie over te slaan.

## 4. Gedetailleerde implementatiepakketten

### P00 — Actuele baseline en bewijsintegriteit

1. Vergelijk elke gap met bron, tests, ADR's en behouden managed-/releasebewijs.
   Splits ontbrekende code van ontbrekende kwalificatie. Bewaar oorspronkelijke bevindingen.
2. Leg alle gap-ID's vast in een controleerbare pakketmapping; detecteer ontbrekende
   ID's, dubbele eigenaars en ongeldige afhankelijkheden. De rapportage mag geen
   gereedmelding produceren zolang bewijs of vereiste gaps ontbreken.
3. Herstel de aangetoonde hardwaretest die via de echte applicatielifespan een lokale
   PostgreSQL-verbinding opent. Fake hardware-HTTP-tests moeten volledig geïsoleerd zijn.
4. Onderzoek en verwijder productiegeschikte paden die vaste of fictieve positieve
   observaties als echt bewijs opslaan. Eerste concrete vondst: de lifecycleknop
   `Record healthy request` verzendt vaste latency/health-waarden zonder meting.
5. Hercontroleer routebeleid en actor/correlatie-propagatie bij deze fixes; geen
   herbouw van reeds bewezen foundationcomponenten zonder een concrete regressie.
6. Verplicht vóór iedere featuremerge met een nieuwe migratie: echte geïsoleerde
   PostgreSQL-upgrade met productiegevormde data, downgrade waar ondersteund en
   recovery uit een echte pre-migratiedump, uitgevoerd met owner/runtime-rollen.
   Ontbrekend of overgeslagen bewijs blokkeert die feature-PR. P14 vervangt deze gate niet.

Bestanden: deze roadmap, gapmatrix, `scripts/`, gerichte backendtests,
`LifecycleWorkspace.tsx`, lifecycle-domain/service/routes bij vastgestelde noodzaak.
Acceptatie: testisolatie zonder PostgreSQL; geen fabricated-success-pad; negatieve
bewijstests; roadmapmapping volledig; beschermde validatie. Geen schemaverandering
zonder afzonderlijke migratie- en herstelkwalificatie.

### P01 — Identiteiten, secrets en configuratie afronden

1. ADR voor de RC-providerbeslissing: behoud de bestaande persoonlijke sleutels als
   expliciet ondersteund alternatief, of integreer OIDC met issuer/audience/nonce/state,
   expiry, logout en CSRF waar cookies worden gebruikt. Geen impliciete keuze door UI-copy.
2. Begrensd beheer van viewer/operator/admin-identiteiten: éénmalige uitgifte,
   digest-only opslag waar alleen verificatie nodig is, expiry, rotatie/intrekken,
   actor/correlatie, conflictcontrole en bescherming tegen verlies van de laatste admin.
3. Maak een slotscontract voor daadwerkelijk gebruikte platformsecrets: consument,
   configureerbaar/beheerd buiten API, versie, configuratiestatus, laatste test,
   activatie/restartstatus, rotatie en intrekking. Geen generieke vault bouwen.
4. Retrieval-secrets alleen versleuteld opslaan met expliciete externe root-key en
   key-versioning, of via een veilige mounted-file/provideradapter. Root-key, DB-bootstrap
   en credentials die het beheer zelf dragen niet recursief via dezelfde slot beheren.
5. `set → validate/test → activate → audit` moet werkelijke consumentacceptatie tonen.
   Externe testbestemmingen zijn vast/allowlisted, bounded en SSRF-bestendig. Geen
   plaintext-read, logging, export, URL of browserpersistence; rollback toont beperkingen.
6. Uitbreiden configuratie-editor met secretmetadata en exacte impactbevestiging;
   hergebruik huidige preview/CAS voor gewone instellingen. Portabele export bevat refs.

Bestanden: `settings.py`, configuration/authorization/identity domain en routes,
consumer-services, migrations, Configuration-workspace en gedeelde types.
Acceptatie: rolmatrix, verlopen/ingetrokken keys, last-admin-races, audit-rollback,
secret-canaries in responses/logs/export, stale-session-tests, browser lock/role-flow,
PostgreSQL dump/restore inclusief encrypted-state recovery. Provider-onbeschikbaarheid
kan geen bootstrapfallback of fictieve succesvolle activatie veroorzaken.

### P02 — Capabilitycatalogus en modelaanvoer

Het eerste begrensde increment herstelt de binding tussen de geselecteerde kandidaat,
exacte upstream-revisie en het uitvoerbare acquisitionplan. Zie
[scope en verificatie](../quality/RC_P02_SUPPLY_SELECTION.md); volledige P02-kwalificatie blijft open.

Dit supply-increment is geïntegreerd via PR #33 na succesvolle managed run9332. Het
volgende increment bindt promotieattestaties aan expliciet gekozen kandidaat- en approval-IDs,
zie [promotiescope en bewijs](../quality/RC_P02_PROMOTION_SELECTION.md).

Daarnaast vervangt een contractgebonden detailweergave de embedding-only-overzichtsaannames,
met expliciete contractversie en deploymentselectie. Zie
[capabilitydetails en verificatie](../quality/RC_P02_CAPABILITY_DETAILS.md).

1. Entiteitsselectie op stabiele IDs; verwijder eerste-candidate- en embedding-only
   aannames uit catalogus, routes, voorbeelddata en navigatie.
2. Detailpagina combineert contractversie, upgradeclassificatie, consumenten,
   stable/lab/candidate, compatibiliteit, deployment/residency, health/SLO en evidence.
3. Verbind discovery → exact upstream revision → acquisitionplan → quarantaine →
   licentie/supplychecks → digest → runtimeprofiel/compatibiliteit → kandidaat.
4. Elke stap toont blokkade, huidige actie en herstart/herstelgedrag; download is geen
   goedkeuring. Afwijzing of ontbrekende GPU leidt niet tot automatische promotie.
5. Volg alleen gekozen modelrepositories en expliciet gekozen alternatieven. Bewaar
   exact baseline-SHA, gecontroleerde upstreamref, laatste check/fout en gededupliceerde
   revisiemeldingen. Nieuwe metadata is geen bewijs van verbetering. Periodieke checks
   krijgen begrensde uitvoering; de eerste handmatige check is geen automatische monitor.

Bestanden: CapabilityWorkspace, DiscoverWorkspace, ModelsRegistry, RuntimeWorkspace;
catalog/acquisition/registry/runtime services en API-contracten.
Acceptatie: geselecteerde ondersteunde capabilityfamilies, meerdere kandidaten, onbekende
compatibiliteit, verlopen acquisitionplan, verkeerd digest, verboden remote code,
rollen, cancel/retry en browserjourney met echte persisted state.

### P03 — Gerichte kandidaatcontrole met echte uitvoering

P03A legt eerst het read-only preflightcontract vast voor typed invoer en actuele exacte
evidence. Zie [scope en verificatie](../quality/RC_P03_LAB_PREFLIGHT.md) en ADR-0054.
De persistente runner, worker-annulering en uitvoeringskwalificatie blijven vervolgstappen.

Een voorbereidende runtimecorrectie bindt review, probehistorie en annulering aan exacte
IDs en de geselecteerde node. Zie [scope en verificatie](../quality/RC_P02_RUNTIME_SELECTION.md).
Dit vervangt de onderstaande uitvoeringseisen voor Model Lab niet.

1. Leg typed run-contract vast voor de gekozen ondersteunde capabilityfamilies:
   exact candidate/artifact/runtime/node, input of immutable inputreferentie, limieten,
   timeout, queuebeleid en auditable aanleiding. Labtoegang is geen servicekey-escalatie.
2. Persistente toestand queued/running/succeeded/failed/cancelled; een procesrestart
   mag een onderbroken run niet als geslaagd markeren. Bounded CPU/GPU/payload/retention.
3. Gebruik scheduler en private worker; geen inline onbeperkte HTTP-inferentie of cloudfallback.
4. Leg werkelijke load/warm timings, outputmetadata, fouten, correlatie, sampled GPU-delta
   en onzekerheid vast. Een ontbrekende GPU-meting blijft onbekend.
5. Console voor kandidaatselectie, invoer, start/cancel, status, resultaat en geschiedenis;
   operationele beslissingen verwijzen naar bewijs, niet naar synthetische demo's.

Bestanden: nieuwe lab domain/service/routes/repository, worker/agent-adapter waar nodig,
Lab-workspace, API-client/types, migration en recoveryfingerprint.
Acceptatie: per capability success/validation/timeout/cancel, autorisatie, idempotent
startcontract, leasecleanup, restartreconciliation, payloadredactie, echte beperkte
GPU-run in P12. Unitfake is alleen contractbewijs, geen hardwarekwalificatie.

### P04 — Huidig model met één vervangkandidaat vergelijken

Geen algemeen experimentplatform: één gekozen huidig model en één kandidaat,
een kleine representatieve projectsuite, concurrency één en een expliciet tijd-/GPU-budget.
Hergebruik de bestaande opgeslagen evaluatie- en advisorcontracten. Brede modeltoernooien
en uitputtende benchmarkmatrices vallen buiten RC.

1. Immutable benchmarkdefinitie/suite/revisie, warmup, herhalingen, concurrency,
   absolute runtimegrens, resourcebudget en retention. Bounded persisted jobs via P03.
2. Meet load/warm latency, throughput, failure rate en resources; ondersteun alleen
   kwaliteitsmetrics die de gekozen suite werkelijk kan berekenen.
3. Bewaar volledige provenance: kandidaat, artifact, runtime/config, node/accelerator,
   driver, input/suite, pipeline/candidatepool, sampleaantal en mislukte cases.
4. Vergelijk expliciet geselecteerde stable/candidate-runs. Toon incomparability,
   critical regression, missing evidence, upgrade/reindex-impact en project fit.
5. Geen baseline bij naam raden, geen verschil als verbetering tonen bij onvergelijkbare
   inputs, en geen automatische promotie op een enkele score.

Bestanden: evaluation/benchmark domain/services, EvaluationWorkspace, AdvisorWorkspace,
nieuw runbeheer en tests. Acceptatie: handmatig narekenbare kleine fixtures, immutable
suite/run, gelijke-poolregels, regressieblokkade, ontbrekende samples, stop/resumebeleid,
browsercontrole van de exacte huidige/kandidaatselectie en echt P12-metingbewijs.

### P05 — Lifecycle, canary, rollback en migratie

Vastgesteld bij de hubreview van 2026-09-09: lifecycle commit/rollback wijzigen
momenteel het lifecycleobject en journaal; zij wisselen de actieve servingroute niet.
De afzonderlijke servingpromotie weigert een bestaande stable deployment. P05 vereist
daarom een expliciete adapter tussen het goedgekeurde lifecycleplan en de echte
CapabilityDeployment-route, met een atomische baselinecontrole en een snapshot van
de werkelijk terug te zetten deployment. Een geslaagde journaalovergang is geen
bewijs dat projectverzoeken het nieuwe model bereiken. Embeddingwissels blijven
afhankelijk van de bestaande migratie- en reindexvoorwaarden.

1. Eén beslisworkflow met huidige toestand, toegestane opvolging, vereiste lokale
   validatie/benchmarks, projectimpact, resources en exacte rollbacktarget.
2. Bind approval/preview aan actuele immutable evidence en target. Stale previews en
   concurrerende promoties weigeren; audit en stateovergang zijn atomair.
3. Canary telt uitsluitend identificeerbare echte observaties van het juiste deployment,
   tijdvenster en request. Dubbele, oude, vreemde of synthetische evidence kwalificeert niet.
4. Guided cancel/abort/rollback met betekenisvol resultaat, geen positieve defaults.
5. Migraties tonen actueel versus historie, embedding-space-identiteit, externe
   reindex/cutover-acknowledgement en recovery; gelijke dimensies bewijzen geen compatibiliteit.

Bestanden: lifecycle/migration-engine domain/services/routes en workspaces.
Acceptatie: evidence-spoof/replay, CAS-races, verkeerde deployment, critical regression,
cancel zonder mutation, failover/reconciliation, reindex-required, echte canary/rollback
in geïsoleerde stack. Bestaande veilige decommission/lifecyclechecks behouden.

### P06 — Nodes, scheduler en residency

1. Wizard met éénmalige enrollment, vervaldatum, veilige nodeconfig, inventory/heartbeat,
   protocolcheck en verklaarbare readiness. Geen publiek workerendpoint of geheime URL.
2. Nodedetail: stabiele identity, rollen/labels, eligibility, softwareversies, telemetry-age,
   storage, workloads/leases, diagnose en supported enable/disable/decommission.
3. Schedulerweergave: fysiek totaal, externe bezetting, ModelForge, reserve, pending
   reservations en werkelijk headroom; typed admit/defer/reject met evidence.
4. Residencyacties tonen idle/active/pinned, afhankelijkheden en effect. Weiger unload
   bij actieve leases; onderscheid API-acceptatie van geobserveerde workerrealisatie.

Bestanden: hardware/agent/scheduler/residency-services; bestaande App-nodesplitsing,
RuntimeWorkspace, gedeelde entiteitslinks. Acceptatie: stale/NVML-unknown, extern druk,
lease-races, dubbele enrollment, revoked nodekey, disabled node, protected unload,
invariantdelta, disposable identity teardown en browserjourneys.

### P07 — Operations, audit, diagnose en notificaties

1. Zoekbare auditgeschiedenis met actor/action/resource/outcome/time/correlation,
   stabiele paginering en ketenintegriteit; detail koppelt aan operationele gebeurtenis.
2. Cockpit groepeert aandacht op ernst en oorzaak: jobs, alerts, nodes, leases,
   storage, backups en scheduler. Hergebruik Self Check; geen extra muterende probe.
3. Typed diagnose koppelt storingen aan bewijs en lokale runbooks; stale, offline,
   unavailable en healthy zijn verschillende toestanden.
4. Eén extensibel notificationkanaal met routing/severitybeleid, begrensde retries,
   delivery-ID/status, testactie en P01-secretref. Nooit payloads/sleutels lekken.
5. SSRF-/redirect-/DNS-boundaries en deduplicatie gelden ook voor testleveringen.

Bestanden: audit/observability/self_check, OperationsWorkspace, SelfCheckPanel,
notification-adapter/domain/routes en migrations indien persistente deliveries.
Acceptatie: rolmatrix, filter/paginering, tamperdetectie, outagezonderlogout, duplicate
delivery, retry-exhaustion, secretredactie, gecontroleerde lokale ontvanger; geen
berichten naar echte derden zonder expliciete toestemming.

### P08 — Backup, recovery en updateplanning

1. Schedule, bestemming, retentie en encryptieref configureerbaar met preview/impact,
   consumentacknowledgement en audit; valideer restorebaarheid, niet alleen bestandsbestaan.
2. Retentionpreview toont welke recoveryketens/artifacts nodig blijven. Delete vereist
   dependencycheck en expliciete bevestiging.
3. Restorepreflight: exact pakket/schema, keys, backupintegriteit, statefingerprints,
   artifactavailability, maintenance, rollback/RTO/RPO en conflicts.
4. Updateplanner leest alleen vertrouwde releasemetadata en toont huidige/goedgekeurde
   versie, prerelease/stable, schema/protocol, notes, breaking impact, backupneed,
   provenance en exacte operatorstappen. Geen automatische deploymentexecutor.

Bestanden: recovery, release-domain, nieuw updateplan-service/API, RecoveryWorkspace
en update UI. Acceptatie: verkeerde key, tamper, ontbrekend artifact, partial backup,
stale preview, conflicting restore, mislukt updatefeed/ongeldige provenance, pre-0026
dumprestore en browserpreview/cancel. Onbekende releasecheck betekent nooit up-to-date.

### P09 — UX, quick jump en toegankelijkheid

1. Shared componentcontract voor entity identity, copy, table/detail, dialog/drawer,
   foutcode/correlatie, loading/empty/stale/offline en destructieve acties.
2. Quick Jump zoekt geautoriseerde capabilities/models/revisions/nodes/projects/
   deployments/backups/migrations/alerts; bounded query, keyboard en stabiele deeplinks.
3. Routegerichte cleanup van ad-hoc styles; geen cosmetische herbouw van werkende schermen.
   Stitch-input alleen als ontwerphulp; implementatie en gedrag blijven de waarheid.
4. Alle routes en essentiële dialogs in beide thema's op 1440/1280/1024/768/390.

Bestanden: gedeelde componenten/styles, CommandPalette, route/deeplinkhelpers en
afzonderlijke workspaces. Acceptatie: keyboard/focus trap/return, labels/contrast,
reduced motion, touch targets, geen color-only status, duplicate IDs, overflow,
clipping of onbereikbare acties; nul browserwarnings/errors.

### P10 — API-consistentie en performance

1. Inventariseer v1-pagination/filtering/errors/idempotency/empty success; behoud
   compatibiliteit en corrigeer alleen concrete clientproblemen.
2. Meet queryaantal, payloadgrootte, API-latency en renderkosten voor dashboard,
   projectdetail, capabilitydetail, audit/history en operationele lijsten.
3. Verwijder aangetoonde N+1 en onbegrensde reads; definieer paginering/retention,
   indexes en performancebudgetten vóór optimalisatie. Geen ongefundeerde snelheidsclaim.
4. Voeg regressiechecks toe voor representatieve grotere fixtures en scopelekkage.

Bestanden: specifieke query/repository/API-methoden, clienttypes, performanceharness.
Acceptatie: voor/na met identieke fixture, bounded payload/querygroei, p95 en foutpercentage,
geen autorisatieverlies, indexmigratieherstel indien nodig. Absolute productie-SLO's
worden alleen geclaimd na meting op de gekwalificeerde hardware.

### P11 — Eindcontrole security

1. Herzie auth, secret lifecycle, session/CSRF, CORS/CSP, credentialdomeinen, routepolicy,
   auditactor, acquisition SSRF/path/archive, notificaties en deserialisatie.
2. Valideer plausibele bevindingen; verhelp met negatieve/regressietests en onafhankelijke
   review. Een scannerresultaat alleen is geen bewijs van exploiteerbaarheid of oplossing.
3. Draai source dependency/secretchecks en leg het image-securitycontract vast.
   P15A voert de expliciete security-profile voor de vier bevroren images uit en
   controleert attestaties, scanner/DB-versheid en SBOM/provenance vóór P12 start.
4. Issue #24 met upstream-ongefixte imagebevindingen opnieuw toetsen op exact candidate;
   geen stilzwijgende verlenging van verlopen riskacceptatie.

Acceptatie: geen critical/hoge blocker; eventuele niet-blokkerende no-fix-risk heeft
exacte scope, eigenaar, verval en mitigatie. Elke codefix vernieuwt relevante checks;
definitieve bron/image-identiteit blijft aan evidence gebonden.

### P15A — Kandidaat bouwen vóór runtimekwalificatie

1. Bouw de vier kandidaatimages en het volledige installatiearchief vanuit exact
   gevalideerde bron. Leg image-IDs/digests, bron/mergebinding, schema/protocol en
   pakketmanifest vast vóór de geïsoleerde installaties en journeys beginnen.
2. Voer de expliciete vier-image-securitygate en Web-origin-acceptance uit; inspecteer
   SBOM/provenance en archivevolledigheid. Een source-only securityrun volstaat niet.
3. Bevries deze artifactset als input van P12–P14. Publiceer nog geen RC-tag of
   prerelease. Een rebuild of bronwijziging maakt nieuwe evidence nodig.

Dit is een afzonderlijke voorbereidende stap van P15, zonder afhankelijkheid van P14.
P15 publiceert uitsluitend de reeds gekwalificeerde artifactset; niet een nieuwe build
die de install-, consumer- of soakevidence ongeldig maakt.

### P12 — Geïsoleerde RC-stack

1. Canonieke Compose-projectie met unieke projectnaam, DB/Redis, volumes, ports,
   network, secrets, artifact/cachepaden en expliciete API-origin.
2. Machinecontrole weigert overlap met productie-identiteit, mounts of bindings.
   Bootstrap met tijdelijke eigen admin, geen gekopieerde productiesleutels.
3. Disposable `validation-canary` node met eigen persisted identity, `production_eligible=false`,
   private worker en begrensd GPU-budget; unmanaged workloads blijven observe-only.
4. Health/schema/protocol, enrollment, scheduleradmission en één werkelijke private
   inference bewijzen; cleanup via normale lifecycle en nauwkeurig benoemde testresources.

Acceptatie: inspecteer Compose/mounts/networks/identities vóór start; negatieve
overlaptest; productie-readiness vóór/na; bewaarde sandbox- en teardown-evidence.
Benodigd: beschikbaar Compose-host/GPU-venster, storage en bevoegdheden voor teststack.

### P13 — Echte consumentencertificatie

Scope 9 september: leg eerst de gekozen projecten en ondersteunde productiecapabilities
vast in het RC-supportmanifest. Onderstaande consumentchecks gelden voor die selectie;
bestaande productie-integraties mogen niet stilzwijgend worden uitgesloten. Ontbrekende
eigenaarfixtures blokkeren de betreffende certificatie/productieclaim, geen ongebruikte
capabilityfamilie als globale releasevoorwaarde. Ontwikkeling van consumentfeatures
valt buiten ModelForge. Iedere ondersteunde integratie houdt echte gateway- en kwaliteitschecks.

1. ExampleRAG: eigen RC-projectkey → capability → scheduler → worker → resultaat en
   zichtbare gatewayrequest/health; reindexbeleid expliciet, retrievalregressies opgelost
   in het eigenaarproject vóór kwaliteitsclaim.
2. ExampleVision: echte visionbinding en eigenaarfoto's; LAB blijft ongepromoveerd en
   `VISION_AUTO_ACCEPT_ENABLED=false`. Geen synthetische fixture als eigenaarbewijs.
3. OCR/ASR/overige capabilitykwalificatie gebruikt geschikte echte brondata, inclusief
   natuurlijke audio waar dat contract het vereist; provenance zonder onnodige privédata.
4. Keyexpiry/revoke, capacityfailure en clienttimeout testen zonder retry-dubbelwerk.

Acceptatie: trace van consument tot exact runtimeartifact, herhaalbare requests,
vastgelegde kwaliteitscriteria per eigenaar en retained result references. Ontbrekende
data of toegang blijft een concrete externe blocker; geen verzonnen certificatie.

### P14 — Integrale kwalificatie

1. Twaalf journeys uit onderstaande matrix uitvoeren op exact candidatepakket.
2. Races voor config, credentialrotatie, promotion, decommission, migration,
   backup/restore en updateplan: één winnaar of aantoonbaar veilige serialisatie.
3. Acht storingen: DB, Redis, nodeheartbeat, worker, NVML, artifact, credential,
   GPU-capaciteit. Bewijs typed failure, cleanup/recovery en afwezigheid van fallback.
4. Schone installatie, productiegevormde v1.2.1 én v1.2.2-upgrade, pre-migratiebackup,
   fingerprints en daadwerkelijke rollbackrestore; meet RTO en praktische RPO.
5. Minimaal 60 minuten representatieve soak met UI/read/inference/telemetry en veilige
   residency. Baseline/interval/eindmetingen: geheugen, errors, leases, pendingjobs,
   storage, DB, Redis, Agent en Worker. Onverklaarde groei blokkeert.

Acceptatie: scenario-manifest met bron/image/schema-ID, commands, timestamp, expected
en observed result, artifacts en reviewer. Skips hebben reden en blokkeren de betreffende
claim; een aggregaat groen kan een overgeslagen verplichte test niet verbergen.

### P15 — RC-artifacts en releasebesluit

1. Versienummers coherent op `v1.3.0-rc.1`, werkelijk Alembic-head en protocolcontract;
   changelog/install/upgrade/security/supportlimitations compleet.
2. Controleer de in P15A gebouwde API/Web/Agent/Worker, archive, SHA256SUMS, SBOM en
   provenance; PR-head, identieke mergeboom en OCI revision/digests moeten nog matchen.
3. Controleer dat installatie-, Web-origin- en P14-evidence precies die artifactset
   betreffen; geen localhostfallback, oude images of ongekwalificeerde rebuild.
4. Wijziging na kwalificatie heropent geraakte gates; een herbouwde image krijgt nieuwe
   evidence, ook bij dezelfde leesbare versienaam. Herhaal P15A en afhankelijke kwalificatie.
5. Pas na alle criteria: geannoteerde RC-tag op canonieke merge en Gitea-prerelease
   met exacte artifacts en limitations. Productiepromotie is geen impliciet vervolg.

Acceptatie: alle vereiste gaps VERIFIED, nul blockers, geldige evidencebindings,
reproduceerbaar artifactmanifest en volledige recovery-/consumer-/soak-evidence.

## 5. Volledige gapmapping

Ieder ID heeft één primaire pakketverantwoordelijke; genoemde aanvullende pakketten
leveren integratiebewijs. `VERIFIED` uit de historische ledger wordt niet teruggezet
zonder regressie; softwarebewijs wordt opnieuw gekwalificeerd op de RC-artifacts.

| Primair | Gap-ID's | Aanvullende kwalificatie |
| --- | --- | --- |
| P00 | RC-SEC-01, RC-SEC-02, RC-DEL-01, RC-DB-01 | P11/P14/P15 |
| P01 | RC-CFG-01, RC-CFG-02, RC-CFG-03, RC-AUTH-01, RC-AUTH-02 | P11/P14 |
| P02 | RC-CAP-01, RC-SUP-01 | P03/P12/P14 |
| P03 | RC-LAB-01 | P12/P14 |
| P04 | RC-LAB-02, RC-LAB-03 | P12/P14 |
| P05 | RC-LIF-01, RC-LIF-02 | P14 |
| P06 | RC-NOD-01, RC-NOD-02, RC-NOD-03, RC-SCH-01, RC-SCH-02 | P12/P14 |
| P07 | RC-OPS-01, RC-OPS-02, RC-OPS-03, RC-OPS-04, RC-OPS-05 | P11/P14 |
| P08 | RC-REC-01, RC-UPD-01, RC-UPD-02 | P14/P15 |
| P09 | RC-SEA-01, RC-UX-01, RC-UX-02, RC-UX-03, RC-UX-04 | P14 |
| P10 | RC-API-01, RC-API-02 | P14 |
| P11 | RC-SEC-03, RC-DEL-02 | P15 |
| P12 | RC-RC-01 | P14 |
| P13 | RC-PRJ-01, RC-PRJ-02, RC-PRJ-03, RC-CON-01, RC-CON-02 | P14; projectcode reeds PR #29 |
| P14 | RC-QUAL-01, RC-QUAL-02, RC-QUAL-03, RC-QUAL-04, RC-QUAL-05, RC-QUAL-06 | P15 |
| P15A | RC-REL-01, RC-REL-04 | P12/P14/P15 |
| P15 | RC-REL-02, RC-REL-03, RC-DOC-01 | Definitieve RC-beslissing |
| Buiten RC | RC-POST-01, RC-POST-02, RC-POST-03, RC-POST-04, RC-POST-05 | Alleen expliciete bestaande deferrals |

## 6. Journey-acceptatie

| Journey | Minimaal te bewaren bewijs | Eigenaar |
| --- | --- | --- |
| 1 Fresh install | Lege PG → bootstrap/login → gezonde Console uit exact archive | P12/P14 |
| 2 Enrollment | Tijdelijke node → inventory/telemetry → ready → decommission | P06/P12 |
| 3 Supply | Exact revision → quarantaine → verify → runtimecandidate | P02 |
| 4 Deploy | Candidate → schedulerbesluit → private worker → health | P03/P05/P06 |
| 5 Project ready | Aanmaak → bind → key → echte connectivity/inference → readiness | P13 |
| 6 Benchmark/compare | Persistente begrensde run → vergelijkbare stable/candidate-evidence | P04 |
| 7 Promotion cancel | Volledige impactpreview → cancel → ongewijzigde state | P05 |
| 8 Recovery preview | Werkelijke backup → integrity → compatible preflight | P08/P14 |
| 9 Decommission cancel | Dependencies → cancel → identity/node intact | P06 |
| 10 Configuration | Preview/diff → apply → echte ack → audit/rollback | P01 |
| 11 Diagnosis | Typed fout → correlatie/evidence → uitvoerbare runbookstap | P07 |
| 12 Mobile | Essentiële read/actionflows op 390px, beide thema's, keyboard/focus | P09 |

## 7. Verificatie en bewijsbeheer

Gebruik de gepinde repositorytoolchain. Lokale SQLite-tests kwalificeren geen PostgreSQL.
Een lokale `.env` of productiestartup mag nooit de bestemming van een destructieve test bepalen.

| Controle | Concrete uitvoering / artefact |
| --- | --- |
| Backend | In `backend`: `python -m ruff check src tests`, `python -m mypy src`, `python -m pytest -q` |
| Console | In `frontend`: `npm ci`, `npm test`, `npm run build` |
| Agent / Worker | In eigen map: Ruff, strikte mypy en pytest zoals backend |
| Clients | Gerichte Python-clienttests; `node --test clients/typescript/modelforge-client.test.mjs` |
| Platform / Compose | `scripts/check.ps1` of `scripts/check.sh`, synthetische configuratie en alle projections |
| Migraties | Geïsoleerde owner/runtime-PG, productiegevormde data, upgrade, toegestane downgrade, echte dump/restore |
| Managed | Full en security op exacte PR-head; expliciete image-security-run voor release |
| Roadmapdekking | `python scripts/rc_readiness.py`; sluitingscontrole met `--require-verified` |
| Browser | Echte test-API; route/thema/viewportmatrix plus mutatie/cancel/role/expiry en consoleloginspectie |
| Integratie | Onafhankelijke review, exact-head merge, `git diff` geteste bron tegenover merge leeg |
| Release | Exact archive/image acceptance, SBOM/digest/OCI-provenance, qualificationmanifest |

Bewijsrecord per pakket: doel/gap-ID, broncommit, PR/managedrun, testcase/command,
resultaat, environment/datareferentie, migrations, browsermatrix, bekende beperkingen
en rollback. Geen zelfbedachte hashes, tijden, GPUmetingen of default-success.

De roadmapcontrole valideert mapping, afhankelijkheden en ledgerstatussen. Een
volledig geverifieerde ledger is noodzakelijk maar bewijst op zichzelf geen release:
exacte artifacts, timestamps, hashes en externe kwalificatie worden afzonderlijk gecontroleerd.

## 8. Externe voorwaarden en beslispunten

Deze voorwaarden worden vroeg geïnventariseerd; ontbreken ervan blokkeert alleen
afhankelijke uitvoering. Geen fictieve fixtures gebruiken om een externe gate te sluiten.

| Voorwaarde | Nodig voor | Veilige voortgang zolang ontbrekend |
| --- | --- | --- |
| Afgeschermde Compose-host, storage en eigen secrets | P12/P14 | Projectie, overlapchecks en lokale contracttests |
| Beschikbaar GPU-budget/testvenster | P03/P04/P12–P14 | Workeradaptertests en scheduler-negatieve tests |
| Werkelijke ExampleRAG-suite en toegang eigenaarproject | P13 | Gateway-/clientcontracten, fixturemanifest |
| ExampleVision-eigenaarfoto's en kwaliteitscriteria | P13 | Visioncontract/negatieve tests; autoaccept uit |
| Natuurlijke ASR-data en geschikte OCR-inputs | Multimodale kwalificatie | Payloadgrenzen/provenance; geen kwaliteitsclaim |
| Provider-/rootkeybesluit voor secrets, evt. OIDC-config | P01 | ADR en offline adaptertests zonder echte credentials |
| Exacte image-build/scanner-capaciteit | P11/P15 | Sourcegates en releasecontracttests |
| Expliciete productiepromotie | Buiten RC-programma | RC blijft geïsoleerd; geen stable deployment |

## 9. Uitvoeringsregister

| Stap | Status | Bewijs / volgende actie |
| --- | --- | --- |
| Baseline PR #29 | VERIFIED als functionele projecttranche | Run 9263, merge `9b61f23`; echte consumerjourney open |
| P00 inventarisatie en roadmap | IMPLEMENTED, integratiecontrole loopt | 17 pakketten; alle 60 ledger-ID's uniek gekoppeld; 37 validatortests; onafhankelijke review |
| P00 hardwaretestisolatie | IMPLEMENTED, integratiecontrole loopt | Echte HTTP-stack met geïsoleerde lifespan; ambient databaseconnecties expliciet verboden |
| P00 canary-bewijsintegriteit | IMPLEMENTED, integratiecontrole loopt | ADR 0051; alleen expliciete LAB-rehearsal; legacy READY buiten die scope geblokkeerd; Console-synthese verwijderd |
| P01–P15 | PLANNED | Afhankelijkheden en exits hierboven; niet geclaimd als afgerond |

Na ieder geïntegreerd pakket wordt dit register bijgewerkt. Nieuwe bevindingen krijgen
een verantwoordelijke en acceptatiecriterium; ze verdwijnen niet in een algemene
restpuntenlijst. De eindrapportage noemt afzonderlijk: implemented, verified, qualified,
published en deployed.

Lokale tranchecontrole: 127 gecombineerde backendtests geslaagd (hardware, lifecycle,
autorisatie en roadmapvalidator). Onafhankelijke containmentreview zonder nieuwe bevindingen.
Browsercontrole met geïsoleerde SQLite-fixture bevestigt een actieve canary, onbekende p95,
zichtbaar ontbrekend gezaghebbend bewijs en afwezigheid van synthetische invoerknoppen.
Dit sluit P00 als geheel of P05 niet: echte gatewaymetingen en de overige security-/databasegates
blijven vereist. De managed validatie en merge worden afzonderlijk vastgelegd.
