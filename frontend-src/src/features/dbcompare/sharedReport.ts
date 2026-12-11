// A database comparison report shared to a Team Workspace library: rendered as a self-contained page (shown in the sandboxed
// report viewer: no scripts) and a shortcut that opens the run itself in the studio, for members of its project.
import { useTabsStore } from '@/store/tabs'
import { useDbc } from './state'

/* eslint-disable @typescript-eslint/no-explicit-any */
const esc = (v: unknown) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)
const n = (v: unknown) => (typeof v === 'number' ? v.toLocaleString() : '0')
const CLR: Record<string, string> = { identical: '#16a34a', identical_normalized: '#4ade80', modified: '#f59e0b', missing_in_target: '#8b5cf6', missing_in_source: '#0ea5e9', duplicate_key: '#ef4444', null_key: '#f97316', ambiguous: '#ec4899', read_failure: '#b91c1c' }
const LABEL: Record<string, string> = { identical: 'Identical', identical_normalized: 'Identical (normalized)', modified: 'Modified', missing_in_target: 'Missing in target', missing_in_source: 'Missing in source', duplicate_key: 'Duplicate key', null_key: 'Null key', ambiguous: 'Ambiguous', read_failure: 'Read failure' }

function bar(c: Record<string, number>): string {
  const tot = Object.keys(LABEL).reduce((a, k) => a + (c?.[k] || 0), 0)
  if (!tot) return '<div class="bar"></div>'
  return `<div class="bar">${Object.keys(LABEL).filter((k) => c[k]).map((k) => `<span style="flex-grow:${c[k]};background:${CLR[k]}" title="${esc(LABEL[k])}: ${n(c[k])}"></span>`).join('')}</div>`
}

export function sharedReportHtml(p: any, title: string): string {
  const s = p?.run?.summary ?? {}
  const env = (x: any) => `<span class="env ${x?.environment === 'production' ? 'prod' : ''}">${esc(x?.environment)}</span>`
  return `<!doctype html><html><head><meta charset="utf-8"><title>${esc(title)}</title><style>
  body{font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f8fafc;color:#0f172a}main{max-width:1000px;margin:0 auto;padding:28px}
  h1{font-size:22px;margin:0 0 4px}.sub{color:#64748b;font-size:12px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:16px;margin-top:14px;box-shadow:0 1px 2px #0001}
  .grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}.k{font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:#64748b}.v{font-size:22px;font-weight:800}
  .bar{display:flex;height:10px;border-radius:99px;overflow:hidden;background:#e2e8f0}.bar span{min-width:3px}table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #e2e8f0}th{font-size:10px;text-transform:uppercase;color:#64748b}
  .env{font-size:10px;font-weight:800;padding:1px 6px;border-radius:6px;background:#e2e8f0;text-transform:uppercase}.env.prod{background:#dc2626;color:#fff}.mono{font-family:ui-monospace,Consolas,monospace;font-size:12px}
  .chip{display:inline-block;font-size:11px;font-weight:700;padding:1px 7px;border-radius:99px;color:#fff}
  </style></head><body><main>
  <h1>${esc(title)}</h1><div class="sub">Project ${esc(p?.project?.name)} · mapping ${esc(p?.mapping?.name)} v${esc(p?.mapping?.version)} · run #${esc(p?.run_id)} ${esc(p?.run?.name)} · ${esc(p?.run?.status)} · finished ${esc(p?.run?.finished_at)} · run by ${esc(p?.operator)}, shared by ${esc(p?.shared_by)}</div>
  <div class="card"><b>Source</b> ${esc(p?.source?.name)} (${esc(p?.source?.engine)}) ${env(p?.source)} &nbsp;→&nbsp; <b>Target</b> ${esc(p?.target?.name)} (${esc(p?.target?.engine)}) ${env(p?.target)}
  <div class="sub" style="margin-top:4px">Normalization ${esc(p?.run?.canon_version)} · hash ${esc(p?.run?.hash_alg)} · consistency ${esc(p?.run?.consistency?.strategy ?? '')} ${esc(p?.run?.consistency?.status ?? '')}</div></div>
  <div class="card"><div class="grid"><div><div class="k">Source rows</div><div class="v">${n(s.rows_source)}</div></div><div><div class="k">Target rows</div><div class="v">${n(s.rows_target)}</div></div>
  <div><div class="k">Identical</div><div class="v" style="color:#16a34a">${n((s.identical || 0) + (s.identical_normalized || 0))}</div></div><div><div class="k">Differences</div><div class="v" style="color:${s.differences ? '#dc2626' : '#16a34a'}">${n(s.differences)}</div></div></div>
  <div style="margin-top:12px">${bar(s)}</div><div style="margin-top:8px">${Object.keys(LABEL).filter((k) => s[k]).map((k) => `<span class="chip" style="background:${CLR[k]}">${esc(LABEL[k])} ${n(s[k])}</span>`).join(' ')}</div></div>
  <div class="card"><table><thead><tr><th>Dataset</th><th>Status</th><th>Rows S / T</th><th style="width:30%">Classification</th><th>Differences</th></tr></thead><tbody>
  ${(p?.datasets ?? []).map((d: any) => `<tr><td><b>${esc(d.name)}</b>${d.filter ? `<div class="mono sub">${esc(d.filter)}</div>` : ''}</td><td>${esc(d.status)}${d.truncated ? ' (capped)' : ''}</td><td>${n(d.counts?.rows_source)} / ${n(d.counts?.rows_target)}</td><td>${bar(d.counts ?? {})}</td><td><b>${n(d.counts?.differences)}</b></td></tr>`).join('')}
  </tbody></table></div>
  ${(p?.samples ?? []).length ? `<div class="card"><b>First differences</b><table style="margin-top:6px"><thead><tr><th>Dataset</th><th>Type</th><th>Key</th><th>Columns</th></tr></thead><tbody>
  ${p.samples.slice(0, 100).map((x: any) => `<tr><td>${esc(x.dataset)}</td><td><span class="chip" style="background:${CLR[x.type] ?? '#64748b'}">${esc(LABEL[x.type] ?? x.type)}</span></td><td class="mono">${esc(x.key)}</td><td class="mono">${esc((x.columns ?? []).join(', '))}</td></tr>`).join('')}</tbody></table></div>` : ''}
  ${(p?.run?.warnings ?? []).length ? `<div class="card"><b>Warnings</b><ul>${p.run.warnings.map((w: string) => `<li>${esc(w)}</li>`).join('')}</ul></div>` : ''}
  </main></body></html>`
}

/** Opens the shared run in the studio (the studio itself checks that the viewer belongs to the project). */
export function openSharedRun(p: any) {
  useDbc.getState().go('results', { projectId: p?.project?.id ?? null, runId: p?.run_id ?? null })
  useTabsStore.getState().setActiveTab('dbcompare')
}
