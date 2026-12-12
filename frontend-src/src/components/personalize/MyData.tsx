import { useRef, useState } from 'react'
import { toast } from 'sonner'
import { Download, Upload } from 'lucide-react'
import { usePersonalize } from '@/store/personalize'
import { saveBlob } from '@/features/workspace/importItem'
import { MY_DATA } from '@/app/registry'

const FORMAT = 'appbase-mydata'

/** Personal backup you keep on your own computer: your personal settings, plus whatever the product registered as yours
 *  (app/registry.ts, registerMyData). Never a password. The server is backed up too; this is the "I want my own copy"
 *  button, and it also moves your setup to another installation. */
export function MyDataSection(_: { userId: number | null }) {
  const [busy, setBusy] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const p = usePersonalize()
  const parts = [...MY_DATA]

  const doExport = async () => {
    setBusy('Collecting…')
    try {
      const out: Record<string, unknown> = {}
      const counts: string[] = []
      for (const [key, part] of parts) {
        setBusy(`${part.label}…`)
        const r = await part.export()
        out[key] = r.data
        counts.push(`${r.count} ${part.label.toLowerCase()}`)
      }
      const { cursor, cursorSize, accent, motion, fx, tabOrder, blockOrder, folds } = p
      const doc = { format: FORMAT, version: 1, exported_at: new Date().toISOString(), parts: out, personalize: { cursor, cursorSize, accent, motion, fx, tabOrder, blockOrder, folds } }
      saveBlob(new Blob([JSON.stringify(doc)], { type: 'application/json' }), `${FORMAT}-${new Date().toISOString().slice(0, 10)}.json`)
      toast.success(counts.length ? `Saved ${counts.join(', ')} and your look & layout.` : 'Saved your look & layout.')
    } catch (e) { toast.error(`Export failed: ${(e as Error).message}`) } finally { setBusy('') }
  }

  const doImport = async (file: File) => {
    setBusy('Reading…')
    try {
      const doc = JSON.parse(await file.text())
      if (doc.format !== FORMAT) throw new Error('This is not a "My data" file')
      const notes: string[] = []
      for (const [key, part] of parts) {
        if (doc.parts?.[key] === undefined) continue
        setBusy(`${part.label}…`)
        notes.push(await part.restore(doc.parts[key]))
      }
      if (doc.personalize) p.set(doc.personalize)
      toast.success(['Restored your look & layout', ...notes].join('. '))
    } catch (e) { toast.error(`Restore failed: ${(e as Error).message}`) } finally { setBusy('') }
  }

  return (
    <div className="space-y-2 text-xs text-gray-700">
      <p>Your own copy of your settings{parts.length ? ` and your ${parts.map(([, x]) => x.label.toLowerCase()).join(', ')}` : ''}. <b>Passwords are never exported.</b></p>
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={!!busy} onClick={() => void doExport()} className="flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 hover:bg-muted disabled:opacity-50"><Download className="h-3 w-3" aria-hidden /> Download my data</button>
        <button type="button" disabled={!!busy} onClick={() => fileRef.current?.click()} className="flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 hover:bg-muted disabled:opacity-50"><Upload className="h-3 w-3" aria-hidden /> Restore from file</button>
        <input ref={fileRef} type="file" accept=".json,application/json" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void doImport(f) }} />
        {busy && <span className="self-center text-gray-500">{busy}</span>}
      </div>
    </div>
  )
}
