// Typed client of /api/dbcompare. Server state lives in react-query; these are the shapes the backend returns.
import { apiFetch, apiDownload, ApiError } from '@/lib/api'
import { BASE_URL } from '@/lib/config'
import { useAuthStore } from '@/store/auth'

export const API = '/api/dbcompare'
export type Env = 'production' | 'staging' | 'test' | 'development'
export type Engine = 'postgres' | 'oracle'
export type Role = 'owner' | 'editor' | 'viewer'

export interface Project {
  id: number; name: string; description: string; owner_id: number; owner_name?: string; status: 'active' | 'archived'; tags: string[]
  default_source_id: number | null; default_target_id: number | null; version: number; created_at: string; updated_at: string
  connections?: number; mappings?: number; runs?: number; last_run_status?: string | null; my_role?: Role
  members?: { user_id: number; username: string; role: Role; added_at: string }[]
}
export interface TestResult {
  ok: boolean; stage: string; latency_ms: number; at?: number
  error?: { code: string; message: string; hint?: string; retryable?: boolean }
  identity?: { product: string; version: string; database: string; user: string; server?: string; replica?: boolean; role?: string }
  permissions?: Record<string, number | boolean>; warnings?: string[]
}
export interface Connection {
  id: number; project_id: number; name: string; engine: Engine; environment: Env; params: Record<string, any>; has_password: boolean
  enabled: boolean; archived: boolean; last_test: TestResult | null; last_ok_at: string | null; version: number; created_at: string
  updated_at: string; secret_rotated_at: string | null; metadata_version?: number | null; discovered_at?: string | null
}
export interface Column {
  name: string; ordinal: number; type: string; family: string; length: number | null; precision: number | null; scale: number | null
  nullable: boolean; default: string | null; comment: string; identity: boolean; generated: boolean
}
export interface Table {
  name: string; kind: string; comment: string; est_rows: number | null; est_bytes: number | null; partitioned: boolean; readable: boolean
  columns: Column[]; pk: string[]; uniques: string[][]; fks: { name: string; columns: string[]; ref_schema: string; ref_table: string; ref_columns: string[] }[]
  indexes: { name: string; unique: boolean; columns: string[] }[]
}
export interface Meta { schemas: { name: string; tables: Table[] }[] }
export interface Snapshot { id: number; metadata_version: number; identity: Record<string, any>; meta: Meta; checksum: string; table_count: number; created_at: string; connection_name?: string; environment?: Env; engine?: Engine }

export interface SideRef { tables: { alias: string; schema: string; table: string }[]; joins: { type: 'inner' | 'left' | 'right' | 'full'; left?: string; right: string; on: [string, string, string, string][] }[] }
export interface Transform { op: string; args: (string | number)[] }
export type MapStatus = 'suggested' | 'accepted' | 'rejected' | 'manual' | 'needs_review'
export interface ColMap {
  id: string; source: { alias: string; column: string }; target: { alias: string; column: string }; source_transform: Transform[]; target_transform: Transform[]
  compare: boolean; mask: boolean; status: MapStatus; confidence?: number; reasons?: string[]; warnings?: string[]; alternatives?: { alias: string; column: string; confidence: number }[]
}
export interface Dataset {
  id: string; name: string; relation: '1:1' | '1:N' | 'N:1' | 'N:M'; source: SideRef; target: SideRef; columns: ColMap[]; key: string[]
  fallback_fingerprint?: boolean; policy?: Record<string, any>; cardinality?: string
}
export interface Mapping {
  id: number; project_id: number; name: string; source_connection_id: number; target_connection_id: number; draft: { datasets: Dataset[] }; draft_version: number
  versions: { id: number; version: number; status: string; doc_hash: string; note: string; source_snapshot_id: number; target_snapshot_id: number; created_at: string; approved_at: string | null; created_by_name?: string; approved_by_name?: string }[]
  source_snapshot_id: number | null; target_snapshot_id: number | null; my_role?: Role; updated_at: string
}
export interface MappingRow {
  id: number; name: string; source_connection_id: number; target_connection_id: number; updated_at: string; datasets: number; source_name: string; source_env: Env; source_engine: Engine
  target_name: string; target_env: Env; target_engine: Engine; latest_version: number | null; approved_version: number | null; draft_version: number
}
export interface Validation { ok: boolean; errors: string[]; warnings: string[]; datasets: Record<string, { errors: string[]; warnings: string[] }> }

export type FNode = { type: 'group'; op: 'and' | 'or'; not?: boolean; children: FNode[] } | { type: 'cond'; column: string; cmp: string; value?: any; value2?: any; values?: any[] }
export interface RunConfig { datasets?: string[] | null; mode: 'full' | 'filtered'; filters: Record<string, FNode>; policy: Record<string, any>; snapshot: 'consistent' | 'none' }
export interface Preflight {
  source: { name: string; engine: Engine; environment: Env; identity?: TestResult['identity'] }; target: Preflight['source']
  mapping: { name: string; version: number; status: string; source_snapshot: number; target_snapshot: number }
  datasets: { id: string; name: string; relation: string; filter: string | null; key: string[]; estimated_rows: number; estimated_bytes: number; partitions: number; key_indexed: Record<string, boolean>; columns: number; notes?: string[] }[]
  estimated_rows: number; estimated_bytes: number; mode: string; policy: Record<string, any>; snapshot: { strategy: string; source: string; target: string; note: string }
  limits: Record<string, number>; production: boolean; requires_ack: boolean; warnings: string[]; blockers: string[]; can_run: boolean
}
export type RunStatus = 'queued' | 'running' | 'pause_requested' | 'paused' | 'resume_requested' | 'cancel_requested' | 'cancelled' | 'completed' | 'completed_with_warnings' | 'partially_completed' | 'failed' | 'invalidated'
export interface Counts { [k: string]: number }
export interface RunDataset { dataset_id: string; name: string; status: string; counts: Counts; partitions: number; truncated: boolean; meta: { columns?: DsCol[]; filter?: string; policy?: Record<string, any>; snapshots?: Record<string, string>; estimated_rows?: number; fallback_fingerprint?: boolean }; error: string; error_code: string; duration_ms: number; started_at: string | null; finished_at: string | null }
export interface DsCol { id: string; source: string; target: string; source_type: string; target_type: string; fam: string; mask: boolean; key: boolean }
export interface Run {
  id: number; project_id: number; mapping_id: number; mapping_version_id: number; name: string; config: RunConfig; status: RunStatus; phase: string
  progress: { phase?: string; dataset?: string; rows_source?: number; rows_target?: number; throughput?: number; partitions_done?: number; partitions_total?: number }
  summary: Counts; consistency: { strategy?: string; status?: string; epochs?: { source: Record<string, any>; target: Record<string, any>; skew_seconds: number | null; opened_at: string }[]; warnings?: string[] }
  warnings: string[]; canon_version: string; hash_alg: string; attempts: number; error: string; error_code: string; owner: string; heartbeat_at: string | null
  created_at: string; started_at: string | null; finished_at: string | null; created_by_name?: string; my_role?: Role
  datasets?: RunDataset[]; partitions?: { total: number; completed: number; pending: number; running: number; failed: number; retries: number }
  mapping?: { name: string; version: number; source_name: string; source_env: Env; source_engine: Engine; target_name: string; target_env: Env; target_engine: Engine }
  mapping_name?: string; mapping_version?: number
}
export interface Diff {
  id: number; run_id?: number; dataset_id: string; part_no: number; diff_type: string; key_text: string; key_json: any; columns: { id?: string; status?: string; kind?: string; extra?: Record<string, any> }[]
  src: Record<string, any> | null; tgt: Record<string, any> | null; reviewed: boolean; disposition: string; review_comment: string; reviewed_by: number | null; reviewed_at: string | null
  reviewed_by_name?: string; dataset?: { name: string; meta: RunDataset['meta'] }
}

export const get = <T,>(path: string) => apiFetch<T>(`${API}${path}`)
export const send = <T,>(method: 'POST' | 'PATCH' | 'PUT' | 'DELETE', path: string, body?: unknown) =>
  apiFetch<T>(`${API}${path}`, { method, ...(body !== undefined ? { body } : {}) })
/** A text response (the printable HTML report), with the session's token. */
export async function getText(path: string): Promise<string> {
  const token = useAuthStore.getState().authToken
  const res = await fetch(`${BASE_URL}${API}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
  if (!res.ok) { let d = `HTTP ${res.status}`; try { const j = await res.json(); if (typeof j.detail === 'string') d = j.detail } catch { /* not JSON */ } throw new ApiError(res.status, d) }
  return res.text()
}
export const download = (path: string, name: string) => apiDownload(`${API}${path}`, name)

export const TERMINAL: RunStatus[] = ['completed', 'completed_with_warnings', 'partially_completed', 'failed', 'cancelled', 'invalidated']
export const isActive = (s: RunStatus) => !TERMINAL.includes(s) && s !== 'paused'
export const newId = (p: string) => `${p}_${Math.random().toString(36).slice(2, 10)}`
