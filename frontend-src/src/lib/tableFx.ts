/** Column highlight for every table: the column under the pointer is lit and the others dim slightly (the styles live in index.css, the
 *  per-column rules are generated here once). One delegated listener for the whole app; it only touches a table when the column changes. */
const MAX_COLS = 40

export function initTableFx(): void {
  if (typeof document === 'undefined' || (document as unknown as { __tableFx?: boolean }).__tableFx) return
  ;(document as unknown as { __tableFx?: boolean }).__tableFx = true
  let css = ''
  for (let n = 1; n <= MAX_COLS; n++) {
    css += `table[data-hcol='${n}']:not([data-plain]) :is(td,th):nth-child(${n}){--col-hl:var(--tbl-col-hl)}`
    css += `table[data-hcol='${n}']:not([data-plain]) tbody :is(td,th):not(:nth-child(${n})){opacity:var(--tbl-dim)}`
  }
  const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st)
  let cur: HTMLTableElement | null = null
  const clear = () => { if (cur) { delete cur.dataset.hcol; cur = null } }
  document.addEventListener('mouseover', (e) => {
    const cell = (e.target as Element | null)?.closest?.('td,th') as HTMLTableCellElement | null
    const table = cell?.closest('table') as HTMLTableElement | null
    if (!cell || !table || table.hasAttribute('data-plain')) { clear(); return }
    const idx = String(cell.cellIndex + 1)
    if (cur !== table) clear()
    if (table.dataset.hcol !== idx) table.dataset.hcol = idx
    cur = table
  }, { passive: true })
  document.addEventListener('mouseout', (e) => {
    const to = (e as MouseEvent).relatedTarget as Element | null
    if (cur && !(to && cur.contains(to))) clear()
  }, { passive: true })
}
