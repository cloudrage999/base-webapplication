// Date/time re-stamping for loaded 0001/0002 order files -- pure helpers split
// out of OrdersTab so they can be unit-tested against the legacy JS.

// ── Order date/time re-stamping (legacy orders-core.js, item 3 2026-08) ──
// Offsets are relative to the RAW LINE (362-byte admin prefix included):
//   DSaiOM           @ 362+20  = 382, len 8   (YYYYMMDD)      top-level order-entry date
//   DHSaiOmAdf       @ 362+176 = 538, len 14 (YYYYMMDDHHMMSS) nested in AdonCompOmAplKL
//   DHSaiOmAdf_cross @ 362+260 = 622, len 14                  only on cross orders (raw len >= 362+311)
// Only 0001/0002 lines are touched. (DHSaiOmAdf's absolute offset is 176,
// NOT its local-in-substructure offset 33 -- writing at 33 clobbers NSeqOM and
// the instrument ID; see the legacy comment this was ported from.)
const SLE_PREFIX = 362
const SLE_DSAIOM_OFFSET = SLE_PREFIX + 20
const SLE_DSAIOM_LEN = 8
const SLE_DHSAIOMADF_OFFSET = SLE_PREFIX + 176
const SLE_DHSAIOMADF_LEN = 14
const SLE_DHSAIOMADF_CROSS_OFFSET = SLE_PREFIX + 260
const SLE_DHSAIOMADF_CROSS_LEN = 14
const SLE_CROSS_MIN_RAW_LEN = SLE_PREFIX + 311

function padTo(str: string, len: number): string {
  return str.length >= len ? str.slice(0, len) : str + ' '.repeat(len - str.length)
}

// Formats a Date like order_generator.py (local-time fields, matching a
// <input type="datetime-local"> picker and "now" = the browser's clock).
export function formatSleDateTime(dt: Date) {
  const p2 = (n: number) => String(n).padStart(2, '0')
  const dateStr = `${dt.getFullYear()}${p2(dt.getMonth() + 1)}${p2(dt.getDate())}`
  const timeStr = `${p2(dt.getHours())}${p2(dt.getMinutes())}${p2(dt.getSeconds())}`
  return { dateStr, datetimeStr: dateStr + timeStr }
}

/** With `preserve`, each order keeps its distance in time from the first order of the file: it gets (the given time + its own time − the
 *  first order's time), so the pace of the day survives while the day moves. Without it every order gets the same time. */
export function restampLines(lines: string[], dt: Date, preserve = false) {
  const { dateStr: baseDate, datetimeStr: baseDt } = formatSleDateTime(dt)
  let dateStr = baseDate
  let datetimeStr = baseDt
  let patched = 0
  let skipped = 0
  let t0: number | null = null
  let delta = 0
  const parse = (s: string) => {
    if (!/^\d{14}$/.test(s)) return null
    return Date.UTC(+s.slice(0, 4), +s.slice(4, 6) - 1, +s.slice(6, 8), +s.slice(8, 10), +s.slice(10, 12), +s.slice(12, 14))
  }
  const out = lines.map((original) => {
    const rawLine = (original || '').replace(/\r/g, '')
    if (rawLine.length < SLE_DHSAIOMADF_OFFSET + SLE_DHSAIOMADF_LEN) {
      skipped++
      return original
    }
    const messageType = rawLine.substring(SLE_PREFIX + 16, SLE_PREFIX + 20)
    if (messageType !== '0001' && messageType !== '0002') {
      skipped++
      return original
    }
    let line = rawLine
    if (preserve) {
      const cur = parse(rawLine.slice(SLE_DHSAIOMADF_OFFSET, SLE_DHSAIOMADF_OFFSET + SLE_DHSAIOMADF_LEN))
      if (cur !== null) { if (t0 === null) t0 = cur; delta = cur - t0 }
      const nd = new Date(Date.UTC(dt.getFullYear(), dt.getMonth(), dt.getDate(), dt.getHours(), dt.getMinutes(), dt.getSeconds()) + delta)
      const p2 = (n: number) => String(n).padStart(2, '0')
      dateStr = `${nd.getUTCFullYear()}${p2(nd.getUTCMonth() + 1)}${p2(nd.getUTCDate())}`
      datetimeStr = dateStr + `${p2(nd.getUTCHours())}${p2(nd.getUTCMinutes())}${p2(nd.getUTCSeconds())}`
    }
    line = line.slice(0, SLE_DSAIOM_OFFSET) + padTo(dateStr, SLE_DSAIOM_LEN) + line.slice(SLE_DSAIOM_OFFSET + SLE_DSAIOM_LEN)
    line = line.slice(0, SLE_DHSAIOMADF_OFFSET) + padTo(datetimeStr, SLE_DHSAIOMADF_LEN) + line.slice(SLE_DHSAIOMADF_OFFSET + SLE_DHSAIOMADF_LEN)
    if (line.length >= SLE_CROSS_MIN_RAW_LEN && line.length >= SLE_DHSAIOMADF_CROSS_OFFSET + SLE_DHSAIOMADF_CROSS_LEN) {
      line = line.slice(0, SLE_DHSAIOMADF_CROSS_OFFSET) + padTo(datetimeStr, SLE_DHSAIOMADF_CROSS_LEN) + line.slice(SLE_DHSAIOMADF_CROSS_OFFSET + SLE_DHSAIOMADF_CROSS_LEN)
    }
    patched++
    return line
  })
  return { lines: out, patched, skipped, dateStr: baseDate, timeStr: baseDt.slice(8) }
}
