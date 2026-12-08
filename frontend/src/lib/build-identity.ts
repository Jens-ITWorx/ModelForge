import type { PublicRelease } from "./api";

export type BuildStamp = Readonly<{
  version: string | null;
  source_commit: string | null;
  built_at: string | null;
}>;

export type BuildIdentityState = "aligned" | "mismatch" | "unverified" | "unavailable";

export type BuildIdentityComparison = {
  state: BuildIdentityState;
  message: string;
};

function sameCommit(left: string, right: string): boolean {
  const shorter = left.length <= right.length ? left : right;
  const longer = left.length <= right.length ? right : left;
  return longer.startsWith(shorter);
}

/**
 * Compare only identities that both running artifacts explicitly state. A missing stamp is
 * intentionally "unverified", never silently treated as compatible.
 */
export function compareBuildIdentity(web: BuildStamp, api: PublicRelease | null): BuildIdentityComparison {
  if (!api) return { state: "unavailable", message: "API-buildidentiteit is nog niet beschikbaar." };
  if (!web.source_commit || !web.version) return {
    state: "unverified",
    message: "Deze console is lokaal of zonder release-stempel gebouwd; vergelijking met de API is niet mogelijk.",
  };
  if (!api.source_commit) return {
    state: "unverified",
    message: "De API publiceert geen source SHA; de console/API-combinatie is niet verifieerbaar.",
  };
  if (web.version !== api.version || !sameCommit(web.source_commit, api.source_commit)) return {
    state: "mismatch",
    message: "Console en API komen uit verschillende builds. Gebruik deze combinatie niet als releasebewijs.",
  };
  return { state: "aligned", message: "Console en API rapporteren dezelfde versie en source SHA." };
}

export function shortBuildIdentity(value: string | null | undefined): string {
  if (!value) return "UNKNOWN";
  return value.length > 12 ? `${value.slice(0, 12)}…` : value;
}
