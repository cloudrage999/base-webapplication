import { useState } from 'react'
import { m } from 'motion/react'
import { AlertTriangle, CheckCircle2, HelpCircle, Info, XCircle } from 'lucide-react'
import { Dialog, DialogContent, DialogFooter } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useConfirmStore, closeConfirmDialog, type AlertType } from '@/store/confirm'

// One shared, imperative modal host (see store/confirm.ts). Each mode gets
// a big animated status badge and a matching colored glow, so significant
// outcomes (hub connected, bulk send finished, delete confirmations) read
// as real pop-ups with presence instead of easy-to-miss corner toasts.
const TONES: Record<AlertType | 'question' | 'danger', { ring: string; bg: string; text: string; glow: string; icon: typeof Info }> = {
  success: { ring: 'ring-emerald-200', bg: 'from-emerald-400 to-teal-500', text: 'text-emerald-700', glow: 'shadow-[0_10px_30px_rgba(16,185,129,.45)]', icon: CheckCircle2 },
  error: { ring: 'ring-rose-200', bg: 'from-rose-500 to-pink-600', text: 'text-rose-700', glow: 'shadow-[0_10px_30px_rgba(244,63,94,.45)]', icon: XCircle },
  warning: { ring: 'ring-amber-200', bg: 'from-amber-400 to-orange-500', text: 'text-amber-700', glow: 'shadow-[0_10px_30px_rgba(245,158,11,.45)]', icon: AlertTriangle },
  info: { ring: 'ring-sky-200', bg: 'from-sky-400 to-indigo-500', text: 'text-sky-700', glow: 'shadow-[0_10px_30px_rgba(56,189,248,.45)]', icon: Info },
  question: { ring: 'ring-violet-200', bg: 'from-violet-500 to-fuchsia-500', text: 'text-violet-700', glow: 'shadow-[0_10px_30px_rgba(139,92,246,.45)]', icon: HelpCircle },
  danger: { ring: 'ring-rose-200', bg: 'from-rose-500 to-orange-500', text: 'text-rose-700', glow: 'shadow-[0_10px_30px_rgba(244,63,94,.45)]', icon: AlertTriangle },
}

function StatusBadge({ tone }: { tone: keyof typeof TONES }) {
  const t = TONES[tone]
  const Icon = t.icon
  return (
    <m.div
      initial={{ scale: 0.4, rotate: -20, opacity: 0 }}
      animate={{ scale: 1, rotate: 0, opacity: 1 }}
      transition={{ type: 'spring', stiffness: 320, damping: 16 }}
      className={`mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br ${t.bg} ${t.glow} ring-4 ${t.ring} animate-pulse-ring`}
    >
      <Icon className="h-8 w-8 text-white" />
    </m.div>
  )
}

export function ConfirmDialogHost() {
  const { open, mode, options } = useConfirmStore()
  const [promptValue, setPromptValue] = useState('')

  if (!options) return null
  const isPrompt = mode === 'prompt'
  const isAlert = mode === 'alert'
  const promptOpts = isPrompt ? (options as { defaultValue?: string }) : null
  const confirmOpts = mode === 'confirm' ? (options as { confirmLabel?: string; cancelLabel?: string; destructive?: boolean }) : null
  const alertOpts = isAlert ? (options as { type: AlertType }) : null

  const tone: keyof typeof TONES = isAlert ? alertOpts!.type : confirmOpts?.destructive ? 'danger' : 'question'
  const title = (options as { title?: string }).title || (isPrompt ? 'Input Required' : isAlert ? 'Notice' : 'Please Confirm')

  const dismiss = () => closeConfirmDialog(isPrompt ? null : isAlert ? true : false)

  return (
    <Dialog open={open} onOpenChange={(next) => !next && dismiss()}>
      <DialogContent
        className="max-w-sm text-center"
        onOpenAutoFocus={(e) => {
          if (isPrompt) {
            e.preventDefault()
            setPromptValue(promptOpts?.defaultValue || '')
          }
        }}
      >
        <StatusBadge tone={tone} />
        <h3 className={`text-lg font-extrabold ${TONES[tone].text}`}>{title}</h3>
        <p className="mt-2 whitespace-pre-line text-sm leading-relaxed text-gray-600">{options.message}</p>
        {isPrompt && (
          <Input
            autoFocus
            className="mt-4"
            value={promptValue}
            onChange={(e) => setPromptValue(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && closeConfirmDialog(promptValue)}
          />
        )}
        <DialogFooter className="mt-6 justify-center sm:justify-center">
          {isAlert ? (
            <Button className="min-w-[120px]" variant={alertOpts!.type === 'error' ? 'danger' : alertOpts!.type === 'success' ? 'success' : 'default'} onClick={dismiss}>
              OK
            </Button>
          ) : (
            <>
              <Button variant="outline" onClick={() => closeConfirmDialog(isPrompt ? null : false)}>
                {isPrompt ? 'Cancel' : confirmOpts?.cancelLabel || 'Cancel'}
              </Button>
              <Button
                variant={confirmOpts?.destructive ? 'danger' : 'default'}
                onClick={() => closeConfirmDialog(isPrompt ? promptValue : true)}
              >
                {isPrompt ? 'OK' : confirmOpts?.confirmLabel || 'Confirm'}
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
