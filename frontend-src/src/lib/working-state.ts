import { clearOperationLog } from '@/store/oplog'
import { idbDelete } from './idb'

// What this browser keeps between page loads / logout+login, so a refresh or a
// "Keep Session" logout puts every tab back the way it was:
//   Orders          flow-chart buffer + window, file position, compose box, loaded
//                   bulk file (IndexedDB), operation log
//   Generate Orders draft + instrument/position pools (IndexedDB)
//   Market View     last ISIN / order book
//   Shell           active tab
//
// It is wiped only when the data stops being meaningful:
//   * Orders tab  -> the hub session ends (Disconnect in Configuration, "End Session" at
//                    logout, or the server ending it): wipeOrdersWorkingState()
//   * everything  -> a DIFFERENT user logs in on this browser: claimWorkingState()
//                    (so one person's drafts/log can't show up for the next person).
export const ORDERS_SESSION_KEYS = [
  'marketSimOrdersState_v1', // file position / compose box / Send-N
  'marketSimFlowBuckets_v1', // Real-time Flow buffer
  'marketSimFlowWindow_v1',
]
const ORDERS_IDB_KEYS = ['ordersBulkFile_v1']

const OTHER_SESSION_KEYS = [
  'marketSimGenOrdersState_v1', // Generate Orders draft
  'marketSimMarketViewState_v1', // Market View
  'marketSimActiveTab',
]
const OTHER_IDB_KEYS = ['genInstrumentPool_v1', 'genPositionsPool_v1']

const OWNER_KEY = 'marketSimWorkingStateOwner'

function removeSession(keys: string[]) {
  for (const k of keys) {
    try {
      sessionStorage.removeItem(k)
    } catch {
      /* ignore */
    }
  }
}

/** Orders-tab data only (session ended / hub disconnected). Returns when IndexedDB is done. */
export async function wipeOrdersWorkingState() {
  clearOperationLog()
  removeSession(ORDERS_SESSION_KEYS)
  await Promise.allSettled(ORDERS_IDB_KEYS.map((k) => idbDelete(k)))
}

/** Every tab's saved state. */
export async function wipeAllWorkingState() {
  clearOperationLog()
  removeSession([...ORDERS_SESSION_KEYS, ...OTHER_SESSION_KEYS])
  await Promise.allSettled([...ORDERS_IDB_KEYS, ...OTHER_IDB_KEYS].map((k) => idbDelete(k)))
}

/**
 * Called on login. The saved state belongs to whoever logged in last; if this is a
 * different user, drop it first (the delete requests are queued before any tab reads
 * IndexedDB, and IndexedDB serialises them in order), then record the new owner.
 */
export function claimWorkingState(userId: number) {
  try {
    const owner = localStorage.getItem(OWNER_KEY)
    if (owner && owner !== String(userId)) void wipeAllWorkingState()
    localStorage.setItem(OWNER_KEY, String(userId))
  } catch {
    /* storage unavailable -- nothing to protect or restore */
  }
}
