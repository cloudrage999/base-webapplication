/** Drag a scenario from the scenario list into a run group (Run in order). A group holds scenarios, not runs: a scenario is sent with its own expected results. */
const MIME = 'application/x-scn-scenario'
export interface DragScenario { id: number; name: string }
export const startScenarioDrag = (e: React.DragEvent, s: DragScenario) => { e.dataTransfer.setData(MIME, JSON.stringify(s)); e.dataTransfer.setData('text/plain', s.name); e.dataTransfer.effectAllowed = 'copyMove' }
export const hasScenarioDrag = (e: React.DragEvent) => Array.from(e.dataTransfer.types).includes(MIME)
export const readScenarioDrag = (e: React.DragEvent): DragScenario | null => { try { const v = e.dataTransfer.getData(MIME); return v ? JSON.parse(v) : null } catch { return null } }
