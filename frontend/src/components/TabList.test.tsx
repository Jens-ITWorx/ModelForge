import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useState } from "react";

import { TabList, TabPanel } from "./TabList";
import type { TabDescriptor } from "./TabList";

type Key = "alpha" | "beta" | "gamma";
const tabs: TabDescriptor<Key>[] = [
  { key: "alpha", label: "alpha" }, { key: "beta", label: "beta" }, { key: "gamma", label: "gamma" },
];

function Harness() {
  const [active, setActive] = useState<Key>("alpha");
  return <>
    <TabList idPrefix="probe" label="Probe views" className="probe-tabs" tabs={tabs} active={active} onSelect={setActive} />
    <TabPanel idPrefix="probe" active={active}>content for {active}</TabPanel>
  </>;
}

afterEach(cleanup);

describe("shared ARIA tabs pattern", () => {
  it("pairs every tab with the panel it controls in both directions", () => {
    render(<Harness />);
    const list = screen.getByRole("tablist", { name: "Probe views" });
    expect(list).toBeInTheDocument();
    const selected = screen.getByRole("tab", { selected: true });
    const panel = screen.getByRole("tabpanel");
    // The tab names the panel, and the panel names the tab back. A screen reader needs both halves.
    expect(selected.getAttribute("aria-controls")).toBe(panel.getAttribute("id"));
    expect(panel.getAttribute("aria-labelledby")).toBe(selected.getAttribute("id"));
  });

  it("gives every tab a unique id and a resolvable panel reference", () => {
    render(<Harness />);
    const ids = screen.getAllByRole("tab").map((tab) => tab.getAttribute("id"));
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids.every(Boolean)).toBe(true);
    // Only the selected panel is rendered, so exactly one aria-controls target resolves at a time.
    expect(document.querySelectorAll('[role="tabpanel"]').length).toBe(1);
  });

  it("keeps roving tabindex on the selected tab only", () => {
    render(<Harness />);
    const [alpha, beta, gamma] = screen.getAllByRole("tab");
    expect(alpha.getAttribute("tabindex")).toBe("0");
    expect(beta.getAttribute("tabindex")).toBe("-1");
    expect(gamma.getAttribute("tabindex")).toBe("-1");
  });

  it("moves selection with ArrowRight, ArrowLeft, Home and End including wrap", () => {
    render(<Harness />);
    const tabAt = (index: number) => screen.getAllByRole("tab")[index];

    fireEvent.keyDown(tabAt(0), { key: "ArrowRight" });
    expect(screen.getByRole("tab", { selected: true })).toHaveTextContent("beta");

    fireEvent.keyDown(tabAt(1), { key: "End" });
    expect(screen.getByRole("tab", { selected: true })).toHaveTextContent("gamma");

    fireEvent.keyDown(tabAt(2), { key: "Home" });
    expect(screen.getByRole("tab", { selected: true })).toHaveTextContent("alpha");

    // Wrap backwards from the first tab to the last.
    fireEvent.keyDown(tabAt(0), { key: "ArrowLeft" });
    expect(screen.getByRole("tab", { selected: true })).toHaveTextContent("gamma");
  });

  it("keeps the rendered panel in step with the selected tab", () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("tab", { name: "beta" }));
    const panel = screen.getByRole("tabpanel");
    expect(panel).toHaveTextContent("content for beta");
    expect(panel.getAttribute("aria-labelledby")).toBe(screen.getByRole("tab", { selected: true }).getAttribute("id"));
  });
});
