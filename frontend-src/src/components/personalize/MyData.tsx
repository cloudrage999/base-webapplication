import { useRef, useState } from 'react'
import { toast } from 'sonner'
import { Download, Upload } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { authedBlob, useTeamUi } from '@/lib/teamShare'
import { usePersonalize } from '@/store/personalize'
import { queryClient } from '@/lib/queryClient'
import { saveBlob } from '@/features/workspace/importItem'

const FORMAT = 'marketsim-mydata'
interface Sc { id: number; name: string; owner_id: number }

/** Personal backup you keep on your own computer: your scenarios (with orders), hub / DB configuration (NEVER passwords) and personalisation.
 *  The server is backed up too (see the Backup and Disaster Recovery guide) - this is the "I want my own copy" button, and it also moves your setup to another installation. */
export function MyDataSection({ userId }: { userId: number | null }) {
  const [busy, setBusy] = useState('')
  const [pending, setPending] = useState<{ kind: 'hub_config' | 'db_config'; cfg: Record<string, unknown> }[]>([])
  const fileRef = useRef<HTMLInputElement>(null)
  const p = usePersonalize()

  const doExport = async () => {
    setBusy('Collecting…')
    try {
      const list = (await apiFetch<{ scenarios: Sc[] }>('/api/scenarios')).scenarios.filter((s) => s.owner_id === userId)
      const scenarios: unknown[] = []
      for (let i = 0; i < list.length; i++) {
        setBusy(`Scenario ${i + 1}/${list.length}…`)
        try { scenarios.push(JSON.parse(await (await authedBlob(`/api/scenarios/${list[i].id}/package`)).text())) } catch { /* scenario without a version yet */ }
      }
      const hubs = await apiFetch<Record<string, unknown>[]>('/api/config/hubs').catch(() => [])
      const dbs = await apiFetch<{ configs: Record<string, unknown>[] }>('/api/config/db').then((r) => r.configs).catch(() => [])
      const strip = ({ id: _i, is_active: _a, updated_at: _u, created_at: _c, ...rest }: Record<string, unknown>) => rest
      const { cursor, cursorSize, accent, motion, fx, tabOrder, blockOrder, folds } = p
      const doc = { format: FORMAT, version: 1, exported_at: new Date().toISOString(), scenarios, hub_configs: hubs.map(strip), db_configs: dbs.map(strip), personalize: { cursor, cursorSize, accent, motion, fx, tabOrder, blockOrder, folds } }
      saveBlob(new Blob([JSON.stringify(doc)], { type: 'application/json' }), `marketsim-mydata-${new Date().toISOString().slice(0, 10)}.json`)
      toast.success(`Saved ${scenarios.length} scenario(s), ${hubs.length} hub and ${dbs.length} DB configuration(s). Passwords are not included.`)
    } catch (e) { toast.error(`Export failed: ${(e as Error).message}`) } finally { setBusy('') }
  }

  const doImport = async (file: File) => {
    setBusy('Reading…')
    try {
      const doc = JSON.parse(await file.text())
      if (doc.format !== FORMAT) throw new Error('This is not a "My data" file')
      const have = new Set((await apiFetch<{ scenarios: Sc[] }>('/api/scenarios')).scenarios.filter((s) => s.owner_id === userId).map((s) => s.name))
      let ok = 0, skipped = 0
      const list: { name?: string }[] = Array.isArray(doc.scenarios) ? doc.scenarios : []
      for (let i = 0; i < list.length; i++) {
        setBusy(`Scenario ${i + 1}/${list.length}…`)
        if (list[i].name && have.has(list[i].name!)) { skipped++; continue }
        await apiFetch('/api/scenarios/import', { method: 'POST', body: list[i] }); ok++
      }
      if (doc.personalize) p.set(doc.personalize)
      void queryClient.invalidateQueries({ queryKey: ['scn-list'] })
      setPending([
        ...(doc.hub_configs ?? []).map((cfg: Record<string, unknown>) => ({ kind: 'hub_config' as const, cfg })),
        ...(doc.db_configs ?? []).map((cfg: Record<string, unknown>) => ({ kind: 'db_config' as const, cfg })),
      ])
      toast.success(`Restored ${ok} scenario(s)${skipped ? `, ${skipped} already existed` : ''} and your look & layout.`)
    } catch (e) { toast.error(`Restore failed: ${(e as Error).message}`) } finally { setBusy('') }
  }

  return (
    <div className="space-y-2 text-xs text-gray-700">
      <p>Your own copy of your work: scenarios with their orders, hub / database configuration and these personal settings. <b>Passwords are never exported</b> - you type them again when restoring a configuration.</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={!!busy} onClick={() => void doExport()} className="flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 hover:bg-muted disabled:opacity-50"><Download className="h-3 w-3" aria-hidden /> Download my data</button>
        <button type="button" disabled={!!busy} onClick={() => fileRef.current?.click()} className="flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 hover:bg-muted disabled:opacity-50"><Upload className="h-3 w-3" aria-hidden /> Restore from file</button>
        <input ref={fileRef} type="file" accept=".json,application/json" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void doImport(f) }} />
        {busy && <span className="self-center text-gray-500">{busy}</span>}
      </div>
      {pending.length > 0 && (
        <div className="rounded-lg bg-muted p-2">
          <div className="mb-1 font-semibold">Configurations in this file - add the ones you want (you enter the password):</div>
          {pending.map((c, i) => {
            const name = String(c.cfg[c.kind === 'hub_config' ? 'hub_name' : 'config_name'] ?? '?')
            return <button key={i} type="button" className="mb-1 me-1 rounded border border-border bg-surface px-2 py-0.5 hover:bg-fill-primary/10" onClick={() => {
              useTeamUi.getState().openCfgImport({ id: 0, group_id: 0, kind: c.kind, title: name, description: '', filename: null, size_bytes: 0, stored_bytes: 0, line_count: null, sha256: null, imports: 0, created_by: 0, created_by_name: 'your backup file', created_at: '', payload: c.cfg })
              setPending((x) => x.filter((_, k) => k !== i))
            }}>{c.kind === 'hub_config' ? '🛰️' : '🗄️'} {name}</button>
          })}
        </div>
      )}
    </div>
  )
}
