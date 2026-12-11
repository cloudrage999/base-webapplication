import { create } from 'zustand'

// "Scenario mode" for Generate Orders: while a scenario is chosen, generated
// orders are added to it as a new cohort instead of only being downloaded.
interface Ctx {
  scenarioId: number | null
  scenarioName: string
  set: (id: number | null, name?: string) => void
}
export const useScenarioCtx = create<Ctx>((set) => ({
  scenarioId: null,
  scenarioName: '',
  set: (id, name = '') => set({ scenarioId: id, scenarioName: name }),
}))

// "Open this scenario / run" requests from elsewhere in the app (e.g. the recorder in the status bar after a capture).
interface Nav {
  sid: number | null
  runId: string | null
  sub: 'design' | 'runs' | 'replay' | 'trend' | 'baseline' | null
  seq: number
  open: (sid: number, runId?: string | null, sub?: Nav['sub']) => void
}
export const useScenarioNav = create<Nav>((set) => ({
  sid: null, runId: null, sub: null, seq: 0,
  open: (sid, runId = null, sub = 'replay') => set((s) => ({ sid, runId, sub, seq: s.seq + 1 })),
}))

// "Start recording" requests from the Scenarios tab (the Record dialog lives in the status bar's RecordControl).
export const useRecordUi = create<{ seq: number; request: () => void }>((set) => ({ seq: 0, request: () => set((s) => ({ seq: s.seq + 1 })) }))
