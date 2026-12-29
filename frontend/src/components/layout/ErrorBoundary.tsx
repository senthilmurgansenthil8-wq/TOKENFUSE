import { Component, type ErrorInfo, type ReactNode } from 'react';
import { AlertTriangle, RotateCcw } from 'lucide-react';

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false, message: '' };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, message: error.message || 'An unexpected rendering error occurred.' };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('TOKENFUSE UI Error:', error, info);
  }

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <div className="flex min-h-screen items-center justify-center bg-[#000000] p-6 text-[#FFFFFF]">
        <div className="w-full max-w-md rounded-2xl border border-[#FF2E88]/35 bg-[#111111] p-7 text-center shadow-2xl">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl bg-[#FF2E88]/15 text-[#FF2E88]">
            <AlertTriangle className="h-6 w-6" />
          </div>
          <h1 className="text-lg font-bold">Something went wrong</h1>
          <p className="mt-2 text-xs text-[#A1A1AA]">{this.state.message}</p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="mt-5 inline-flex items-center gap-2 rounded-xl bg-[#00A3FE] px-4 py-2 text-xs font-medium text-white transition hover:bg-[#7C3AED]"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Reload Dashboard
          </button>
        </div>
      </div>
    );
  }
}
