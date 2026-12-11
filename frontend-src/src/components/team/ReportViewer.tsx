import { create } from 'zustand'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'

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
      <DialogContent className="flex h-[96vh] !max-w-none w-[97vw] flex-col gap-2 !p-3">
        <DialogHeader className="shrink-0"><DialogTitle className="truncate text-base">{title}</DialogTitle></DialogHeader>
        <DialogDescription className="sr-only">Report preview (sandboxed)</DialogDescription>
        {html !== null && <iframe title={title} sandbox="" referrerPolicy="no-referrer" srcDoc={html} className="min-h-0 w-full flex-1 rounded-md border border-border bg-white" />}
      </DialogContent>
    </Dialog>
  )
}
