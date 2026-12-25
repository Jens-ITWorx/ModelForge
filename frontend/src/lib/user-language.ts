import type { ModelChangeStatus, ProjectHealth } from "../model-management-types";

const CAPABILITIES: Record<string, { label: string; purpose: string }> = {
  "rag.embedding@1": { label: "Tekst zoeken", purpose: "Zet tekst om in betekenisvolle vectoren voor zoeken en RAG." },
  "rag.reranking@1": { label: "Zoekresultaten ordenen", purpose: "Sorteert gevonden resultaten opnieuw zodat de beste bovenaan staan." },
  "document.ocr@1": { label: "Documenten lezen", purpose: "Leest tekst uit afbeeldingen en gescande documenten." },
  "vision.embedding@1": { label: "Afbeeldingen begrijpen en zoeken", purpose: "Maakt afbeeldingen vergelijkbaar voor visueel zoeken en herkenning." },
  "speech.transcription@1": { label: "Spraak naar tekst", purpose: "Zet gesproken audio om in tekst." },
  "assistant.general@1": { label: "Assistent", purpose: "Beantwoordt vragen en voert gesprekken in gewone taal." },
  "assistant.fast@1": { label: "Assistent snel", purpose: "Geeft korte antwoorden en functieaanroepen snel op een kleiner taalmodel." },
  "assistant.general@2": { label: "Assistent algemeen", purpose: "Beantwoordt vragen, schrijft en vat samen, ook met functieaanroepen." },
  "assistant.creative@1": { label: "Assistent creatief", purpose: "Schrijft creatieve teksten voor één aangewezen project, zonder functieaanroepen." },
  "assistant.code@1": { label: "Assistent code", purpose: "Helpt bij code en scripts, ook met functieaanroepen." },
  "assistant.ops@1": { label: "Beheerassistent", purpose: "Helpt bij beheer- en operationele vragen." },
  "creative.resource@1": { label: "Creatief werk op GPU", purpose: "Reserveert GPU-capaciteit voor beeld- en mediageneratie." },
  "creative.cpu.resource@1": { label: "Creatief werk op CPU", purpose: "Reserveert CPU-capaciteit voor beeld- en mediageneratie." },
};

const STATE_LABELS: Record<string, string> = {
  healthy: "Werkt goed", ready: "Klaar voor gebruik", ready_on_demand: "Klaar wanneer nodig",
  stable: "Actief", active: "Actief", online: "Online", completed: "Klaar", verified: "Gecontroleerd",
  approved: "Goedgekeurd", candidate: "Te testen", discovered: "Gevonden", downloading: "Wordt gedownload",
  quarantined: "Wacht op controle", testing: "Wordt getest", standby: "Stand-by", deprecated: "Wordt uitgefaseerd",
  archived: "Gearchiveerd", rejected: "Afgewezen", incompatible: "Niet compatibel",
  security_blocked: "Geblokkeerd door beveiliging", license_blocked: "Geblokkeerd door licentie",
  unavailable: "Niet beschikbaar", degraded: "Werkt beperkt", failed: "Mislukt", missing: "Ontbreekt",
  unknown: "Onbekend", unverified: "Nog niet gecontroleerd", remote: "Nog niet lokaal opgeslagen",
  local: "Lokaal opgeslagen", production: "Productie", lab: "Testomgeving", evaluation: "Evaluatie",
  shadow: "Meedraaiende test", stale: "Mogelijk verouderd",
  pending: "In afwachting", blocked: "Geblokkeerd", incomplete: "Niet volledig ingesteld", inactive: "Inactief",
  not_deployed: "Niet in gebruik", deployed: "In gebruik", running: "Actief", idle: "Inactief", busy: "Bezig",
};

const PROJECT_HEALTH: Record<ProjectHealth, string> = {
  healthy: "In orde", attention: "Aandacht nodig", blocked: "Geblokkeerd",
  incomplete: "Niet volledig ingesteld", unavailable: "Tijdelijk niet beschikbaar",
};

const CHANGE_STATUS: Record<ModelChangeStatus, string> = {
  searching: "Kandidaat zoeken", found: "Gevonden", source_checked: "Bron gecontroleerd",
  downloaded: "Gedownload", ready_to_test: "Klaar om te testen", tested: "Getest",
  comparison_available: "Vergelijking beschikbaar", migration_required: "Migratie nodig",
  ready_to_activate: "Klaar om te activeren", active: "Actief", checked: "Gecontroleerd",
  rolled_back: "Teruggerold", rejected: "Afgewezen",
};

const BLOCKERS: Array<[RegExp, string, string]> = [
  [/No healthy stable deployment is available/i, "Er is nog geen werkend model actief voor deze taak.", "Model kiezen"],
  [/Issue an active scoped credential/i, "De applicatie heeft nog geen geldige toegangssleutel.", "Applicatietoegang instellen"],
  [/Verify the credential through the gateway/i, "De verbinding met de applicatie moet opnieuw worden gecontroleerd.", "Verbinding controleren"],
  [/Complete a capability request/i, "Voer één echte test uit om te bevestigen dat deze taak werkt.", "Functionele test uitvoeren"],
  [/Project, binding or contract is inactive/i, "Deze koppeling staat uit en kan daarom niet gebruikt worden.", "Projectinstellingen openen"],
  [/planning binding requires its separate experiment workflow/i, "Deze koppeling is alleen voor testen en is nog niet de actieve versie.", "Testworkflow openen"],
  [/Stable deployment model provenance is incomplete/i, "ModelForge kan niet volledig aantonen welk exact model actief is. Controleer de modelgegevens.", "Modelgegevens controleren"],
];

/** Turns a thrown cause into one Dutch sentence an operator can act on. */
export function userErrorMessage(cause: unknown, fallback: string): string {
  if (!(cause instanceof Error)) return fallback;
  const status = (cause as { status?: unknown }).status;
  if (cause instanceof TypeError || /failed to fetch|networkerror|load failed/i.test(cause.message)) return "De ModelForge-API is niet bereikbaar. Controleer of de server draait.";
  if (status === 401) return "Je sessie is niet meer geldig. Meld opnieuw aan.";
  if (status === 403) return "Je rol heeft geen toegang tot deze gegevens.";
  if (typeof status === "number" && status >= 500) return `De server kon de gegevens niet leveren (fout ${status}).`;
  return cause.message || fallback;
}

export function capabilityLabel(value: string): string {
  return CAPABILITIES[value]?.label ?? value.replace(/@\d+$/, "").replaceAll(".", " ");
}
export function capabilityPurpose(value: string): string {
  return CAPABILITIES[value]?.purpose ?? "Een AI-taak die dit project via ModelForge gebruikt.";
}
export function stateLabel(value?: string | null): string {
  if (!value) return "Onbekend";
  return STATE_LABELS[value.toLowerCase()] ?? value.replaceAll("_", " ");
}
export function blockerLabel(value: string): string {
  return BLOCKERS.find(([pattern]) => pattern.test(value))?.[1] ?? value;
}
export function blockerAction(value: string): string {
  return BLOCKERS.find(([pattern]) => pattern.test(value))?.[2] ?? "Probleem bekijken";
}
export function projectHealthLabel(value: ProjectHealth): string { return PROJECT_HEALTH[value]; }
export function modelChangeStatusLabel(value: ModelChangeStatus): string { return CHANGE_STATUS[value]; }
export function environmentLabel(value?: string | null): string {
  if (!value) return "Niet ingesteld";
  if (value.toLowerCase() === "production") return "Productie";
  if (value.toLowerCase() === "staging") return "Staging";
  if (value.toLowerCase() === "development") return "Ontwikkeling";
  return value.replaceAll("_", " ");
}
export function lifecycleLabel(value: string): string { return stateLabel(value); }
export function hardwareFitLabel(value?: string | null): string {
  const normalized = value?.toLowerCase() ?? "unknown";
  if (["roomy", "ample", "fits_well", "comfortable"].includes(normalized)) return "Past ruim";
  if (["fit", "fits", "compatible", "pass"].includes(normalized)) return "Past";
  if (["tight", "marginal", "close"].includes(normalized)) return "Krap";
  if (["no_fit", "does_not_fit", "blocked", "incompatible"].includes(normalized)) return "Past niet";
  return "Nog niet berekend";
}
export function gateLabel(value?: string | null): string {
  if (value === "clear") return "Geen bekend probleem";
  if (value === "blocked") return "Geblokkeerd";
  return "Controleren";
}
export function comparisonVerdictLabel(value?: string | null): string {
  const normalized = value?.toUpperCase() ?? "";
  if (normalized === "PROMOTION_ELIGIBLE") return "Duidelijke verbetering";
  if (normalized === "PROMOTION_NOT_RECOMMENDED") return "Niet aanbevolen";
  if (normalized === "KEEP_CURRENT") return "Nauwelijks voordeel — huidig model behouden";
  if (normalized === "KEEP_CURRENT_EMBEDDING_ADD_RERANKER_CANDIDATE") return "Verbetering mogelijk zonder embeddingwissel";
  return "Meer bewijs nodig";
}
export function shortIdentity(value?: string | null): string {
  if (!value) return "Niet beschikbaar";
  return value.length > 14 ? `${value.slice(0, 12)}…` : value;
}
