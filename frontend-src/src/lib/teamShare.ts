import { create } from 'zustand'
import { BASE_URL } from './config'
import { useAuthStore } from '@/store/auth'

/** A library kind: note, json, file, report, or one the product registered (app/registry.ts). */
export type ShareKind = string

/** What a tab wants to share. Small things pass `payload` (JSON); files / big exports pass `getBlob` (streamed, gzip at rest). */
export interface ShareRequest {
  kind: ShareKind
  title: string
  description?: string
  payload?: Record<string, unknown>
  getBlob?: () => Promise<Blob>
  filename?: string
  hint?: string                      // e.g. "Passwords are never shared"
  /** Placeholder of the note field in the share dialog. */
  notePlaceholder?: string
}

export interface LibItem {
  id: number; group_id: number; kind: ShareKind; title: string; description: string; filename: string | null
  size_bytes: number; stored_bytes: number; line_count: number | null; sha256: string | null; imports: number
  created_by: number; created_by_name: string; created_at: string; payload?: Record<string, unknown> | null
}

interface TeamUi {
  share: ShareRequest | null
  openShare: (r: ShareRequest) => void
  closeShare: () => void
  chatOpen: boolean
  setChatOpen: (v: boolean) => void
  chatTarget: { channel: string; seq: number } | null
  openChat: (channel?: string) => void
}

export const useTeamUi = create<TeamUi>((set) => ({
  share: null,
  openShare: (share) => set({ share }),
  closeShare: () => set({ share: null }),
  chatOpen: false,
  setChatOpen: (chatOpen) => set({ chatOpen }),
  chatTarget: null,
  openChat: (channel) => set({ chatOpen: true, chatTarget: channel ? { channel, seq: Date.now() } : null }),
}))

export const shareToTeam = (r: ShareRequest) => useTeamUi.getState().openShare(r)

export async function authedBlob(path: string): Promise<Blob> {
  const token = useAuthStore.getState().authToken
  const res = await fetch(`${BASE_URL}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return res.blob()
}

export const fmtBytes = (n: number) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(2)} GB`)

// The group the library shows first when no group is picked ("All my groups"): the one something was last shared to.
const LIB_KEY = 'appbase.libraryGroup'
export function rememberLibraryGroup(gid: number | null | undefined): void {
  try { if (gid != null) localStorage.setItem(LIB_KEY, String(gid)) } catch { /* storage unavailable: the first group is shown */ }
}
export function lastLibraryGroup(): number | null {
  try { const v = Number(localStorage.getItem(LIB_KEY)); return Number.isFinite(v) && v > 0 ? v : null } catch { return null }
}
