// Navigation state of the studio: which workspace, project, mapping and run are open. Kept in the session, so a refresh
// returns to the same place; workspaces hand off to each other through `go` (e.g. starting a run opens the monitor on it).
import { create } from 'zustand'

export type Sub = 'overview' | 'projects' | 'connections' | 'schema' | 'mapping' | 'compare' | 'monitor' | 'results' | 'history' | 'reports' | 'admin'
export const SUBS: Sub[] = ['overview', 'projects', 'connections', 'schema', 'mapping', 'compare', 'monitor', 'results', 'history', 'reports', 'admin']

interface Nav {
  sub: Sub; projectId: number | null; mappingId: number | null; runId: number | null; versionId: number | null
  go: (sub: Sub, ids?: Partial<Pick<Nav, 'projectId' | 'mappingId' | 'runId' | 'versionId'>>) => void
  setProject: (id: number | null) => void
}

const KEY = 'ms.dbc.nav'
function load(): Partial<Nav> {
  try { return JSON.parse(sessionStorage.getItem(KEY) || '{}') } catch { return {} }
}
function save(n: Partial<Nav>) {
  try { sessionStorage.setItem(KEY, JSON.stringify({ sub: n.sub, projectId: n.projectId, mappingId: n.mappingId, runId: n.runId, versionId: n.versionId })) } catch { /* private mode */ }
}

const init = load()
export const useDbc = create<Nav>((set, get) => ({
  sub: SUBS.includes(init.sub as Sub) ? (init.sub as Sub) : 'overview',
  projectId: init.projectId ?? null, mappingId: init.mappingId ?? null, runId: init.runId ?? null, versionId: init.versionId ?? null,
  go: (sub, ids = {}) => { set({ sub, ...ids }); save(get()) },
  setProject: (id) => { set({ projectId: id, mappingId: null, runId: null, versionId: null }); save(get()) },
}))
