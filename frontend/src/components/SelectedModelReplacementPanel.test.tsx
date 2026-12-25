import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api, clearOperatorCredential, setOperatorCredential } from "../lib/api";
import type { SelectedModelReplacementPreview } from "../types";
import { SelectedModelReplacementPanel } from "./SelectedModelReplacementPanel";
const preview: SelectedModelReplacementPreview = {
  comparison_id: "comparison", capability_contract_id: "contract", current_deployment_id: "current", candidate_deployment_id: "candidate", route_generation: 7, same_embedding_space: false,
  affected_bindings: [{ project_binding_id: "binding-one", project_id: "one", project_name: "Documents", comparison_id: "comparison", comparison_status: "completed", eligible: true }, { project_binding_id: "binding-two", project_id: "two", project_name: "Search", comparison_id: null, comparison_status: null, eligible: false }],
  production_approvals: [], blockers: [{ code: "COMPARISON_REQUIRED", message: "Complete a comparison for Search.", project_binding_id: "binding-two" }], selection: null, production_validation_required: "SATISFIED", production_promotion_performed: false,
};
beforeEach(() => { setOperatorCredential("preview-test"); vi.spyOn(api, "selectedModelReplacementPreview").mockResolvedValue(preview); });
afterEach(() => { cleanup(); clearOperatorCredential(); vi.restoreAllMocks(); });
it("shows every impacted project, route generation, reindex boundary and actionable blockers", async () => {
  render(<SelectedModelReplacementPanel comparisonId="comparison" onClose={vi.fn()} />);
  await screen.findByText("Documents");
  expect(screen.getByText("Search")).toBeInTheDocument();
  expect(screen.getByText("7")).toBeInTheDocument();
  expect(screen.getByText(/gecontroleerde herindexering en een overschakeling van index\/profiel/)).toBeInTheDocument();
  expect(screen.getByText(/Complete a comparison for Search/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /promote|replace model|approve/i })).not.toBeInTheDocument();
});
it("discards a prior comparison response after selection changes", async () => {
  let resolve!: (value: SelectedModelReplacementPreview) => void;
  vi.mocked(api.selectedModelReplacementPreview).mockReturnValueOnce(new Promise((done) => { resolve = done; })).mockResolvedValueOnce({ ...preview, comparison_id: "new", current_deployment_id: "new-current", affected_bindings: [] });
  const view = render(<SelectedModelReplacementPanel comparisonId="comparison" onClose={vi.fn()} />);
  view.rerender(<SelectedModelReplacementPanel comparisonId="new" onClose={vi.fn()} />);
  await screen.findByText("new-current");
  await act(async () => resolve(preview));
  expect(screen.queryByText("Documents")).not.toBeInTheDocument();
});
it("discards responses after a session change", async () => {
  let resolve!: (value: SelectedModelReplacementPreview) => void;
  vi.mocked(api.selectedModelReplacementPreview).mockReturnValue(new Promise((done) => { resolve = done; }));
  render(<SelectedModelReplacementPanel comparisonId="comparison" onClose={vi.fn()} />);
  clearOperatorCredential();
  await act(async () => resolve(preview));
  expect(screen.queryByText("Documents")).not.toBeInTheDocument();
});
it("clears evidence on refresh and reports failures without stale claims", async () => {
  render(<SelectedModelReplacementPanel comparisonId="comparison" onClose={vi.fn()} />);
  await screen.findByText("Documents");
  vi.mocked(api.selectedModelReplacementPreview).mockRejectedValueOnce(new Error("Route changed."));
  fireEvent.click(screen.getByRole("button", { name: "Beoordeling vernieuwen" }));
  await screen.findByRole("alert");
  expect(screen.queryByText("Documents")).not.toBeInTheDocument();
});
it("rejects a mismatched response and never substitutes generation zero for unknown state", async () => {
  vi.mocked(api.selectedModelReplacementPreview).mockResolvedValueOnce({ ...preview, comparison_id: "wrong" });
  render(<SelectedModelReplacementPanel comparisonId="comparison" onClose={vi.fn()} />);
  await screen.findByText(/hoort bij een andere vergelijking/);
  vi.mocked(api.selectedModelReplacementPreview).mockResolvedValueOnce({ ...preview, route_generation: null, same_embedding_space: true });
  fireEvent.click(screen.getByRole("button", { name: "Beoordeling vernieuwen" }));
  await screen.findByText(/Niet beschikbaar — vernieuw nadat de routeblokkades zijn opgelost/);
  expect(screen.getByText(/dezelfde onveranderlijke embeddingruimte/)).toBeInTheDocument();
});
