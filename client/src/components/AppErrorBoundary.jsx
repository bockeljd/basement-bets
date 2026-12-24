import { Component } from 'react';
import { reportClientError } from '../utils/clientErrorReporter';

class AppErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, message: '' };
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      message: error?.message || 'An unexpected display error occurred.',
    };
  }

  componentDidCatch(error, errorInfo) {
    reportClientError({
      message: error?.message || 'React render crash',
      errorType: error?.name || 'ReactErrorBoundary',
      stack: error?.stack || '',
      componentStack: errorInfo?.componentStack || '',
    });
  }

  handleReload = () => {
    window.location.reload();
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center p-6">
          <div className="max-w-md w-full rounded-2xl border border-rose-500/40 bg-slate-900 p-6 space-y-4 shadow-2xl">
            <h1 className="text-lg font-bold text-white">Something went wrong</h1>
            <p className="text-xs text-slate-300 leading-relaxed">
              Basement Bets ran into an unexpected error and logged it automatically.
              Reload the page to pick up where you left off.
            </p>
            <div className="rounded-lg bg-slate-950 border border-slate-800 px-3 py-2 text-[11px] font-mono text-rose-300 break-words">
              {this.state.message}
            </div>
            <button
              type="button"
              onClick={this.handleReload}
              className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold cursor-pointer"
            >
              Reload App
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

export default AppErrorBoundary;
