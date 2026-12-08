import { describe, expect, it } from "vitest";

import { compareBuildIdentity } from "./build-identity";

describe("build identity comparison", () => {
  it("flags a console/API source mismatch even when their version happens to match", () => {
    expect(compareBuildIdentity(
      { version: "1.2.3", source_commit: "e472d444dd007f22db9f2eac0b97e4e97d0a2993", built_at: null },
      { name: "ModelForge", version: "1.2.3", source_commit: "dfec816", compatibility: { schema_revision: "0032", supported_schema_revisions: ["0032"], agent_protocol_version: 1, supported_agent_protocol_versions: [1], minimum_upgrade_source: "v1.0.0", minimum_postgres_major: 16 } },
    )).toMatchObject({ state: "mismatch" });
  });

  it("does not call an unstamped local console compatible", () => {
    expect(compareBuildIdentity(
      { version: null, source_commit: null, built_at: null },
      { name: "ModelForge", version: "1.2.3", source_commit: "dfec816" },
    )).toMatchObject({ state: "unverified" });
  });

  it("accepts the API's shortened source SHA only when it is a prefix of the console SHA", () => {
    expect(compareBuildIdentity(
      { version: "1.2.3", source_commit: "e472d444dd007f22db9f2eac0b97e4e97d0a2993", built_at: null },
      { name: "ModelForge", version: "1.2.3", source_commit: "e472d44" },
    )).toMatchObject({ state: "aligned" });
  });
});
