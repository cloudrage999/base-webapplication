// Infrastructure Center: types, fetchers and formatters shared by its views.
import { apiFetch } from '@/lib/api'

export type ServerState = 'ok' | 'error' | 'hostkey' | 'hostkey_new' | 'connecting' | 'disabled' | 'remote_only'
export interface Summary {
  cpu?: number | null; iowait?: number | null; steal?: number | null; mem?: number | null; swap?: number | null; load1?: number | null; load_per_core?: number | null
  disk?: number | null; disk_mount?: string | null; inodes?: number | null; rx?: number | null; tx?: number | null; dr?: number | null; dw?: number | null
  procs?: number | null; zombies?: number | null; failed_services?: number | null; temp?: number | null; uptime_s?: number | null
}
export interface TransportErr { code: string; message: string; stage: string }
export interface OverviewServer {
  id: number; name: string; transport: 'ssh' | 'local'; host: string; port: number; enabled: boolean; tags: string[]; interval_s: number; profile: string
  os_family?: 'linux' | 'windows' | 'other'; protocols?: string[]
  state: ServerState; error?: TransportErr | null; t?: number; last_ok?: number | null; rtt_ms?: number | null; summary: Summary
  os?: string; os_version?: string; cpus?: number; mem_total?: number; hostname?: string; alerts: Record<string, number>; spark: (number | null)[][]
}
export interface Overview { servers: OverviewServer[]; counts: { servers: number; ok: number; down: number; alerts: number }; fields: string[]; t: number }

export interface ServerRow {
  id: number; name: string; transport: 'ssh' | 'local'; host: string; port: number; username: string; auth: 'password' | 'key'; profile: 'modern' | 'legacy'
  host_key: string; host_key_alg: string; jump_id: number | null; interval_s: number; enabled: boolean; tags: string[]; notes: string; log_paths: string[]
  has_password: boolean; has_key: boolean; inventory: Inventory
  os_family: 'linux' | 'windows' | 'other'; monitor: boolean; protocols: ('ssh' | 'rdp' | 'vnc')[]; rdp_port: number; vnc_port: number; rdp_domain: string; rdp_security: 'any' | 'nla' | 'tls' | 'rdp'; rdp_ignore_cert: boolean
}
export interface Inventory {
  hostname?: string; os?: string; os_version?: string; kernel?: string; arch?: string; cpu_model?: string; cpus?: number; sockets?: number; cores?: number
  init?: string; tools?: string[]; ssh_version?: string; virtualization?: string | null; timezone?: string; boot_time?: number | null; logs?: string[]
}
export interface Iface { name: string; rx_bytes: number; tx_bytes: number; rx_bps?: number | null; tx_bps?: number | null; rx_pps?: number | null; tx_pps?: number | null; err_per_s?: number | null; drop_per_s?: number | null; rx_errors: number; tx_errors: number; rx_drop: number; tx_drop: number }
export interface Disk { name: string; read_bps?: number | null; write_bps?: number | null; read_iops?: number | null; write_iops?: number | null; util_pct?: number | null; await_ms?: number | null; inflight?: number }
export interface Fs { mount: string; device: string; fstype: string; total: number; used: number; free: number; used_pct: number; inodes: number | null; inodes_used_pct: number | null; read_only: boolean }
export interface Proc { pid: number; ppid: number; name: string; user: string | null; state: string; cpu: number | null; cpu_norm: number | null; rss: number; vsz: number; threads: number; nice: number; priority: number; started: number | null; cpu_time_s: number }
export interface Detail {
  id?: number; state: ServerState; t?: number; rtt_ms?: number; live?: boolean; summary?: Summary; inventory?: Inventory; error?: TransportErr | null; last_ok?: number | null
  fast?: { cpu: Record<string, number> | null; cores: number[]; mem: Record<string, number | null>; load: Record<string, number | null>; uptime_s: number | null; net: Iface[]; disks: Disk[]; ctx_per_s?: number | null; forks_per_s?: number | null; procs_running?: number; procs_blocked?: number; swap_in_bps?: number | null; swap_out_bps?: number | null }
  slow?: { filesystems?: Fs[]; tcp?: Record<string, number>; listening?: { proto: string; port: number; scope: string }[]; snmp?: Record<string, number>; psi?: Record<string, number>; hw?: { temps: { name: string; celsius: number }[]; fans: { name: string; rpm: number }[] }; ifaces?: Record<string, { speed_mbps?: number | null; state?: string; addresses?: string[] }>; failed_services?: number | null; mhz?: number | null; procs_total?: number; zombies?: number }
  top?: Proc[]; ssh?: { server_version?: string; host_key?: string; host_key_alg?: string }; server: ServerRow; alerts: Alert[]; failures?: number
}
export interface Alert { id: number; rule_id: number | null; server_id: number; server?: string; metric: string; severity: 'info' | 'warning' | 'critical'; message: string; value: number | null; state: 'firing' | 'resolved'; started_at: number; resolved_at: number | null; acked_by: string | null; acked_at: number | null }
export interface Rule { id?: number; metric: string; op: '>' | '<'; threshold: number; for_s: number; severity: 'info' | 'warning' | 'critical'; server_id: number | null; enabled: boolean }
export interface Settings { allow_terminal: boolean; record_sessions: boolean; revalidation_grace_s: number; audit_policy: 'strict' | 'durable' | 'best_effort'; allow_process_control: boolean; allow_service_control: boolean; history_hours: number; ssh_available: boolean; collector: { leader: boolean; servers: number; cycles: number; errors: number; last_round_ms: number } }
export interface TestStage { stage: string; ok: boolean; ms?: number; code?: string; message?: string; server_version?: string }
export interface TestResult { ok: boolean; stages: TestStage[]; inventory?: Inventory; host_key?: string; host_key_alg?: string; host_key_status?: 'new' | 'pinned' | 'changed' | '' }
export interface History { fields: string[]; points: (number | null)[][]; resolution?: string }

export const infra = {
  overview: () => apiFetch<Overview>('/api/infra/overview'),
  detail: (id: number) => apiFetch<Detail>(`/api/infra/servers/${id}`),
  history: (id: number, range: string) => apiFetch<History>(`/api/infra/servers/${id}/history?range=${range}`),
  procs: (id: number) => apiFetch<{ t: number | null; procs: Proc[] }>(`/api/infra/servers/${id}/processes`),
  servers: () => apiFetch<ServerRow[]>('/api/infra/servers'),
  settings: () => apiFetch<Settings>('/api/infra/settings'),
  post: <T,>(url: string, body?: unknown) => apiFetch<T>(url, { method: 'POST', body }),
  put: <T,>(url: string, body: unknown) => apiFetch<T>(url, { method: 'PUT', body }),
  del: (url: string) => apiFetch<{ ok: boolean }>(url, { method: 'DELETE' }),
}

// ---- formatting ------------------------------------------------------------------------------------------------------------------
export const pct = (v: number | null | undefined, d = 0) => (v == null ? '–' : `${v.toFixed(d)}%`)
export function bytes(n: number | null | undefined, d = 1): string {
  if (n == null || Number.isNaN(n)) return '–'
  const u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let i = 0
  let v = Math.abs(n)
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${(n < 0 ? -v : v).toFixed(i === 0 ? 0 : d)} ${u[i]}`
}
export const rate = (n: number | null | undefined) => (n == null ? '–' : `${bytes(n)}/s`)
export function bits(n: number | null | undefined): string {          // network: bits per second, like every network tool
  if (n == null) return '–'
  const b = n * 8
  const u = ['bit/s', 'kbit/s', 'Mbit/s', 'Gbit/s', 'Tbit/s']
  let i = 0
  let v = b
  while (v >= 1000 && i < u.length - 1) { v /= 1000; i++ }
  return `${v.toFixed(v >= 100 || i === 0 ? 0 : 1)} ${u[i]}`
}
export function dur(s: number | null | undefined): string {
  if (s == null) return '–'
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60)
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : m ? `${m}m` : `${Math.floor(s)}s`
}
export function ago(t: number | null | undefined): string {
  if (!t) return 'never'
  const s = Math.max(0, Date.now() / 1000 - t)
  return s < 5 ? 'just now' : s < 60 ? `${Math.floor(s)} s ago` : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`
}
export const num = (v: number | null | undefined, d = 1) => (v == null ? '–' : v.toFixed(d))

/** green / amber / red by how close a percentage is to full */
export const level = (v: number | null | undefined, warn = 75, crit = 90): 'ok' | 'warn' | 'crit' | 'none' => (v == null ? 'none' : v >= crit ? 'crit' : v >= warn ? 'warn' : 'ok')
// status colours (reserved: never used for a data series) - always shown with an icon or a word as well
export const LEVEL_COLOR = { ok: '#0aac23', warn: '#e09c00', crit: '#dc3c3d', none: '#9ca3af' }

export const STATE_INFO: Record<ServerState, { label: string; tone: 'ok' | 'warn' | 'crit' | 'none' }> = {
  ok: { label: 'Online', tone: 'ok' }, error: { label: 'Unreachable', tone: 'crit' }, hostkey: { label: 'Host key changed', tone: 'crit' },
  hostkey_new: { label: 'Approve host key', tone: 'warn' }, connecting: { label: 'Connecting', tone: 'none' }, disabled: { label: 'Paused', tone: 'none' },
  remote_only: { label: 'Remote access only', tone: 'none' },
}
export const METRIC_LABEL: Record<string, string> = {
  down: 'Server unreachable', cpu: 'CPU %', mem: 'Memory %', disk: 'Fullest disk %', inodes: 'Inodes %', swap: 'Swap %', load: 'Load per core',
  iowait: 'I/O wait %', failed_services: 'Failed services', temp: 'Temperature °C',
}
