/// <reference types="vite/client" />

declare module "virtual:modelforge-build-provenance" {
  export const buildProvenance: Readonly<{
    schema_version: 1;
    target: "modelforge-web";
    api_base_url: string;
    binding_sha256: string;
  }>;
  export const buildStamp: Readonly<{
    version: string | null;
    source_commit: string | null;
    built_at: string | null;
  }>;
}
