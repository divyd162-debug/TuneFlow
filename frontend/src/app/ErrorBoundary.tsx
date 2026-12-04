import { Component, type ErrorInfo, type ReactNode } from "react";
import { Button } from "@/shared/ui/Button";

type Props = {
  children: ReactNode;
};

type State = {
  hasError: boolean;
};

export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("TuneFlow UI error boundary caught error:", error, info);
  }

  private handleReset = () => {
    this.setState({ hasError: false });
  };

  render(): ReactNode {
    if (this.state.hasError) {
      return (
        <div className="flex min-h-[240px] flex-col items-center justify-center gap-4 rounded-xl border border-zinc-800 bg-zinc-900/60 p-8 text-center">
          <h2 className="text-lg font-semibold text-zinc-100">Something went wrong</h2>
          <p className="max-w-md text-sm text-zinc-400">
            This view encountered an unexpected error. Try reloading the section.
          </p>
          <Button onClick={this.handleReset}>Retry</Button>
        </div>
      );
    }
    return this.props.children;
  }
}
