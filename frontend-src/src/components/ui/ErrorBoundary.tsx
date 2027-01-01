import { Component, type ErrorInfo, type ReactNode } from 'react'
import { isChunkError, NEW_VERSION_MESSAGE } from '@/lib/lazyLoad'

// One crashing tab must not blank the whole app: each tab panel is wrapped in its own boundary.
export class ErrorBoundary extends Component<{ label: string; children: ReactNode }, { err: Error | null }> {
  state = { err: null as Error | null }
  static getDerivedStateFromError(err: Error) { return { err } }
  componentDidCatch(err: Error, info: ErrorInfo) { console.error(`Tab "${this.props.label}" crashed`, err, info.componentStack) }
  render() {
    if (!this.state.err) return this.props.children
    // a code file of the application could not be loaded: "Try again" cannot help (the browser remembers the failed file), a reload does
    if (isChunkError(this.state.err) || this.state.err.message === NEW_VERSION_MESSAGE) return (
      <div role="alert" className="rounded-xl border border-amber-300 bg-amber-50 p-5 text-sm text-amber-900">
        <div className="mb-1 text-base font-bold">The “{this.props.label}” tab needs a page reload</div>
        <p className="mb-3">The application on the server was updated after this page was opened, so this part of it must be loaded again.</p>
        <button type="button" className="rounded-md bg-amber-600 px-3 py-1.5 font-semibold text-white hover:bg-amber-700" onClick={() => window.location.reload()}>Reload the page</button>
      </div>
    )
    return (
      <div role="alert" className="rounded-xl border border-rose-300 bg-rose-50 p-5 text-sm text-rose-800">
        <div className="mb-1 text-base font-bold">The “{this.props.label}” tab hit an error</div>
        <p className="mb-3 break-words font-mono text-xs">{this.state.err.message}</p>
        <button type="button" className="rounded-md bg-rose-600 px-3 py-1.5 font-semibold text-white hover:bg-rose-700" onClick={() => this.setState({ err: null })}>Try again</button>
        <span className="ms-3 text-xs">Your other tabs are not affected.</span>
      </div>
    )
  }
}
