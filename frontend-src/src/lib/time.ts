/** One way to show a moment, everywhere in the app: the viewer's own clock, as `YYYY-MM-DD HH:mm`.
 *  The server stores UTC; a value without a zone ("2026-11-22T10:15:00") is UTC too, so it is never shown as if it were local time. */
export function parseWhen(v: unknown): Date | null {
  if (v === null || v === undefined || v === '') return null
  if (v instanceof Date) return Number.isNaN(v.getTime()) ? null : v
  if (typeof v === 'number') { const d = new Date(v < 1e12 ? v * 1000 : v); return Number.isNaN(d.getTime()) ? null : d }
  let s = String(v).trim()
  if (/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}/.test(s) && !/(Z|[+-]\d{2}:?\d{2})$/i.test(s)) s = s.replace(' ', 'T') + 'Z'
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? null : d
}
const p2 = (n: number) => String(n).padStart(2, '0')
export function fmtDateTime(v: unknown, seconds = false): string {
  const d = parseWhen(v)
  if (!d) return v ? String(v) : '—'
  return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}${seconds ? ':' + p2(d.getSeconds()) : ''}`
}
export const fmtClockTime = (v: unknown) => { const d = parseWhen(v); return d ? `${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}` : '—' }
