import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { lazy, useEffect, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { WorkspaceLoadBoundary } from "./WorkspaceLoadBoundary";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("workspace loading boundary", () => {
  it("announces a deferred workspace and renders it when ready", async () => {
    let resolve!: (value: { default: () => React.JSX.Element }) => void;
    const Workspace = lazy(() => new Promise<{ default: () => React.JSX.Element }>((done) => { resolve = done; }));
    render(<WorkspaceLoadBoundary workspaceName="Recovery"><Workspace /></WorkspaceLoadBoundary>);
    expect(screen.getByRole("status")).toHaveTextContent("Recovery laden…");
    expect(screen.getByRole("status")).toHaveAttribute("aria-atomic", "true");
    await act(async () => resolve({ default: () => <h2>Recovery ready</h2> }));
    expect(screen.getByRole("heading", { name: "Recovery ready" })).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("keeps navigation usable after a chunk failure and offers a full reload", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const reload = vi.fn();
    const Broken = lazy(() => Promise.reject(new Error("chunk unavailable")));
    function Shell() {
      const [route, setRoute] = useState("Recovery");
      return <><nav><button onClick={() => setRoute("Projects")}>Open Projects</button></nav>
        <WorkspaceLoadBoundary key={route} workspaceName={route} onReload={reload}>
          {route === "Recovery" ? <Broken /> : <h2>Projects ready</h2>}
        </WorkspaceLoadBoundary></>;
    }
    render(<Shell />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Recovery is niet beschikbaar");
    fireEvent.click(screen.getByRole("button", { name: "Console opnieuw laden" }));
    expect(reload).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Open Projects" }));
    expect(screen.getByRole("heading", { name: "Projects ready" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("does not mount a deferred workspace after the signed-in shell is removed", async () => {
    let resolve!: (value: { default: () => React.JSX.Element }) => void;
    const mounted = vi.fn();
    const Workspace = lazy(() => new Promise<{ default: () => React.JSX.Element }>((done) => { resolve = done; }));
    function Shell() {
      const [unlocked, setUnlocked] = useState(true);
      return unlocked ? <><button onClick={() => setUnlocked(false)}>Lock console</button>
        <WorkspaceLoadBoundary workspaceName="Recovery"><Workspace /></WorkspaceLoadBoundary>
      </> : <h2>Sign in</h2>;
    }
    render(<Shell />);
    fireEvent.click(screen.getByRole("button", { name: "Lock console" }));
    await act(async () => resolve({ default: function Deferred() { useEffect(mounted, []); return <h2>Protected workspace</h2>; } }));
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(mounted).not.toHaveBeenCalled();
    expect(screen.queryByRole("heading", { name: "Protected workspace" })).not.toBeInTheDocument();
  });
});
