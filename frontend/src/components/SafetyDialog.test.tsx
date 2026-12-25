import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useState } from "react";

import { SafetyDialog } from "./SafetyDialog";

function SafetyDialogHarness() {
  const [open, setOpen] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);

  return <>
    <button type="button" onClick={() => setOpen(true)}>Open destructive action</button>
    {open ? <SafetyDialog
      idPrefix="test-action"
      eyebrow="DESTRUCTIVE ACTION"
      title="Delete the test backup?"
      subject="test-backup"
      description="This action permanently removes the selected backup."
      acknowledgement="I understand this action is permanent."
      confirmLabel="Delete backup"
      acknowledged={acknowledged}
      onAcknowledgedChange={setAcknowledged}
      closeLabel="Cancel deletion"
      onCancel={() => setOpen(false)}
      onConfirm={() => setOpen(false)}
    /> : null}
  </>;
}

afterEach(() => cleanup());

describe("SafetyDialog keyboard accessibility", () => {
  it("accessibility-gate: moves focus into the dialog, closes on Escape, and restores focus to its invoker", async () => {
    render(<SafetyDialogHarness />);
    const invoker = screen.getByRole("button", { name: "Open destructive action" });
    invoker.focus();
    fireEvent.click(invoker);

    const dialog = await screen.findByRole("alertdialog", { name: "Delete the test backup?" });
    const close = screen.getByRole("button", { name: "Cancel deletion" });
    await waitFor(() => expect(close).toHaveFocus());

    const cancel = screen.getByRole("button", { name: "Annuleren" });
    fireEvent.keyDown(close, { key: "Tab", shiftKey: true });
    expect(cancel).toHaveFocus();

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    await waitFor(() => expect(invoker).toHaveFocus());
  });
});
