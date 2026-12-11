import { toast } from 'sonner'
import { apiFetch } from '@/lib/api'
import { authedBlob, useOrdersInbox, useTeamUi, type LibItem } from '@/lib/teamShare'
import { useTabsStore } from '@/store/tabs'
import { queryClient } from '@/lib/queryClient'
import { WS } from './api'

export const downloadItemBlob = (id: number) => authedBlob(`${WS}/items/${id}/download`)

export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url; a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const itemFileName = (i: LibItem) => i.filename || `${i.title.replace(/[^\p{L}\p{N}.-]+/gu, '_').slice(0, 60)}${i.kind === 'scenario' || i.payload ? '.json' : '.txt'}`

/** One click "use this": each kind goes to the place it belongs. Nothing here ever carries a password. */
export async function importItem(i: LibItem): Promise<void> {
  const done = () => void apiFetch(`${WS}/items/${i.id}/imported`, { method: 'POST' }).catch(() => undefined)
  if (i.kind === 'orders_file') {
    const blob = await downloadItemBlob(i.id)
    useOrdersInbox.getState().put(new File([blob], itemFileName(i), { type: 'text/plain' }))
    useTabsStore.getState().setActiveTab('orders')
    toast.success(`"${i.title}" is being loaded into Orders`)
    return done()
  }
  if (i.kind === 'scenario') {
    const doc = JSON.parse(await (await downloadItemBlob(i.id)).text())
    const r = await apiFetch<{ id: number; name: string }>('/api/scenarios/import', { method: 'POST', body: doc })
    void queryClient.invalidateQueries({ queryKey: ['scn'] })
    toast.success(`Imported scenario "${r.name}" - find it in the Scenarios tab`)
    return done()
  }
  if (i.kind === 'hub_config' || i.kind === 'db_config') { useTeamUi.getState().openCfgImport(i); return }
  if (i.kind === 'note') { toast.info('Notes are read in the Library'); return }
  saveBlob(await downloadItemBlob(i.id), itemFileName(i)); done()
}

export async function afterConfigImport(i: LibItem) { if (!i.id) return; await apiFetch(`${WS}/items/${i.id}/imported`, { method: 'POST' }).catch(() => undefined) }
