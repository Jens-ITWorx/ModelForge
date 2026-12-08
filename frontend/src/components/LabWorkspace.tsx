import { useState } from "react";
import type { OperatorIdentity } from "../lib/api";
import { TabList, TabPanel } from "./TabList";
import type { TabDescriptor } from "./TabList";
import { LabPreflightWorkspace } from "./LabPreflightWorkspace";
import { LabExecutionWorkspace } from "./LabExecutionWorkspace";
import { BenchmarkWorkspace } from "./BenchmarkWorkspace";

type LabView = "preflight" | "execution" | "benchmarks";
const tabs: TabDescriptor<LabView>[] = [
  { key: "preflight", label: "Request preflight" },
  { key: "execution", label: "Operator execution" },
  { key: "benchmarks", label: "Performance benchmarks" },
];

export function LabWorkspace({ role = "viewer" }: { role?: OperatorIdentity["role"] }) {
  const [view, setView] = useState<LabView>("preflight");
  return <div className="lab-workspace">
    <TabList idPrefix="lab" label="Model Lab views" className="lab-tabs" tabs={tabs} active={view} onSelect={setView} />
    <TabPanel idPrefix="lab" active={view} className="lab-tabpanel">
      <div hidden={view !== "preflight"}><LabPreflightWorkspace role={role} /></div>
      <div hidden={view !== "execution"}><LabExecutionWorkspace role={role} active={view === "execution"} /></div>
      <div hidden={view !== "benchmarks"}><BenchmarkWorkspace role={role} active={view === "benchmarks"} /></div>
    </TabPanel>
  </div>;
}
