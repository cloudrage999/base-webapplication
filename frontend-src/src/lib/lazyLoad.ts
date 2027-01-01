// Parts of the application that are loaded on first use (a tab, a 3D chart, the Remote Access administration...).
//
// Their files carry a content hash in the name (InfraCenter-3f9a1c.js). When the server is updated while a page is open, the
// open page still asks for the old names, which no longer exist, and the browser reports "Failed to fetch dynamically imported
// module". The browser remembers that failure for the URL, so retrying the same import never helps: the only cure is a fresh
// page, which knows the new names. So a failed load reloads the page once (the tab and sub-tab come back from the URL and the
// saved settings). It never loops: a second failure within a minute shows a message with a Reload button instead.
import { lazy, type ComponentType } from 'react'

const KEY = 'app.chunk-reload'
let reloadedThisPage = false

/** True for the errors a browser gives when a code file of the application cannot be fetched. */
export function isChunkError(e: unknown): boolean {
  const msg = String((e as Error)?.message ?? e)
  return /dynamically imported module|Importing a module script failed|error loading dynamically imported module|Unable to preload CSS|ChunkLoadError|Loading chunk .* failed/i.test(msg)
}

/** Reload the page because the server has a newer version. False when that was already tried in the last minute. */
export function reloadForNewVersion(): boolean {
  if (reloadedThisPage) return false
  try {
    const last = Number(sessionStorage.getItem(KEY) || 0)
    if (Date.now() - last < 60_000) return false
    sessionStorage.setItem(KEY, String(Date.now()))
  } catch { /* storage blocked: the module flag alone prevents a loop */ }
  reloadedThisPage = true
  window.location.reload()
  return true
}

export const NEW_VERSION_MESSAGE = 'This part of the application could not be loaded. The server probably has a newer version than this page: reload the page.'

/** Run a dynamic import; on a missing file, try once more (a network blip), then reload the page once. */
export async function loadWithReload<T>(load: () => Promise<T>): Promise<T> {
  try {
    return await load()
  } catch (e) {
    if (!isChunkError(e)) throw e
    await new Promise((r) => setTimeout(r, 700))
    try {
      return await load()
    } catch (e2) {
      if (!isChunkError(e2)) throw e2
      if (reloadForNewVersion()) return new Promise<T>(() => {})          // the page is being reloaded
      throw new Error(NEW_VERSION_MESSAGE)
    }
  }
}

/** React.lazy with the reload above. Use it for every component that is loaded on first use. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function lazyLoad<T extends ComponentType<any>>(load: () => Promise<{ default: T }>) {
  return lazy(() => loadWithReload(load))
}
