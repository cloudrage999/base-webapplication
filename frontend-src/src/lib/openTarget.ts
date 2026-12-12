// Opens what a discussion points at, from any tab: a library asset downloads; anything else goes to the opener its type
// registered (app/registry.ts), which usually switches to the product tab that owns it.
import { toast } from 'sonner'
import { apiDownload } from '@/lib/api'
import { SHARE_TYPES, THREAD_TARGETS } from '@/app/registry'

export interface OpenTarget { type: string; ref: string | null | undefined; label?: string }
const opener = (type: string) => THREAD_TARGETS.get(type)?.open ?? SHARE_TYPES.get(type)?.open

export const canOpen = (t: OpenTarget) => !!t.ref && (t.type === 'asset' || !!opener(t.type))

export async function openTarget(t: OpenTarget): Promise<void> {
  if (!t.ref) return
  try {
    if (t.type === 'asset') {
      const id = toast.loading(`Downloading ${t.label || `item #${t.ref}`}…`)
      try { await apiDownload(`/api/workspace/items/${t.ref}/download`, t.label || `item-${t.ref}`); toast.success('Downloaded', { id }) } catch (e) { toast.error((e as Error).message, { id }) }
      return
    }
    await opener(t.type)?.(t.ref, t.label)
  } catch (e) {
    toast.error(`Cannot open it: ${(e as Error).message}`)
  }
}
