/** One short explanation per chart / gauge, shown in the (i) in its corner: what it shows, and what to take from it.
 *  Keyed by the chart id (ChartFrame ids and the monitoring tiles); `chartInfo` also matches by prefix. Keep each text to two sentences. */
const INFO: Record<string, string> = {
  'ring:Redis memory': 'Redis holds sign-in sessions, caches and live messages in memory. Near its limit it starts evicting cached data.',
  'kpi:Containers up': 'Running containers out of all the product\'s containers. Anything less than all of them needs a look in the table below.',
  'kpi:Firing alerts': 'Prometheus alerts firing right now. Their names are listed under Alerts.',
  'kpi:Event-loop lag p99': 'How late the backend runs its work (slowest 1 in 100). Under 50 ms is healthy; above 100 ms the app feels slow.',
  'kpi:People online': 'People with the app open in a browser right now.',
  'sec:Data stores & queues': 'Health of the supporting services: Redis, PostgreSQL and the live browser connections.',
  'ring:Host CPU': 'Share of the server CPU in use. Above 85% the app will start to queue work.',
  'ring:Host RAM': 'Share of the server memory in use. Above 85% risks the system killing a service.',
  'ring:Disk /': 'Share of the main disk in use. Backups and logs fill it; above 85% clean up or enlarge it.',
  'sec:Containers': 'Every service container: running state, CPU, memory against its limit, throttling and restarts. Restarts or throttling are the signs to look at.',
}

/** Longest matching key wins: "tl:replay:overlay:rate" finds "tl:replay:overlay". */
export function chartInfo(id: string): string | undefined {
  if (INFO[id]) return INFO[id]
  let best: string | undefined
  for (const k of Object.keys(INFO)) if (id.startsWith(k) && (!best || k.length > best.length)) best = k
  return best ? INFO[best] : undefined
}
