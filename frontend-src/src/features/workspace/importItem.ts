import { toast } from 'sonner'
import { apiFetch } from '@/lib/api'
import { authedBlob, type LibItem } from '@/lib/teamShare'
import { libraryKind } from '@/app/registry'
import { WS } from './api'

export const downloadItemBlob = (id: number) => authedBlob(`${WS}/items/${id}/download`)

export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url; a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const itemFileName = (i: LibItem) => i.filename || `${i.title.replace(/[^\p{L}\p{N}.-]+/gu, '_').slice(0, 60)}${i.payload || i.kind === 'json' ? '.json' : '.txt'}`

/** Counts a use of the item (shown as "used N×" in the library). */
export const markImported = (i: LibItem) => void apiFetch(`${WS}/items/${i.id}/imported`, { method: 'POST' }).catch(() => undefined)

/** One click "use this": the kind's own opener (registered by the product), otherwise a download. Never carries a password. */
export async function importItem(i: LibItem): Promise<void> {
  const k = libraryKind(i.kind)
  if (k.open) {
    const handled = await k.open(i)
    if (handled !== false) { markImported(i); return }
  }
  if (i.kind === 'note') { toast.info('Notes are read in the Library'); return }
  saveBlob(await downloadItemBlob(i.id), itemFileName(i)); markImported(i)
}
