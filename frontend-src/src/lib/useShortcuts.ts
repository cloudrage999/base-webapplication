import { useEffect } from 'react'
import { useCommandsStore } from '@/store/commands'

function typing(el: EventTarget | null): boolean {
  const e = el as HTMLElement | null
  if (!e) return false
  const tag = e.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.isContentEditable
}

/** Global shortcuts. A bare letter (d o v g s m c a l) switches tab while no text field has focus. */
export function useShortcuts(opts: { goByLetter: (l: string) => boolean; goByIndex: (i: number) => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // a terminal or a remote desktop owns the keyboard while focused (they mark their keys as handled)
      if (e.defaultPrevented || (e.target as HTMLElement | null)?.closest?.('[data-keyboard-capture]')) return
      const cmd = useCommandsStore.getState()
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        cmd.setOpen(!cmd.open)
        return
      }
      if (e.altKey && /^[1-9]$/.test(e.key)) {
        e.preventDefault()
        opts.goByIndex(Number(e.key) - 1)
        return
      }
      if (typing(e.target) || e.ctrlKey || e.metaKey || e.altKey) return
      if (e.key === '?') {
        e.preventDefault()
        cmd.setHelpOpen(true)
        return
      }
      if (e.key === '/') {
        // the search box of the tab that is showing (hidden tabs stay mounted and have their own)
        const el = Array.from(document.querySelectorAll<HTMLInputElement>('[data-shortcut-search]')).find((x) => !x.closest('[hidden]') && x.offsetParent !== null)
        if (el) {
          e.preventDefault()
          el.focus()
        }
        return
      }
      if (e.shiftKey) return
      if (opts.goByLetter(e.key.toLowerCase())) e.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [opts])
}
