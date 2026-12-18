import { create } from 'zustand'
import { Download } from 'lucide-react'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'

interface Viewer { title: string; html: string | null; show: (title: string, blob: Blob) => Promise<void>; close: () => void }
export const useReportViewer = create<Viewer>((set) => ({
  title: '', html: null,
  show: async (title, blob) => set({ title, html: await blob.text() }),
  close: () => set({ html: null }),
}))

/** Shows an HTML report (ours, or a file somebody uploaded) inside a fully sandboxed frame: no scripts, no forms, no access to the
 *  application's origin, cookies or storage. The same code is safe for hand-made files in the team library. */
export function ReportViewerHost() {
  const { title, html, close } = useReportViewer()
  return (
    <Dialog open={html !== null} onOpenChange={(o) => !o && close()}>
      <DialogContent className="flex h-[96vh] !max-w-none w-[97vw] flex-col" bodyClassName="flex min-h-0 flex-1 flex-col gap-2 !p-3">
        <DialogHeader className="mb-0 shrink-0 pe-8">
          <DialogTitle className="min-w-0 flex-1 truncate text-base">{title}</DialogTitle>
          {html !== null && <Button size="sm" variant="outline" title="Save the report as an HTML file (opens in any browser, prints to PDF)"
            onClick={() => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([html], { type: 'text/html' })); a.download = `${title.replace(/[^\p{L}\p{N}._ -]+/gu, '_').slice(0, 80) || 'report'}.html`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000) }}>
            <Download className="h-3.5 w-3.5" />Download</Button>}
        </DialogHeader>
        <DialogDescription className="sr-only">Report preview (sandboxed)</DialogDescription>
        {html !== null && <iframe title={title} sandbox="" referrerPolicy="no-referrer" srcDoc={html} className="min-h-0 w-full flex-1 rounded-md border border-border bg-white" />}
      </DialogContent>
    </Dialog>
  )
}
