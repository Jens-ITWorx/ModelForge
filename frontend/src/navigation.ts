import {
  Activity, Boxes, Cpu, DatabaseBackup, FlaskConical, Gauge, GitBranch, GitCompare,
  Lightbulb, Network, Search, Settings2, ShieldCheck, Siren, SlidersHorizontal,
} from "lucide-react";

export type RouteKey =
  | "overview" | "models" | "projects" | "discover" | "advanced" | "nodes" | "runtime"
  | "capabilities" | "evaluation" | "recommendations" | "lifecycle" | "migrations"
  | "operations" | "portfolio" | "recovery" | "configuration" | "lab";

export type NavGroup = "Beheer" | "Geavanceerd";

export type NavItem = {
  key: RouteKey;
  group: NavGroup;
  label: string;
  shortDescription: string;
  description: string;
  keywords: string[];
  icon: typeof Gauge;
  implemented: boolean;
  advanced?: boolean;
};

/**
 * The primary shell deliberately exposes exactly the five things a day-to-day user needs.
 * Technical work remains addressable through Geavanceerd, stable deep links and the command palette.
 */
export const navigation: NavItem[] = [
  { key: "overview", group: "Beheer", label: "Overzicht", icon: Gauge, implemented: true,
    shortDescription: "Wat werkt en wat aandacht nodig heeft",
    description: "Een eenvoudig overzicht van projecten, actieve modellen en concrete acties.",
    keywords: ["overview", "health", "status", "overzicht", "problemen", "models"] },
  { key: "projects", group: "Beheer", label: "Projecten", icon: GitBranch, implemented: true,
    shortDescription: "AI-taken en actieve modellen per project",
    description: "Beheer per project welke AI-taken actief zijn, welk model ze uitvoert en wat aandacht nodig heeft.",
    keywords: ["projects", "modellen", "ai taken", "credentials", "consumers", "clients"] },
  { key: "models", group: "Beheer", label: "Modellen", icon: Boxes, implemented: true,
    shortDescription: "Beschikbare, gebruikte en opruimbare modellen",
    description: "Beheer modellen vanuit gebruik, opslag, updates en projectimpact; technische details blijven secundair.",
    keywords: ["models", "modellen", "storage", "versions", "installed", "unused", "cleanup"] },
  { key: "discover", group: "Beheer", label: "Updates", icon: Search, implemented: true,
    shortDescription: "Updates en betere kandidaten beoordelen",
    description: "Bekijk updates en zoek mogelijke vervangers zonder het actieve model automatisch te wijzigen.",
    keywords: ["search", "updates", "hugging face", "replacement", "candidate", "nieuw model"] },
  { key: "advanced", group: "Beheer", label: "Geavanceerd", icon: Settings2, implemented: true,
    shortDescription: "Technisch beheer en bewijs",
    description: "Open technische ModelForge-functies wanneer je ze bewust nodig hebt.",
    keywords: ["advanced", "technical", "geavanceerd", "beheer", "evidence", "audit"] },

  { key: "capabilities", group: "Geavanceerd", label: "Modelrouting & koppelingen", icon: Network, implemented: true, advanced: true,
    shortDescription: "Technische modelroutes en applicatiekoppelingen",
    description: "Beheer vaste AI-taakcontracten, routes en technische applicatiekoppelingen.",
    keywords: ["capabilities", "deployments", "gateway", "contracts", "routing"] },
  { key: "runtime", group: "Geavanceerd", label: "Uitvoering & runtime", icon: Activity, implemented: true, advanced: true,
    shortDescription: "Hoe modellen technisch worden uitgevoerd",
    description: "Runtimeprofielen, compatibiliteitscontroles en technische uitvoeringsinstellingen.",
    keywords: ["runtime", "profiles", "compatibility", "probes", "workers"] },
  { key: "lab", group: "Geavanceerd", label: "Model Lab", icon: FlaskConical, implemented: true, advanced: true,
    shortDescription: "Preflight en benchmarks voor LAB-kandidaten",
    description: "Controleer een kandidaat of voer een vaste LAB-prestatietest uit zonder productieroutes te wijzigen.",
    keywords: ["lab", "preflight", "benchmark", "candidate", "test input", "model test"] },
  { key: "evaluation", group: "Geavanceerd", label: "Vergelijkingen", icon: GitCompare, implemented: true, advanced: true,
    shortDescription: "Huidig model tegenover kandidaat",
    description: "Vergelijk kwaliteit en prestaties van het actieve model met een kandidaat.",
    keywords: ["benchmarks", "comparison", "quality", "current model", "candidate"] },
  { key: "recommendations", group: "Geavanceerd", label: "Technisch advies", icon: Lightbulb, implemented: true, advanced: true,
    shortDescription: "Advies op basis van testresultaten",
    description: "Bekijk technische aanbevelingen en blokkeringen op basis van beschikbare testresultaten.",
    keywords: ["recommendations", "fit", "evidence", "advice", "model"] },
  { key: "lifecycle", group: "Geavanceerd", label: "Rollout & rollback", icon: ShieldCheck, implemented: true, advanced: true,
    shortDescription: "Gecontroleerd activeren of terugzetten",
    description: "Beheer goedkeuring, canary, omschakeling en rollback van actieve modellen.",
    keywords: ["approval", "promotion", "canary", "rollback", "switch model"] },
  { key: "migrations", group: "Geavanceerd", label: "Migraties & herindexering", icon: GitCompare, implemented: true, advanced: true,
    shortDescription: "Data aanpassen bij incompatibele modelwissels",
    description: "Beheer herindexering en datamigraties wanneer een nieuw model incompatibele data maakt.",
    keywords: ["reindex", "embedding", "backfill", "cutover", "migration"] },
  { key: "nodes", group: "Geavanceerd", label: "Hardware", icon: Cpu, implemented: true, advanced: true,
    shortDescription: "GPU's, compute en live metingen",
    description: "Beheer compute-nodes en bekijk GPU-, geheugen- en beschikbaarheidsmetingen.",
    keywords: ["compute", "gpu", "gpu_node", "vram", "telemetry", "nodes", "hardware"] },
  { key: "operations", group: "Geavanceerd", label: "Systeemstatus", icon: Siren, implemented: true, advanced: true,
    shortDescription: "Storingen, waarschuwingen en capaciteit",
    description: "Technische waarschuwingen, incidenten, prestatiedoelen en capaciteitsgeschiedenis.",
    keywords: ["alerts", "incidents", "slo", "capacity", "history", "audit"] },
  { key: "portfolio", group: "Geavanceerd", label: "Portfolio-bronnen", icon: GitBranch, implemented: true, advanced: true,
    shortDescription: "Bronwaarnemingen en projectkoppelingen",
    description: "Bekijk repositoryclassificatie, runtimewaarnemingen, projectkoppelingen en openstaande head-review.",
    keywords: ["portfolio", "source", "repository", "reconciliation", "gitea", "head review"] },
  { key: "recovery", group: "Geavanceerd", label: "Back-ups", icon: DatabaseBackup, implemented: true, advanced: true,
    shortDescription: "Back-up en herstel van ModelForge",
    description: "Controleer back-updekking, hersteltests en heropbouw van lokale modelbestanden.",
    keywords: ["backup", "restore", "rpo", "rto", "disaster recovery"] },
  { key: "configuration", group: "Geavanceerd", label: "Instellingen", icon: SlidersHorizontal, implemented: true, advanced: true,
    shortDescription: "Technische platforminstellingen",
    description: "Beheer platforminstellingen, secrets, notificatievoorkeuren en wijzigingen die een herstart vereisen.",
    keywords: ["settings", "configuration", "environment", "secrets", "restart", "notifications"] },
];

export const navigationGroups: NavGroup[] = ["Beheer"];
export const advancedNavigation = navigation.filter((item) => item.advanced);
