// Shapes returned by GET /api/hubmetrics/live (backend/app/lab.py snapshot()).
export interface LatencyGroup {
  count: number
  min: number
  mean: number
  p50: number
  p90: number
  p99: number
  p999: number
  max: number
}
export interface LabMetrics {
  duration_s: number
  sent: number
  received: number
  pending_max: number
  throughput: { sent_per_s: number; recv_per_s: number }
  latency_ms: Record<'accepted' | 'rejected' | 'executed' | 'other' | 'all', LatencyGroup>
  histogram: { edges_ms: number[]; accepted: number[]; rejected: number[]; executed: number[] }
  by_type: Record<string, { count: number; p50: number; p99: number }>
  rejects: { total: number; by_type: Record<string, number>; by_reason: Record<string, number> }
  sync_rtt_ms: { count: number; p50: number; p99: number; max: number } | null
  unanswered: number
  fill_violations: number
}
