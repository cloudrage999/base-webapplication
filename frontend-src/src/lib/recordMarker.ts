import { apiFetch } from '@/lib/api'

/** While a scenario recording is running, the Orders tab tells it what the operator does (a file was loaded, a bulk send
 *  started) so the replay can show those events on its timeline and reproduce the same bursts. A no-op otherwise. */
let recording = false
export const setRecordingActive = (v: boolean) => { recording = v }
export function markRecording(kind: 'file' | 'send' | 'note', label: string, count?: number) {
  if (!recording) return
  void apiFetch('/api/scenarios/capture/marker', { method: 'POST', body: { kind, label: label.slice(0, 200), count } }).catch(() => {})
}
