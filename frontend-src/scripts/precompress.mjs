// Writes .gz next to every compressible file in dist/ so nginx can serve them with `gzip_static on` (no per-request CPU, smallest level).
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { gzipSync, constants } from 'node:zlib'
const exts = /\.(js|css|html|json|svg|txt|map)$/
let n = 0, saved = 0
const walk = (d) => { for (const f of readdirSync(d)) { const p = join(d, f); const st = statSync(p); if (st.isDirectory()) walk(p); else if (exts.test(f) && st.size > 512) { const raw = readFileSync(p); const gz = gzipSync(raw, { level: constants.Z_BEST_COMPRESSION }); if (gz.length < raw.length) { writeFileSync(p + '.gz', gz); n++; saved += raw.length - gz.length } } } }
walk(new URL('../dist', import.meta.url).pathname)
console.log(`precompressed ${n} files, ${(saved / 1024).toFixed(0)} KiB saved on the wire`)
