import { idbDelete } from './idb'

// What this browser keeps between page loads (the open tab, drafts a product saves). It belongs to whoever signed in
// last: when a DIFFERENT person signs in on this browser it is wiped first, so one person's drafts never show up for
// the next. Products add their own keys with registerWorkingState().
const SESSION_KEYS = new Set<string>(['appbase.activeTab'])
const IDB_KEYS = new Set<string>()
const OWNER_KEY = 'appbase.workingStateOwner'

export function registerWorkingState(sessionKeys: string[] = [], idbKeys: string[] = []) {
  sessionKeys.forEach((k) => SESSION_KEYS.add(k))
  idbKeys.forEach((k) => IDB_KEYS.add(k))
}

/** Every saved piece of working state in this browser. Returns when IndexedDB is done. */
export async function wipeAllWorkingState() {
  for (const k of SESSION_KEYS) { try { sessionStorage.removeItem(k) } catch { /* ignore */ } }
  await Promise.allSettled([...IDB_KEYS].map((k) => idbDelete(k)))
}

/** Called on sign-in: if the saved state belongs to someone else, drop it first, then record the new owner. */
export function claimWorkingState(userId: number) {
  try {
    const owner = localStorage.getItem(OWNER_KEY)
    if (owner && owner !== String(userId)) void wipeAllWorkingState()
    localStorage.setItem(OWNER_KEY, String(userId))
  } catch {
    /* storage unavailable -- nothing to protect or restore */
  }
}
