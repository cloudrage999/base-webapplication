import { toast } from 'sonner'

/** Copies text. navigator.clipboard exists only on HTTPS or localhost; on a plain-HTTP address (http://10.x.x.x, a native install
 *  without TLS) it is undefined, so this falls back to the classic hidden-textarea copy, which every browser still supports. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (window.isSecureContext && navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); return true }
  } catch { /* permission denied or not focused: try the fallback */ }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;pointer-events:none'
    const active = document.activeElement as HTMLElement | null
    document.body.appendChild(ta)
    ta.select()
    ta.setSelectionRange(0, text.length)
    const ok = document.execCommand('copy')
    ta.remove()
    active?.focus?.({ preventScroll: true })
    return ok
  } catch { return false }
}

/** copyText with a short confirmation (or an error toast when the browser refuses). */
export async function copyWithToast(text: string, what = 'Copied'): Promise<boolean> {
  const ok = await copyText(text)
  if (ok) toast.success(what)
  else toast.error('The browser blocked the clipboard')
  return ok
}
