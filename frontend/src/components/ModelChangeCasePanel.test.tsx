import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import type { ProjectRequirementView, ProjectWorkspaceView } from "../model-management-types";
import { ModelChangeCasePanel } from "./ModelChangeCasePanel";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("loads the open case by binding instead of searching only the first project page", async () => {
  const project = { key: "examplerag", name: "ExampleRAG", active: true } as ProjectWorkspaceView;
  const requirement = { id: "binding-42", capability: "rag.embedding@1", deprecated: false } as ProjectRequirementView;
  const lookup = vi.spyOn(api, "openModelChangeForBinding").mockResolvedValue({ items: [], total: 0 });
  const broadList = vi.spyOn(api, "modelChanges");

  render(<ModelChangeCasePanel
    project={project}
    requirement={requirement}
    role="viewer"
    onNavigate={() => undefined}
  />);

  await screen.findByText("Alleen een operator kan een modelwijziging starten.");
  await waitFor(() => expect(lookup).toHaveBeenCalledWith("examplerag", "binding-42"));
  expect(broadList).not.toHaveBeenCalled();
});
