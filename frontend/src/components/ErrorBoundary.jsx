import React from "react";
import { Button } from "@/components/ui/button";
import { reportError } from "@/lib/telemetry";

/**
 * Last line of defence: a render error anywhere below shows a plain-language page with Reload
 * instead of a blank screen. The error goes to the console and to telemetry (scrubbed); the page
 * never shows the message, stack or any id.
 */
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { failed: false };
  }

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error, info) {
    console.error("The app stopped on a render error", error, info?.componentStack);
    reportError(error, { kind: "render" });
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div
        role="alert"
        className="flex min-h-screen w-full flex-col items-center justify-center gap-4 bg-nya-ground px-6 text-center"
      >
        <h1 className="text-lg font-semibold text-slate-900">Something went wrong on this page</h1>
        <p className="max-w-md text-sm text-slate-600">
          Your data is safe. Reload the page to continue; if this keeps happening, tell your app admin
          what you were doing when it stopped.
        </p>
        <Button onClick={() => window.location.reload()}>Reload</Button>
      </div>
    );
  }
}
