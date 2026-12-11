import { create } from 'zustand'
import { useSessionStore } from '@/store/session'

// Live numbers the always-visible status bar needs from other parts of the
// app. OrdersTab publishes rates/pending/bulk progress; the status bar owns
// the 1 Hz sampling that feeds the sparklines (so the history keeps filling
// while any tab is showing).
export interface BulkLive {
  active: boolean
  phase: 'preparing' | 'sending' | 'done'
  prepared: number
  done: number
  total: number
  startedAt: number
  /** `done` when this view started following the job (0 for a send started here, >0 after a reattach) so rate/ETA are not inflated. */
  baseDone?: number
}

interface LiveState {
  sendRate: number
  recvRate: number
  pending: number
  bulk: BulkLive
  sendHist: number[]
  recvHist: number[]
  publish: (p: Partial<Pick<LiveState, 'sendRate' | 'recvRate' | 'pending'>>) => void
  setBulk: (b: Partial<BulkLive>) => void
  sample: () => void
  /** A hub session ended: the numbers and sparklines belong to that session and start from zero again. */
  resetSession: () => void
}

const HIST = 60
const IDLE_BULK: BulkLive = { active: false, phase: 'done', prepared: 0, done: 0, total: 0, startedAt: 0, baseDone: 0 }

/** When the Orders tab last published a rate: the dashboard follows the same numbers as the status bar while they are fresh. */
export let ratesPublishedAt = 0

export const useLiveStore = create<LiveState>((set, get) => ({
  sendRate: 0,
  recvRate: 0,
  pending: 0,
  bulk: IDLE_BULK,
  sendHist: new Array(HIST).fill(0),
  recvHist: new Array(HIST).fill(0),
  publish: (p) => {
    const s = get()
    if (p.sendRate !== undefined || p.recvRate !== undefined) ratesPublishedAt = Date.now()
    if ((p.sendRate === undefined || p.sendRate === s.sendRate) && (p.recvRate === undefined || p.recvRate === s.recvRate) && (p.pending === undefined || p.pending === s.pending)) return
    set(p)
  },
  setBulk: (b) => set((s) => ({ bulk: { ...s.bulk, ...b } })),
  resetSession: () => set({ sendRate: 0, recvRate: 0, pending: 0, sendHist: new Array(HIST).fill(0), recvHist: new Array(HIST).fill(0) }),
  sample: () => {
    const s = get()
    set({ sendHist: [...s.sendHist.slice(1), s.sendRate], recvHist: [...s.recvHist.slice(1), s.recvRate] })
  },
}))

// Session-specific chart data is erased when the hub session ends (the same signal the Orders tab uses to clear its flow charts).
useSessionStore.subscribe((st, prev) => { if (st.resetNonce !== prev.resetNonce) useLiveStore.getState().resetSession() })
