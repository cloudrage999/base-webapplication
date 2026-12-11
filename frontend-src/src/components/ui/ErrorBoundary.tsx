import { Component, type ErrorInfo, type ReactNode } from 'react'

// One crashing tab must not blank the whole app: each tab panel is wrapped in its own boundary.
export class ErrorBoundary extends Component<{ label: string; children: ReactNode }, { err: Error | null }> {
  state = { err: null as Error | null }
  static getDerivedStateFromError(err: Error) { return { err } }
  componentDidCatch(err: Error, info: ErrorInfo) { console.error(`Tab "${this.props.label}" crashed`, err, info.componentStack) }
  render() {
    if (!this.state.err) return this.props.children
    return (
      <div role="alert" className="rounded-xl border border-rose-300 bg-rose-50 p-5 text-sm text-rose-800">
        <div className="mb-1 text-base font-bold">The “{this.props.label}” tab hit an error</div>
        <p className="mb-3 break-words font-mono text-xs">{this.state.err.message}</p>
        <button type="button" className="rounded-md bg-rose-600 px-3 py-1.5 font-semibold text-white hover:bg-rose-700" onClick={() => this.setState({ err: null })}>Try again</button>
        <span className="ms-3 text-xs">Your other tabs and your hub sessions are not affected.</span>
      </div>
    )
  }
}
