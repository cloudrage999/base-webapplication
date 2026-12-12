// How a product teaches the shared Team Workspace about its own things, without the platform importing product code.
//
//   • library kinds   what can be put in a group library (notes, files, reports... and the product's own kinds);
//                     each says how it looks and what "Open" does.
//   • share types     what a group share can point at (a link, and the product's own items: a server, a saved query...);
//                     each says how to open it and, optionally, how to pick one of your own.
//   • thread targets  what a discussion can be about.
//
// Products register in app/register.ts, which main.tsx imports once at start-up. The backend has the matching registry
// (workspace.api.register_shareable / workspace.library.register_kind), which is what decides what is accepted.
import { FileBarChart, Braces, Link2, MessagesSquare, Paperclip, StickyNote, type LucideIcon } from 'lucide-react'
import type { LibItem } from '@/lib/teamShare'

export interface Look { label: string; icon: LucideIcon; tone: string }

export interface LibraryKind extends Look {
  /** What the main button does (default: download). Return false to fall back to downloading. */
  open?: (item: LibItem) => void | boolean | Promise<void | boolean>
  /** Label of the main button (default: Download). */
  openLabel?: string
}
export interface ShareType extends Look {
  open?: (ref: string, title?: string) => void | Promise<void>
  /** Your own items of this type, offered as a list instead of typing a reference. */
  pick?: () => Promise<{ ref: string; title: string }[]>
  placeholder?: string
  /** Checks a typed reference; returns an error message or null. */
  validate?: (ref: string) => string | null
}
export interface ThreadTarget extends Look {
  open?: (ref: string) => void | Promise<void>
  placeholder?: string
}

const isUrl = (v: string) => /^https?:\/\/[^\s]+$/i.test(v.trim())

export const LIBRARY_KINDS = new Map<string, LibraryKind>([
  ['note', { label: 'Note', icon: StickyNote, tone: 'from-yellow-300 to-amber-500' }],
  ['json', { label: 'JSON document', icon: Braces, tone: 'from-sky-400 to-indigo-500' }],
  ['file', { label: 'File', icon: Paperclip, tone: 'from-slate-400 to-slate-600' }],
  ['report', { label: 'Report', icon: FileBarChart, tone: 'from-emerald-400 to-teal-600' }],
])
export const SHARE_TYPES = new Map<string, ShareType>([
  ['link', {
    label: 'Link', icon: Link2, tone: 'from-sky-400 to-blue-600', placeholder: 'https://…',
    validate: (r) => (isUrl(r) ? null : 'A link starts with http:// or https://'),
    open: (r) => { if (isUrl(r)) window.open(r, '_blank', 'noopener,noreferrer') },
  }],
])
export const THREAD_TARGETS = new Map<string, ThreadTarget>([
  ['generic', { label: 'General', icon: MessagesSquare, tone: 'from-indigo-400 to-violet-500' }],
])

export const registerLibraryKind = (id: string, k: LibraryKind) => void LIBRARY_KINDS.set(id, k)
export const registerShareType = (id: string, t: ShareType) => void SHARE_TYPES.set(id, t)
export const registerThreadTarget = (id: string, t: ThreadTarget) => void THREAD_TARGETS.set(id, t)

const FALLBACK: Look = { label: 'Item', icon: Paperclip, tone: 'from-slate-400 to-slate-600' }
export const libraryKind = (id: string): LibraryKind => LIBRARY_KINDS.get(id) ?? { ...FALLBACK, label: id }
export const shareType = (id: string): ShareType => SHARE_TYPES.get(id) ?? { ...FALLBACK, label: id }
export const threadTarget = (id: string): ThreadTarget => THREAD_TARGETS.get(id) ?? { ...FALLBACK, label: id }

/** A part of "My data" (Personalise > My data): the product's own things a person can keep a copy of and restore.
 *  export() returns plain JSON (never a password); restore() puts it back and returns a short summary for the toast. */
export interface MyDataPart {
  label: string
  export: () => Promise<{ data: unknown; count: number }>
  restore: (data: unknown) => Promise<string>
}
export const MY_DATA = new Map<string, MyDataPart>()
export const registerMyData = (key: string, part: MyDataPart) => void MY_DATA.set(key, part)
