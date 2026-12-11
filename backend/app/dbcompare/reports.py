"""Summary report of a comparison run as one self-contained, printable HTML page (Print -> Save as PDF)."""
from __future__ import annotations

import html
from typing import Any, Dict, List

LABEL = {"identical": "Identical", "identical_normalized": "Identical after normalization", "modified": "Modified", "missing_in_source": "Missing in source",
         "missing_in_target": "Missing in target", "duplicate_key": "Duplicate key", "null_key": "Null key", "ambiguous": "Ambiguous match",
         "read_failure": "Read failure", "skipped": "Skipped"}
COLOR = {"identical": "#16a34a", "identical_normalized": "#22c55e", "modified": "#f59e0b", "missing_in_source": "#3b82f6", "missing_in_target": "#8b5cf6",
         "duplicate_key": "#ef4444", "null_key": "#f97316", "ambiguous": "#ec4899", "read_failure": "#b91c1c", "skipped": "#94a3b8"}


def e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def n(v: Any) -> str:
    try:
        return f"{int(v):,}"
    except (TypeError, ValueError):
        return "–"


def build(run: Dict[str, Any], project: Dict[str, Any], mapping: Dict[str, Any], version: Dict[str, Any], conns: Dict[str, Dict[str, Any]],
          datasets: List[Dict[str, Any]], operator: str, samples: List[Dict[str, Any]]) -> str:
    sm = run.get("summary") or {}
    cons = run.get("consistency") or {}
    total = sum(sm.get(k, 0) or 0 for k in LABEL) or 1
    bars = "".join(f'<div title="{e(LABEL[k])}: {n(sm.get(k, 0))}" style="flex:{(sm.get(k, 0) or 0) / total:.6f};background:{COLOR[k]}"></div>'
                   for k in LABEL if sm.get(k))
    legend = "".join(f'<div class="lg"><i style="background:{COLOR[k]}"></i>{e(LABEL[k])}<b>{n(sm.get(k, 0))}</b></div>' for k in LABEL)
    env_badge = lambda c: f'<span class="env env-{e(c["environment"])}">{e(c["environment"]).upper()}</span>'  # noqa: E731
    ds_rows = "".join(
        f"<tr><td><b>{e(d['name'])}</b><div class='sub'>{e((d.get('meta') or {}).get('filter') or '')}</div></td><td>{e(d['status'])}</td>"
        f"<td class='r'>{n((d['counts'] or {}).get('rows_source'))}</td><td class='r'>{n((d['counts'] or {}).get('rows_target'))}</td>"
        f"<td class='r'>{n((d['counts'] or {}).get('matched_keys'))}</td><td class='r'>{n((d['counts'] or {}).get('modified'))}</td>"
        f"<td class='r'>{n((d['counts'] or {}).get('missing_in_source'))}</td><td class='r'>{n((d['counts'] or {}).get('missing_in_target'))}</td>"
        f"<td class='r'>{n((d['counts'] or {}).get('duplicate_key'))}</td><td class='r'>{n((d['counts'] or {}).get('null_key'))}</td>"
        f"<td class='r'><b>{n((d['counts'] or {}).get('differences'))}</b>{' <span class=warn>partial detail</span>' if d.get('truncated') else ''}</td></tr>"
        for d in datasets)
    keys = "".join(f"<li><b>{e(d['name'])}</b>: {e(', '.join(c['source'] + ' ↔ ' + c['target'] for c in (d.get('meta') or {}).get('columns', []) if c.get('key')) or 'fingerprint fallback')}</li>"
                   for d in datasets)
    eps = cons.get("epochs") or []
    snaps = "".join(f"<li>Source <code>{e(ep['source'].get('snapshot_id'))}</code> at {e(ep['source'].get('snapshot_at'))} — target <code>{e(ep['target'].get('snapshot_id'))}</code> "
                    f"at {e(ep['target'].get('snapshot_at'))}</li>" for ep in eps)
    warns = "".join(f"<li>{e(w)}</li>" for w in list(run.get("warnings") or []) + list(cons.get("warnings") or []))
    samp = "".join(f"<tr><td>{e(s['dataset_id'])}</td><td><span class='t' style='background:{COLOR.get(s['diff_type'], '#64748b')}'>{e(LABEL.get(s['diff_type'], s['diff_type']))}</span></td>"
                   f"<td><code>{e(s['key_text'])}</code></td><td>{e(', '.join(c.get('id', '') for c in (s.get('columns') or []) if c.get('status') == 'different'))}</td></tr>" for s in samples)
    src, tgt = conns["source"], conns["target"]
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Comparison report — run {run['id']}</title>
<style>
*{{box-sizing:border-box}}body{{font:13px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#0f172a;margin:0;background:#f8fafc}}
.page{{max-width:1100px;margin:0 auto;padding:32px}}h1{{font-size:24px;margin:0}}h2{{font-size:15px;margin:28px 0 10px;text-transform:uppercase;letter-spacing:.06em;color:#475569}}
.hero{{background:linear-gradient(135deg,#4c1d95,#7c3aed 55%,#c026d3);color:#fff;border-radius:20px;padding:24px 28px}}.hero .sub{{opacity:.85}}
.grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:16px}}.kpi{{background:rgba(255,255,255,.14);border-radius:14px;padding:10px 14px}}
.kpi b{{display:block;font-size:22px}}.card{{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:16px 18px}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}.bar{{display:flex;height:16px;border-radius:8px;overflow:hidden;background:#e2e8f0}}
.lgs{{display:grid;grid-template-columns:repeat(5,1fr);gap:6px 14px;margin-top:10px}}.lg{{display:flex;align-items:center;gap:6px;font-size:12px}}.lg i{{width:10px;height:10px;border-radius:3px}}.lg b{{margin-left:auto}}
table{{width:100%;border-collapse:collapse}}th,td{{padding:7px 8px;border-bottom:1px solid #e2e8f0;text-align:left;vertical-align:top}}th{{font-size:11px;text-transform:uppercase;color:#64748b;letter-spacing:.04em}}
.r{{text-align:right;font-variant-numeric:tabular-nums}}.sub{{color:#64748b;font-size:11px}}code{{font:12px ui-monospace,Consolas,monospace;background:#f1f5f9;padding:1px 4px;border-radius:4px}}
.env{{font-size:10px;font-weight:800;padding:2px 7px;border-radius:999px;letter-spacing:.06em}}.env-production{{background:#dc2626;color:#fff}}.env-staging{{background:#f59e0b;color:#111}}
.env-test{{background:#0ea5e9;color:#fff}}.env-development{{background:#64748b;color:#fff}}.warn{{color:#b45309;font-size:11px}}.t{{color:#fff;border-radius:999px;padding:1px 8px;font-size:11px;font-weight:700}}
dl{{display:grid;grid-template-columns:170px 1fr;gap:4px 12px;margin:0}}dt{{color:#64748b}}dd{{margin:0}}
@media print{{body{{background:#fff}}.page{{padding:0}}.hero{{-webkit-print-color-adjust:exact;print-color-adjust:exact}}}}
</style></head><body><div class="page">
<div class="hero"><div class="sub">Database Compare · {e(project['name'])}</div><h1>{e(run.get('name') or f"Run {run['id']}")}</h1>
<div class="sub">Run {run['id']} · {e(run['status']).replace('_', ' ')} · mapping “{e(mapping['name'])}” v{e(version['version'])}</div>
<div class="grid"><div class="kpi">Rows read<b>{n((sm.get('rows_source') or 0) + (sm.get('rows_target') or 0))}</b></div><div class="kpi">Matched keys<b>{n(sm.get('matched_keys'))}</b></div>
<div class="kpi">Differences<b>{n(sm.get('differences'))}</b></div><div class="kpi">Datasets<b>{n(sm.get('datasets'))}</b></div></div></div>
<h2>Result</h2><div class="card"><div class="bar">{bars}</div><div class="lgs">{legend}</div></div>
<h2>Run</h2><div class="two"><div class="card"><dl>
<dt>Source</dt><dd>{env_badge(src)} <b>{e(src['name'])}</b> — {e(src['engine'])} {e((src.get('last_test') or {}).get('identity', {}).get('version', ''))}</dd>
<dt>Target</dt><dd>{env_badge(tgt)} <b>{e(tgt['name'])}</b> — {e(tgt['engine'])} {e((tgt.get('last_test') or {}).get('identity', {}).get('version', ''))}</dd>
<dt>Schema snapshots</dt><dd>source #{e(version.get('source_snapshot_id'))} · target #{e(version.get('target_snapshot_id'))}</dd>
<dt>Mode</dt><dd>{e((run['config'] or {}).get('mode', 'full'))}</dd><dt>Operator</dt><dd>{e(operator)}</dd>
<dt>Started</dt><dd>{e(run.get('started_at'))}</dd><dt>Finished</dt><dd>{e(run.get('finished_at'))}</dd>
<dt>Rules</dt><dd>normalization {e(run['canon_version'])}, fingerprint {e(run['hash_alg'])}</dd></dl></div>
<div class="card"><b>Consistency: {e(cons.get('status', '–')).replace('_', ' ')}</b><ul>{snaps}</ul><b>Matching keys</b><ul>{keys}</ul></div></div>
<h2>Datasets</h2><div class="card"><table><thead><tr><th>Dataset</th><th>Status</th><th class="r">Source rows</th><th class="r">Target rows</th><th class="r">Matched</th>
<th class="r">Modified</th><th class="r">Missing in source</th><th class="r">Missing in target</th><th class="r">Duplicate</th><th class="r">Null key</th><th class="r">Differences</th></tr></thead>
<tbody>{ds_rows}</tbody></table></div>
{f'<h2>Warnings</h2><div class="card"><ul>{warns}</ul></div>' if warns else ''}
{f'<h2>First differences</h2><div class="card"><table><thead><tr><th>Dataset</th><th>Type</th><th>Key</th><th>Changed columns</th></tr></thead><tbody>{samp}</tbody></table><div class="sub">The complete list is available as CSV or JSON from the studio.</div></div>' if samp else ''}
</div></body></html>"""
