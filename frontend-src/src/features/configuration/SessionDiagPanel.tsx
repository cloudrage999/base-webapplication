import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'
import { apiFetch } from '@/lib/api'
import { Button } from '@/components/ui/button'

interface DiagEvent {
  id: number
  time?: number
  level: string
  kind: string
  message: string
  hint?: string
  source?: string
}
interface FaultInfo {
  enabled: boolean
  engine: string
  faults: { name: string; description: string; roles: string[]; supported: boolean }[]
}

const LEVEL_CLASS: Record<string, string> = {
  error: 'text-danger',
  warn: 'text-warning',
  info: 'text-muted-foreground',
}

/** Live "what did the hub say / what did the app do" log for one running session, plus (admin) fault injection. */
export function SessionDiagPanel({ hubName, isAdmin }: { hubName: string; isAdmin: boolean }) {
  const [open, setOpen] = useState(false)
  const [events, setEvents] = useState<DiagEvent[]>([])
  const cursor = useRef<Record<string, number>>({ manager: 0, sender: 0, receiver: 0 })
  const [fault, setFault] = useState('')
  const [role, setRole] = useState<'sender' | 'receiver'>('sender')

  useEffect(() => {
    if (!open) return
    let stop = false
    const tick = async () => {
      try {
        const c = cursor.current
        const r = await apiFetch<{ events: DiagEvent[]; cursor: Record<string, number> }>(
          `/api/session/events?hub_name=${encodeURIComponent(hubName)}&manager=${c.manager}&sender=${c.sender}&receiver=${c.receiver}`,
        )
        if (stop) return
        cursor.current = { ...c, ...r.cursor }
        if (r.events.length) setEvents((prev) => [...prev, ...r.events].slice(-200))
      } catch {
        /* session may have just ended */
      }
    }
    void tick()
    const t = setInterval(() => void tick(), 2000)
    return () => {
      stop = true
      clearInterval(t)
    }
  }, [open, hubName])

  const faults = useQuery({
    queryKey: ['session-faults', hubName],
    queryFn: () => apiFetch<FaultInfo>(`/api/session/faults?hub_name=${encodeURIComponent(hubName)}`),
    enabled: open && isAdmin,
  })

  const arm = async () => {
    try {
      await apiFetch('/api/session/fault', { method: 'POST', body: JSON.stringify({ hub_name: hubName, fault, role }) })
      toast.success(`Fault "${fault}" armed on ${role}: it fires once on the next matching message`)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not arm fault')
    }
  }

  return (
    <div className="mt-2 border-t border-border pt-2">
      <Button variant="ghost" size="sm" onClick={() => setOpen((o) => !o)}>
        {open ? 'Hide session events' : 'Session events'}
      </Button>
      {open && (
        <div className="mt-1 space-y-2">
          <div className="max-h-48 overflow-y-auto rounded-md border border-border bg-muted/30 p-2 font-mono text-xs">
            {events.length === 0 && <p className="text-muted-foreground">No events yet.</p>}
            {events.map((e) => (
              <div key={`${e.source}-${e.id}`} className={LEVEL_CLASS[e.level] ?? ''}>
                [{e.source}] {e.message}
                {e.hint ? <div className="pl-4 opacity-80">{e.hint}</div> : null}
              </div>
            ))}
          </div>
          {isAdmin && faults.data?.enabled && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <select className="h-8 rounded-md border border-border bg-background px-2" value={fault} onChange={(e) => setFault(e.target.value)}>
                <option value="">Fault…</option>
                {faults.data.faults.filter((f) => f.supported && f.roles.includes(role)).map((f) => (
                  <option key={f.name} value={f.name} title={f.description}>{f.name}</option>
                ))}
              </select>
              <select className="h-8 rounded-md border border-border bg-background px-2" value={role} onChange={(e) => setRole(e.target.value as 'sender' | 'receiver')}>
                <option value="sender">sender</option>
                <option value="receiver">receiver</option>
              </select>
              <Button size="sm" variant="outline" disabled={!fault} onClick={() => void arm()}>Arm once</Button>
            </div>
          )}
          {isAdmin && faults.data && !faults.data.enabled && (
            <p className="text-xs text-muted-foreground">Fault injection is off (needs FAULT_INJECTION_ENABLED, the hub's fault flag, and HUBD_ALLOW_FAULTS for hubd).</p>
          )}
        </div>
      )}
    </div>
  )
}
