import { describe, expect, it } from "vitest";

import { capabilityLabel, capabilityPurpose } from "./user-language";

describe("chat capability labels", () => {
  it.each([
    ["assistant.fast@1", "Assistent snel"],
    ["assistant.general@2", "Assistent algemeen"],
    ["assistant.creative@1", "Assistent creatief"],
    ["assistant.code@1", "Assistent code"],
  ])("labels %s as %s with a Dutch purpose", (key, label) => {
    expect(capabilityLabel(key)).toBe(label);
    expect(capabilityPurpose(key)).not.toBe("Een AI-taak die dit project via ModelForge gebruikt.");
  });

  it("keeps the planned general@1 label", () => {
    expect(capabilityLabel("assistant.general@1")).toBe("Assistent");
  });
});
