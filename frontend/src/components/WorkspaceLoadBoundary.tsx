import { Component, Suspense, type ReactNode } from "react";

type Props = { workspaceName: string; children: ReactNode; onReload?: () => void };

class WorkspaceErrorBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() { return { failed: true }; }

  render() {
    if (this.state.failed) return <section className="panel" role="alert">
      <h2>{this.props.workspaceName} is unavailable</h2>
      <p>This workspace could not be opened. You can select another page, or reload the console and sign in again.</p>
      {/* React caches rejected lazy imports; resetting this boundary alone cannot retry them. */}
      <button onClick={this.props.onReload ?? (() => window.location.reload())}>Reload console</button>
    </section>;
    return this.props.children;
  }
}

/** The caller keys this boundary by route and session; navigation and sign-in stay outside it. */
export function WorkspaceLoadBoundary(props: Props) {
  return <WorkspaceErrorBoundary {...props}>
    <Suspense fallback={<div className="state-card" role="status" aria-live="polite" aria-atomic="true">
      <span className="state-spinner" aria-hidden="true" />Loading {props.workspaceName}…
    </div>}>
      {props.children}
    </Suspense>
  </WorkspaceErrorBoundary>;
}
