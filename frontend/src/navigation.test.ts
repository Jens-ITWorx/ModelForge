import { describe, expect, it } from "vitest";
import { advancedNavigation, navigation, navigationGroups } from "./navigation";

describe("user-facing navigation contract", () => {
  it("keeps every existing technical deep link reachable exactly once", () => {
    const routes = [
      "overview", "models", "projects", "discover", "advanced", "nodes", "runtime", "capabilities",
      "evaluation", "recommendations", "lifecycle", "migrations", "operations", "portfolio", "recovery",
      "configuration", "lab",
    ];
    expect(navigation.map(({ key }) => key).sort()).toEqual(routes.sort());
    expect(new Set(navigation.map(({ key }) => key)).size).toBe(navigation.length);
  });

  it("keeps exactly five everyday entries in the permanent sidebar", () => {
    const visibleItems = navigationGroups.flatMap((group) => navigation.filter((item) => item.group === group));
    expect(navigationGroups).toEqual(["Beheer"]);
    expect(visibleItems.map(({ key }) => key)).toEqual(["overview", "projects", "models", "discover", "advanced"]);
    expect(visibleItems.map(({ label }) => label)).toEqual(["Overzicht", "Projecten", "Modellen", "Updates", "Geavanceerd"]);
  });

  it("moves technical work behind the advanced hub without deleting routes", () => {
    expect(advancedNavigation.length).toBeGreaterThan(0);
    expect(advancedNavigation.every((item) => item.advanced)).toBe(true);
    expect(advancedNavigation.some((item) => item.key === "configuration")).toBe(true);
    expect(advancedNavigation.some((item) => item.key === "lifecycle")).toBe(true);
    expect(advancedNavigation.some((item) => item.key === "migrations")).toBe(true);
    expect(advancedNavigation.some((item) => item.key === "portfolio")).toBe(true);
  });
});
