import { Component, type ReactNode } from "react";

/** A full-page message, for when the app itself cannot be shown. */
export function FullPageMessage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-h-full items-center justify-center p-6" role="alert">
      <div className="max-w-md rounded-lg border border-slate-200 bg-white p-6 text-center">
        <h1 className="text-lg font-semibold text-slate-900">{title}</h1>
        <div className="mt-2 space-y-4 text-sm text-slate-600">{children}</div>
      </div>
    </div>
  );
}

/**
 * Without this, one error while drawing any component leaves a blank page.
 * React only offers this as a class: there is no hook for it.
 */
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <FullPageMessage title="Something went wrong on this page">
        <p>Nothing you sent earlier is lost. Reload the page to continue.</p>
        <button
          onClick={() => window.location.reload()}
          className="rounded-md bg-teal-700 px-4 py-2 font-medium text-white hover:bg-teal-800"
        >
          Reload
        </button>
      </FullPageMessage>
    );
  }
}
