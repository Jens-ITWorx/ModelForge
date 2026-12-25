import { Component, Suspense, type ReactNode } from "react";

type Props = { workspaceName: string; children: ReactNode; onReload?: () => void };

class WorkspaceErrorBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() { return { failed: true }; }

  render() {
    if (this.state.failed) return <section className="panel" role="alert">
      <h2>{this.props.workspaceName} is niet beschikbaar</h2>
      <p>Deze werkruimte kon niet geopend worden. Kies een andere pagina of laad de console opnieuw en meld je opnieuw aan.</p>
      {/* React caches rejected lazy imports; resetting this boundary alone cannot retry them. */}
      <button onClick={this.props.onReload ?? (() => window.location.reload())}>Console opnieuw laden</button>
    </section>;
    return this.props.children;
  }
}

/** The caller keys this boundary by route and session; navigation and sign-in stay outside it. */
export function WorkspaceLoadBoundary(props: Props) {
  return <WorkspaceErrorBoundary {...props}>
    <Suspense fallback={<div className="state-card" role="status" aria-live="polite" aria-atomic="true">
      <span className="state-spinner" aria-hidden="true" />{props.workspaceName} laden…
    </div>}>
      {props.children}
    </Suspense>
  </WorkspaceErrorBoundary>;
}
