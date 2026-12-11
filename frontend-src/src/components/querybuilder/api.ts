import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { apiFetch } from '@/lib/api'
import type { QbColumn, QbDefinition, QbRelation, QbResult, QbTableInfo } from './types'
import { toWire } from './types'

const API = '/api/qb'
const qs = (o: Record<string, string | undefined>) => Object.entries(o).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => `${k}=${encodeURIComponent(v!)}`).join('&')

export function useDebounced<T>(v: T, ms = 250): T {
  const [d, setD] = useState(v)
  useEffect(() => { const t = setTimeout(() => setD(v), ms); return () => clearTimeout(t) }, [v, ms])
  return d
}

/** Tables the profile allows whose name contains `q` (dictionary metadata is cached by the server). */
export function useQbTables(profile: string, q: string, fixed: boolean) {
  const dq = useDebounced(q.trim())
  return useQuery({
    queryKey: ['qb', 'tables', profile, fixed ? '' : dq], staleTime: 5 * 60_000, retry: false,
    enabled: fixed || dq.length >= 2,
    queryFn: () => apiFetch<{ tables: QbTableInfo[] }>(`${API}/tables?${qs({ profile, q: fixed ? '' : dq })}`).then((r) => r.tables),
  })
}

export function useQbColumns(profile: string, table: string | undefined) {
  return useQuery({
    queryKey: ['qb', 'columns', profile, table], enabled: !!table, staleTime: 10 * 60_000, retry: false,
    queryFn: () => apiFetch<{ owner: string; name: string; full: string; columns: QbColumn[] }>(`${API}/columns?${qs({ profile, table })}`),
  })
}

export function useQbRelations(profile: string, tables: string[], enabled: boolean) {
  return useQuery({
    queryKey: ['qb', 'rel', profile, tables.join(',')], enabled: enabled && tables.length > 1, staleTime: 10 * 60_000, retry: false,
    queryFn: () => apiFetch<{ relations: QbRelation[] }>(`${API}/relations?${qs({ profile, tables: tables.join(',') })}`).then((r) => r.relations),
  })
}

/** Searchable distinct values for a column, from a bounded, cached server-side scan. */
export function useQbValues(profile: string, table: string | undefined, column: string | undefined, q: string, enabled: boolean) {
  const dq = useDebounced(q.trim(), 300)
  return useQuery({
    queryKey: ['qb', 'values', profile, table, column, dq], enabled: enabled && !!table && !!column, staleTime: 5 * 60_000, retry: false,
    queryFn: () => apiFetch<{ values: unknown[] }>(`${API}/values?${qs({ profile, table, column, q: dq })}`).then((r) => r.values),
  })
}

/** Programmatic mode: modules run a predefined definition through the same validated service. */
export function runQuery(profile: string, def: QbDefinition, opts: { count?: boolean; signal?: AbortSignal } = {}): Promise<QbResult> {
  return apiFetch<QbResult>(`${API}/execute`, {
    method: 'POST', signal: opts.signal,
    body: { profile, count: !!opts.count, definition: { ...def, filters: toWire(def.filters) } },
  })
}

// ---- per-browser conveniences: recent tables and saved queries (wrapped: storage can be unavailable) ----------------------------------
const read = <T,>(k: string, d: T): T => { try { const v = localStorage.getItem(k); return v ? (JSON.parse(v) as T) : d } catch { return d } }
const write = (k: string, v: unknown) => { try { localStorage.setItem(k, JSON.stringify(v)) } catch { /* private mode / quota: not essential */ } }

export const recentTables = (key: string): string[] => read<string[]>(`qb.recent.${key}`, [])
export function rememberTable(key: string, t: string) {
  write(`qb.recent.${key}`, [t, ...recentTables(key).filter((x) => x !== t)].slice(0, 8))
}
export interface SavedQuery { name: string; def: QbDefinition; at: number }
export const savedQueries = (key: string): SavedQuery[] => read<SavedQuery[]>(`qb.saved.${key}`, [])
export function saveQuery(key: string, name: string, def: QbDefinition) {
  write(`qb.saved.${key}`, [{ name, def, at: Date.now() }, ...savedQueries(key).filter((x) => x.name !== name)].slice(0, 30))
}
export function deleteSavedQuery(key: string, name: string) {
  write(`qb.saved.${key}`, savedQueries(key).filter((x) => x.name !== name))
}
