import { useQuery } from '@tanstack/react-query'
import { apiFetch } from '@/lib/api'
import { useSessionStore } from '@/store/session'
import { useAuthStore } from '@/store/auth'

// GET /api/health/pipeline -- the user-scoped slice of the admin-only
// /api/diag/pipeline (queue depths, Redis RTT, event-loop lag, window room).
export interface PipelineHealth {
  status: 'ok' | 'degraded' | 'down'
  backend_id: string
  hub: string | null
  hub_connected: boolean
  response_queue_depth: number
  ws_send_queue: number
  kafka: { connected: boolean }
  redis_ms: number | null
  loop_lag_ms: number
  mmtp: { window_room: number; window_size: number; recv_buf_bytes: number; send_q_bytes: number; sync_rtt_ms: number } | null
  uptime_s: number
}

export function useHealth() {
  const hubConnected = useSessionStore((s) => s.hubConnected)
  const authed = useAuthStore((s) => s.isAuthenticated)
  return useQuery({
    queryKey: ['health-pipeline'],
    queryFn: () => apiFetch<PipelineHealth>('/api/health/pipeline'),
    enabled: authed,
    refetchInterval: hubConnected ? 2500 : 10000,
    refetchIntervalInBackground: false,
    staleTime: 1000,
    retry: 2,                 // one dropped poll must not flash "unreachable"
    retryDelay: 800,
  })
}
