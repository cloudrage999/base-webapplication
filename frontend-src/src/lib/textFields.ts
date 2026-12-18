// Two text-field behaviours made the same in every browser and every field of the app:
//  1. Ctrl/Cmd+A in a text field selects that field's text only, never the whole page.
//  2. A field that receives focus WITHOUT a click (a dialog opening on it, Tab, autofocus) puts the caret at the END of its
//     text, ready to continue typing, instead of at the very beginning. A click still puts the caret where you clicked, and a
//     field that selected its own text on focus keeps that selection.
// Terminals and remote desktops ([data-keyboard-capture]) are left alone: there Ctrl+A belongs to the remote program.
const TEXT_TYPES = new Set(['', 'text', 'search', 'url', 'tel', 'email', 'password', 'number'])

function editable(el: Element | null): HTMLInputElement | HTMLTextAreaElement | HTMLElement | null {
  if (!el || el.closest('[data-keyboard-capture]')) return null
  if (el instanceof HTMLTextAreaElement) return el
  if (el instanceof HTMLInputElement) return TEXT_TYPES.has(el.type) ? el : null
  if (el instanceof HTMLElement && el.isContentEditable) return el
  return null
}

let lastPointer = { el: null as EventTarget | null, at: 0 }

export function installTextFieldBehaviour() {
  window.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || (e.key !== 'a' && e.key !== 'A') || e.defaultPrevented) return
    const el = editable(document.activeElement)
    if (!el) return
    e.preventDefault()
    if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
      try { el.select() } catch { /* a type without a selection API */ }
    } else {
      const r = document.createRange(); r.selectNodeContents(el)
      const s = window.getSelection(); s?.removeAllRanges(); s?.addRange(r)
    }
  }, true)

  window.addEventListener('pointerdown', (e) => { lastPointer = { el: e.target, at: performance.now() } }, true)
  window.addEventListener('focusin', (e) => {
    const el = e.target
    if (!(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) || !editable(el) || el.readOnly) return
    if (el instanceof HTMLInputElement && el.type === 'number') return            // no caret API on number fields
    const clicked = performance.now() - lastPointer.at < 600 && lastPointer.el instanceof Node && (el === lastPointer.el || el.contains(lastPointer.el as Node) || (lastPointer.el as Element).closest?.('label')?.contains(el))
    if (clicked) return
    requestAnimationFrame(() => {
      if (document.activeElement !== el || !el.value) return
      try {
        if (el.selectionStart === 0 && el.selectionEnd === 0) {                   // untouched: the browser left the caret at the start
          const n = el.value.length
          el.setSelectionRange(n, n)
          if (el instanceof HTMLTextAreaElement) el.scrollTop = el.scrollHeight
          else el.scrollLeft = el.scrollWidth
        }
      } catch { /* not a text field after all */ }
    })
  }, true)
}
