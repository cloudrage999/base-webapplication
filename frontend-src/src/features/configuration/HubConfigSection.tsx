import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  CheckCircle2,
  Copy,
  Database,
  Download,
  Pencil,
  Plug,
  Plus,
  Server,
  Settings2,
  Trash2,
  Unplug,
  Upload,
  XCircle,
  SlidersHorizontal,
} from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { alertDialog, confirmDialog } from '@/store/confirm'
import { useAuthStore } from '@/store/auth'
import { useSessionStore } from '@/store/session'
import { logOperation } from '@/store/oplog'
import { noteLocalDisconnect, refreshSessionInfo } from '@/lib/session-sync'
import { queryClient } from '@/lib/queryClient'
import { wsManager } from '@/lib/websocket'
import { shareToTeam } from '@/lib/teamShare'
import { Share2 } from 'lucide-react'
import { downloadJson, sanitizeFilename } from '@/lib/export'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import { Checkbox } from '@/components/ui/checkbox'
import { PasswordInput } from '@/components/ui/password-input'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog'
import { TestResultDialog } from './TestResultDialog'
import type {
  DbClientInfo,
  DbConfig,
  DbConfigListResponse,
  DbConfigPayload,
  DbTestResponse,
  HubConfig,
  HubConfigDetail,
  HubConfigPayload,
  HubTestConnectionResult,
  SessionCreateResponse,
  SessionEndResponse,
  SystemConfigListResponse,
  SystemConfigRow,
} from '@/types/api'

import { ExportSelectDialog } from './ExportSelectDialog'
import { SessionDiagPanel } from './SessionDiagPanel'

export function HubConfigSection() {
  const queryClient = useQueryClient()
  const { currentHubName, hubConnected, setHub, liveHubs } = useSessionStore()
  const isAdmin = useAuthStore((st) => st.role === 'admin')

  const [formOpen, setFormOpen] = useState(false)
  const [formMode, setFormMode] = useState<'add' | 'edit' | 'clone'>('add')
  const [formInitial, setFormInitial] = useState<HubConfigDetail | null>(null)

  const [testOpen, setTestOpen] = useState(false)
  const [testHub, setTestHub] = useState<HubConfig | null>(null)
  const [testResult, setTestResult] = useState<HubTestConnectionResult | null>(null)
  const [testError, setTestError] = useState<string | null>(null)
  const [testing, setTesting] = useState(false)

  const [exportOpen, setExportOpen] = useState(false)
  const [importQueue, setImportQueue] = useState<HubConfigDetail[] | null>(null)
  const [importIndex, setImportIndex] = useState(0)
  const importInputRef = useRef<HTMLInputElement>(null)

  const {
    data: hubs = [],
    isLoading,
    error,
  } = useQuery({
    queryKey: ['config', 'hubs'],
    queryFn: () => apiFetch<HubConfig[]>('/api/config/hubs'),
  })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['config', 'hubs'] })

  const saveMutation = useMutation({
    mutationFn: (payload: HubConfigPayload) => apiFetch('/api/config/hub', { method: 'POST', body: payload }),
    onSuccess: (_d, payload) => {
      invalidate()
      toast.success(payload.original_hub_name ? 'Hub renamed and updated' : formMode === 'add' ? 'Hub created' : 'Hub updated')

      // Import chain: if this save was part of a walk-through-each-item
      // import, open the next queued item instead of just closing.
      if (importQueue) {
        const nextIndex = importIndex + 1
        if (nextIndex < importQueue.length) {
          const next = importQueue[nextIndex]
          setImportIndex(nextIndex)
          setFormMode('add')
          setFormInitial(next)
          const taken = hubs.some((h) => h.hub_name === next.hub_name)
          toast.info(
            taken
              ? `"${next.hub_name}" (${nextIndex + 1}/${importQueue.length}) — this name already exists, change it, then enter passwords and Save.`
              : `Importing "${next.hub_name}" (${nextIndex + 1}/${importQueue.length}) — enter passwords, then Save.`,
          )
          return
        }
        setImportQueue(null)
        toast.success(`Import complete — ${importQueue.length} hub(s) imported.`)
      }
      setFormOpen(false)
    },
    onError: (err: Error) => toast.error(err.message),
  })

  const deleteMutation = useMutation({
    mutationFn: (hubName: string) => apiFetch(`/api/config/hub/${encodeURIComponent(hubName)}`, { method: 'DELETE' }),
    onSuccess: (_d, hubName) => {
      invalidate()
      if (hubName === currentHubName) setHub('', false)
      toast.success(`Hub "${hubName}" deleted`)
    },
    onError: (err: Error) => toast.error(err.message),
  })

  // Port of connectToHub(): refuses to start a second session while one is
  // already active on a different hub (the legacy "Already Connected"
  // modal), then creates the session and pushes the status into the shared
  // session store, so the Orders tab's status panel, the Dashboard and the
  // header all update at once -- not just this card grid.
  const connectMutation = useMutation({
    mutationFn: (hubName: string) =>
      apiFetch<SessionCreateResponse & { current_counter?: number | null; stats?: { sent: number; accepted: number } }>(
        '/api/sessions/create',
        { method: 'POST', body: { hub_name: hubName } },
      ),
    onSuccess: (data, hubName) => {
      useSessionStore.getState().upsertLiveHub(hubName, data.status === 'created' ? 'connecting' : 'active')
      if (useSessionStore.getState().currentHubName && useSessionStore.getState().currentHubName !== hubName) useSessionStore.getState().requestOrdersReset()
      setHub(hubName, true)
      // A brand-new session must be restorable again (legacy
      // resetSessionRestorationFlag on disconnect/session_ended) -- the
      // WebSocket session_ready that follows runs the restore.
      useSessionStore.getState().resetRestoreFlag()
      useSessionStore.getState().setSessionStatus(data.status || 'connecting', {
        counter: data.current_counter ?? null,
        stats: data.stats ?? { sent: 0, accepted: 0 },
      })
      invalidate()
      queryClient.invalidateQueries({ queryKey: ['dashboard-status'] })
      logOperation(`🔌 Session created for ${hubName} (${data.status})`, 'success')
      alertDialog({
        type: 'success',
        title: 'Session Created',
        message: `Session ${data.status === 'already_active' ? 'was already active' : 'created'} for "${hubName}".\nStatus: ${data.status}`,
      })
    },
    onError: (err: Error) =>
      alertDialog({ type: 'error', title: 'Session Creation Failed', message: err.message }),
  })

  const handleConnect = (hubName: string) => {
    // Several hubs can be connected at the same time; the newly connected one becomes the one on screen.
    connectMutation.mutate(hubName)
  }

  // Port of disconnectFromHub(): ends the session, then fully resets the
  // Orders tab (legacy clearOrdersTabState: statistics, both charts,
  // Order History, Operation Log, the loaded bulk file, the raw-order
  // box...) because disconnecting is a genuine session boundary -- you may
  // be about to connect to a completely different hub. Orders is mounted
  // permanently in this app, so without the explicit reset it would keep
  // showing the previous hub's numbers/history.
  const disconnectMutation = useMutation({
    mutationFn: (hubName: string) =>
      apiFetch<SessionEndResponse>('/api/sessions/end', { method: 'POST', body: { hub_name: hubName } }),
    onSuccess: (data, hubName) => {
      noteLocalDisconnect()
      useSessionStore.getState().removeLiveHub(hubName)
      if (hubName === useSessionStore.getState().currentHubName) {
        setHub('', false)
        useSessionStore.getState().requestOrdersReset()
      }
      if (hubName === useSessionStore.getState().currentHubName || !useSessionStore.getState().currentHubName) {
        useSessionStore.getState().resetRestoreFlag()
        useSessionStore.getState().setSessionStatus('ended')
      }
      wsManager.resetDedup()
      invalidate()
      queryClient.invalidateQueries({ queryKey: ['dashboard-status'] })
      const stats = data.final_stats || { sent: 0, accepted: 0 }
      alertDialog({
        type: 'success',
        title: 'Session Ended',
        message:
          `Final stats for "${hubName}":\n${stats.sent} sent · ${stats.accepted} accepted` + (data.error ? `\n(${data.error})` : ''),
      })
    },
    onError: (err: Error) => {
      alertDialog({ type: 'error', title: 'Session End Error', message: err.message })
      // The server may still consider the session alive -- re-read it so
      // the cards/buttons reflect reality rather than the failed click.
      void refreshSessionInfo()
    },
  })

  const openAdd = () => {
    setFormMode('add')
    setFormInitial(null)
    setFormOpen(true)
  }

  const openEdit = async (hub: HubConfig) => {
    try {
      const detail = await apiFetch<HubConfigDetail>(`/api/config/hub/${encodeURIComponent(hub.hub_name)}`)
      setFormMode('edit')
      setFormInitial(detail)
      setFormOpen(true)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to load configuration')
    }
  }

  const openClone = async (hub: HubConfig) => {
    try {
      const detail = await apiFetch<HubConfigDetail>(`/api/config/hub/${encodeURIComponent(hub.hub_name)}`)
      setFormMode('clone')
      setFormInitial({ ...detail, hub_name: `${detail.hub_name}-copy` })
      setFormOpen(true)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to load configuration')
    }
  }

  const handleDelete = async (hub: HubConfig) => {
    const ok = await confirmDialog({
      title: 'Delete Hub',
      message: `Are you sure you want to delete hub "${hub.hub_name}"?`,
      confirmLabel: 'Delete',
      destructive: true,
    })
    if (ok) deleteMutation.mutate(hub.hub_name)
  }

  const handleQuickTest = async (hub: HubConfig) => {
    setTestHub(hub)
    setTestOpen(true)
    setTesting(true)
    setTestResult(null)
    setTestError(null)
    try {
      const data = await apiFetch<HubTestConnectionResult>('/api/config/test-connection', {
        method: 'POST',
        body: { hub_name: hub.hub_name },
      })
      setTestResult(data)
    } catch (err) {
      setTestError(err instanceof Error ? err.message : 'Test failed')
    } finally {
      setTesting(false)
    }
  }

  const handleExportSelection = (selected: HubConfig[]) => {
    for (const hub of selected) {
      downloadJson(`${sanitizeFilename(hub.hub_name)}.json`, {
        version: '5.0',
        type: 'hub',
        exported_at: new Date().toISOString(),
        hubs: [
          {
            hub_name: hub.hub_name,
            server_ip: hub.server_ip,
            sender_port: hub.sender_port,
            receiver_port: hub.receiver_port,
            sender_username: hub.sender_username,
            receiver_username: hub.receiver_username,
          },
        ],
      })
    }
    toast.success(`Exported ${selected.length} hub(s)`)
    setExportOpen(false)
  }

  const handleImportFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    const reader = new FileReader()
    reader.onload = (ev) => {
      try {
        const data = JSON.parse(String(ev.target?.result))
        const importedHubs: HubConfigDetail[] = Array.isArray(data.hubs) ? data.hubs : []
        if (importedHubs.length === 0) {
          toast.error('This file has no hub configuration(s) to import. Use the Database Configuration Import button for DB config files.')
          return
        }
        setImportQueue(importedHubs)
        setImportIndex(0)
        const first = importedHubs[0]
        setFormMode('add')
        setFormInitial(first)
        setFormOpen(true)
        const taken = hubs.some((h) => h.hub_name === first.hub_name)
        toast.info(
          `Found ${importedHubs.length} hub(s). Passwords aren't exported — ` +
            (taken
              ? `"${first.hub_name}" already exists, change the name, `
              : `re-enter them for "${first.hub_name}", `) +
            'then Save. Next item opens automatically.',
        )
      } catch (err) {
        toast.error(`Import failed: ${err instanceof Error ? err.message : 'invalid file'}`)
      }
    }
    reader.readAsText(file)
  }

  return (
    <Card className="border-t-4 border-t-blue-400">
      <CardHeader className="flex flex-wrap items-center justify-between gap-2 border-none pb-0">
        <SectionPill icon={Server} color="blue" className="mb-0">
          Hub Configuration
        </SectionPill>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="aqua" disabled={hubs.length === 0} onClick={() => setExportOpen(true)}>
            <Download className="h-3.5 w-3.5" /> Export
          </Button>
          <Button size="sm" variant="vivid" onClick={() => importInputRef.current?.click()}>
            <Upload className="h-3.5 w-3.5" /> Import
          </Button>
          <input
            ref={importInputRef}
            type="file"
            accept="application/json"
            className="hidden"
            onChange={handleImportFile}
          />
          <Button size="sm" variant="success" onClick={openAdd}>
            <Plus className="h-3.5 w-3.5" /> Add Hub
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        {error && (
          <p className="p-6 text-center text-danger">Failed to load hubs: {(error as Error).message}</p>
        )}
        {!error && isLoading && <p className="p-6 text-center text-gray-400">Loading hubs…</p>}
        {!error && !isLoading && hubs.length === 0 && (
          <div className="p-10 text-center text-gray-500">
            <p>No hub configurations yet.</p>
            <Button className="mt-4" variant="success" onClick={openAdd}>
              <Plus className="h-3.5 w-3.5" /> Add First Hub
            </Button>
          </div>
        )}
        {!error && hubs.length > 0 && (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {hubs.map((hub) => {
              const isCurrent = hub.hub_name === currentHubName
              const live = hub.hub_name in liveHubs
              const lockedByOther = live                       // a running session blocks edit/clone/delete of its own hub only
              return (
                <div key={hub.hub_name} className={`hover-pop relative overflow-hidden rounded-2xl border-2 p-4 shadow-card ${isCurrent && live ? 'border-emerald-400/70 bg-gradient-to-br from-emerald-500/10 via-surface to-surface' : live ? 'border-sky-400/60 bg-gradient-to-br from-sky-500/10 via-surface to-surface' : 'border-border bg-surface'}`}>
                  <span aria-hidden className={`absolute inset-y-0 start-0 w-1.5 ${live ? (isCurrent ? 'bg-emerald-500' : 'bg-sky-500') : 'bg-gray-300'}`} />
                  <div className="mb-2 flex items-start justify-between">
                    <div>
                      <h3 className="flex items-center gap-2 font-semibold">
                        <span className={`relative flex h-2.5 w-2.5 shrink-0 rounded-full ${live ? (isCurrent ? 'bg-emerald-500' : 'bg-sky-500') : 'bg-gray-300'}`}>{live && <span className="absolute inset-0 animate-ping rounded-full bg-current opacity-40" />}</span><Server className="h-4 w-4 text-primary" /> {hub.hub_name}
                      </h3>
                      {live && (
                        <Badge variant={isCurrent ? 'success' : 'info'} className="mt-1">
                          {isCurrent ? 'Active Session · viewing' : 'Session running'}
                        </Badge>
                      )}
                      {live && !!hub.session_stale?.length && (
                        <Badge variant="warning" className="ml-1 mt-1" title={`Changed since connect: ${hub.session_stale.join(', ')}`}>
                          Reconnect to apply
                        </Badge>
                      )}
                    </div>
                    <div className="flex gap-1">
                      <Button variant="ghost" size="icon" title="Share with a team group (no passwords)" aria-label="Share hub configuration" onClick={() => shareToTeam({ kind: 'hub_config', title: `Hub ${hub.hub_name}`, payload: { hub_name: hub.hub_name, server_ip: hub.server_ip, sender_port: hub.sender_port, receiver_port: hub.receiver_port, sender_username: hub.sender_username, receiver_username: hub.receiver_username } })}>
                        <Share2 className="h-3.5 w-3.5" />
                      </Button>
                      <Button variant="ghost" size="icon" title={live ? "Edit (rate/fault settings apply live; rename needs disconnect)" : "Edit"} onClick={() => openEdit(hub)}>
                        <Pencil className="h-3.5 w-3.5" />
                      </Button>
                      <Button variant="ghost" size="icon" title="Clone" disabled={lockedByOther} onClick={() => openClone(hub)}>
                        <Copy className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        title="Delete"
                        disabled={lockedByOther}
                        className="text-danger hover:bg-fill-danger hover:text-white"
                        onClick={() => handleDelete(hub)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                  <div className="space-y-1 text-sm text-gray-600">
                    <div>{hub.server_ip}</div>
                    {hub.sender_port ? <div>Sender: {hub.sender_port} ({hub.sender_username})</div> : <div className="text-muted-foreground">Sender: not used (receiver only)</div>}
                    {hub.receiver_port ? <div>Receiver: {hub.receiver_port} ({hub.receiver_username})</div> : <div className="text-muted-foreground">Receiver: not used (sender only)</div>}
                  </div>
                  <div className="mt-4 flex gap-2">
                    <Button
                      size="sm"
                      variant="success"
                      className="h-10 flex-1 rounded-xl text-sm font-extrabold shadow-md transition-transform hover:shadow-lg active:translate-y-0 disabled:shadow-none"
                      disabled={connectMutation.isPending || (live && isCurrent)}
                      onClick={() => (live ? useSessionStore.getState().switchHub(hub.hub_name) : handleConnect(hub.hub_name))}
                    >
                      <Plug className="h-3.5 w-3.5" /> {live ? (isCurrent ? 'Viewing' : 'Switch to') : 'Connect'}
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      className="h-10 flex-1 rounded-xl text-sm font-extrabold shadow-md transition-transform hover:shadow-lg active:translate-y-0 disabled:shadow-none"
                      disabled={!live || disconnectMutation.isPending}
                      onClick={() => disconnectMutation.mutate(hub.hub_name)}
                    >
                      <Unplug className="h-3.5 w-3.5" /> Disconnect
                    </Button>
                    <Button size="sm" variant="info" className="h-10 rounded-xl px-4 text-sm font-extrabold shadow-md transition-transform hover:shadow-lg active:translate-y-0 disabled:shadow-none" disabled={lockedByOther} onClick={() => handleQuickTest(hub)}>
                      Test
                    </Button>
                  </div>
                  {live && <SessionDiagPanel hubName={hub.hub_name} isAdmin={isAdmin} />}
                </div>
              )
            })}
          </div>
        )}
      </CardContent>

      <HubFormDialog
        open={formOpen}
        onOpenChange={setFormOpen}
        mode={formMode}
        initial={formInitial}
        existingNames={hubs.map((h) => h.hub_name)}
        onSave={(payload) => saveMutation.mutate(payload)}
        submitting={saveMutation.isPending}
      />

      <TestResultDialog
        open={testOpen}
        onOpenChange={setTestOpen}
        kind="hub"
        title={testHub?.hub_name ?? ''}
        subtitle={testHub?.server_ip}
        testing={testing}
        error={testError ? `Test failed: ${testError}` : null}
        onRetry={testHub ? () => handleQuickTest(testHub) : undefined}
        rows={
          testResult
            ? [
                ...(testResult.sender_port.status === 'skipped' ? [] : [{ label: 'Sender port', value: `${testHub?.server_ip}:${testHub?.sender_port}`, status: testResult.sender_port.status === 'ok' ? 'ok' as const : 'fail' as const, detail: testResult.sender_port.status === 'ok' ? undefined : testResult.sender_port.detail }]),
                ...(testResult.receiver_port.status === 'skipped' ? [] : [{ label: 'Receiver port', value: `${testHub?.server_ip}:${testHub?.receiver_port}`, status: testResult.receiver_port.status === 'ok' ? 'ok' as const : 'fail' as const, detail: testResult.receiver_port.status === 'ok' ? undefined : testResult.receiver_port.detail }]),
              ]
            : []
        }
      />

      <ExportSelectDialog
        open={exportOpen}
        onOpenChange={setExportOpen}
        title="Export Hub Configuration(s)"
        items={hubs.map((h) => ({ key: h.hub_name, label: h.hub_name }))}
        onConfirm={(keys) => handleExportSelection(hubs.filter((h) => keys.includes(h.hub_name)))}
      />
    </Card>
  )
}

export function PortStatusIcon({ status }: { status: string }) {
  return status === 'ok' ? (
    <CheckCircle2 className="h-4 w-4 text-success" />
  ) : (
    <XCircle className="h-4 w-4 text-danger" />
  )
}

export interface HubFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  mode: 'add' | 'edit' | 'clone'
  initial: HubConfigDetail | null
  existingNames: string[]
  onSave: (payload: HubConfigPayload) => void
  submitting: boolean
}

export function HubFormDialog({ open, onOpenChange, mode, initial, existingNames, onSave, submitting }: HubFormDialogProps) {
  const isEdit = mode === 'edit'
  const [hubName, setHubName] = useState('')
  const [serverIp, setServerIp] = useState('')
  const [senderPort, setSenderPort] = useState('')
  const [receiverPort, setReceiverPort] = useState('')
  const [senderUsername, setSenderUsername] = useState('')
  const [senderPassword, setSenderPassword] = useState('')
  const [receiverUsername, setReceiverUsername] = useState('')
  const [receiverPassword, setReceiverPassword] = useState('')
  // Sender and receiver are independent: a hub can be configured with both (orders + responses), only a sender
  // (a producer that just sends) or only a receiver (a subscriber that just listens).
  const [role, setRole] = useState<'both' | 'sender' | 'receiver'>('both')
  // Per-hub profile + rate limits (0 = no limit / profile default)
  const [profile, setProfile] = useState('custom')
  const [windowSize, setWindowSize] = useState('')
  const [rateLimit, setRateLimit] = useState('0')
  const [rateBurst, setRateBurst] = useState('0')
  const [hubRateLimit, setHubRateLimit] = useState('0')
  const [rateMode, setRateMode] = useState<'shape' | 'refuse'>('shape')
  const [allowFaults, setAllowFaults] = useState(false)
  const profiles = useQuery({
    queryKey: ['config', 'hub-profiles'],
    queryFn: () => apiFetch<{ profiles: { name: string; label?: string; window_size?: number | null; rate_limit?: number }[] }>('/api/config/hub-profiles'),
    enabled: open,
  })
  const isAdmin = useAuthStore((st) => st.role === 'admin')

  useEffect(() => {
    if (!open) return
    const hasS = !!initial && !!initial.sender_port && !!initial.sender_username
    const hasR = !!initial && !!initial.receiver_port && !!initial.receiver_username
    setRole(!initial || (hasS && hasR) ? 'both' : hasS ? 'sender' : 'receiver')
    setHubName(initial?.hub_name ?? '')
    setServerIp(initial?.server_ip ?? '')
    setSenderPort(initial?.sender_port ? String(initial.sender_port) : '')
    setReceiverPort(initial?.receiver_port ? String(initial.receiver_port) : '')
    setSenderUsername(initial?.sender_username ?? '')
    setSenderPassword('')
    setReceiverUsername(initial?.receiver_username ?? '')
    setReceiverPassword('')
    setProfile(initial?.profile ?? 'custom')
    setWindowSize(initial?.window_size ? String(initial.window_size) : '')
    setRateLimit(String(initial?.rate_limit ?? 0))
    setRateBurst(String(initial?.rate_burst ?? 0))
    setHubRateLimit(String(initial?.hub_rate_limit ?? 0))
    setRateMode(initial?.rate_mode ?? 'shape')
    setAllowFaults(!!initial?.allow_fault_injection)
  }, [open, initial])

  const applyLoopback = async () => {
    try {
      const p = await apiFetch<{ server_ip: string; sender_port: number; receiver_port: number; sender_username?: string; receiver_username?: string }>('/api/config/hub-presets/loopback')
      setServerIp(p.server_ip); setSenderPort(String(p.sender_port)); setReceiverPort(String(p.receiver_port))
      if (p.sender_username) setSenderUsername(p.sender_username)
      if (p.receiver_username) setReceiverUsername(p.receiver_username)
      setRole('both')
    } catch {
      toast.error('Could not load the loopback preset')
    }
  }

  const handleSubmit = () => {
    const name = hubName.trim()
    const ip = serverIp.trim()
    const sUser = senderUsername.trim()
    const rUser = receiverUsername.trim()
    const useS = role !== 'receiver'
    const useR = role !== 'sender'
    const sPort = useS ? parseInt(senderPort, 10) : 0
    const rPort = useR ? parseInt(receiverPort, 10) : 0

    if (!name || !ip || (useS && (!sPort || !sUser)) || (useR && (!rPort || !rUser))) {
      toast.error('Please fill all required fields')
      return
    }
    // a side that was not configured before needs its password now; a configured one may keep it
    const hadS = !!initial?.sender_port && !!initial?.sender_username
    const hadR = !!initial?.receiver_port && !!initial?.receiver_username
    if ((useS && !senderPassword && (!isEdit || !hadS)) || (useR && !receiverPassword && (!isEdit || !hadR))) {
      toast.error('Passwords are required for new hubs')
      return
    }
    const bounded: [string, string][] = [
      ['Hub name', name],
      ['Server IP/Hostname', ip],
    ]
    if (useS) bounded.push(['Sender username', sUser])
    if (useR) bounded.push(['Receiver username', rUser])
    if (useS && senderPassword) bounded.push(['Sender password', senderPassword])
    if (useR && receiverPassword) bounded.push(['Receiver password', receiverPassword])
    for (const [label, value] of bounded) {
      if (value.length < 3 || value.length > 24) {
        toast.error(`${label} must be 3-24 characters`)
        return
      }
    }
    if (mode === 'add' && existingNames.includes(name)) {
      toast.error(`A hub named "${name}" already exists — please change the name before saving.`)
      return
    }
    if ((useS && (sPort < 1 || sPort > 65535)) || (useR && (rPort < 1 || rPort > 65535))) {
      toast.error('Ports must be between 1 and 65535')
      return
    }

    const num = (v: string) => Math.max(0, parseInt(v, 10) || 0)
    const win = windowSize.trim() ? parseInt(windowSize, 10) : null
    if (win !== null && (!(win >= 1) || win > 100000)) {
      toast.error('Window size must be between 1 and 100000 (or empty for the profile default)')
      return
    }
    onSave({
      profile,
      window_size: win,
      rate_limit: num(rateLimit),
      rate_burst: num(rateBurst),
      hub_rate_limit: num(hubRateLimit),
      rate_mode: rateMode,
      ...(isAdmin ? { allow_fault_injection: allowFaults } : {}),
      hub_name: name,
      original_hub_name: isEdit ? (initial?.hub_name ?? null) : null,
      server_ip: ip,
      sender_port: sPort,
      receiver_port: rPort,
      sender_username: useS ? sUser : '',
      sender_password: useS ? senderPassword || 'KEEP_EXISTING' : '',
      receiver_username: useR ? rUser : '',
      receiver_password: useR ? receiverPassword || 'KEEP_EXISTING' : '',
    })
  }

  const title = mode === 'add' ? 'Add Hub Configuration' : mode === 'clone' ? 'Clone Hub Configuration' : 'Edit Hub Configuration'

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
          <div className="space-y-1.5">
            <Label>Hub Name *</Label>
            <Input value={hubName} onChange={(e) => setHubName(e.target.value)} minLength={3} maxLength={24} />
            {isEdit && (
              <p className="text-xs text-warning">
                Before renaming, disconnect this hub first if it's currently connected
              </p>
            )}
          </div>
          <div className="space-y-1.5">
            <Label>Connection type</Label>
            <div role="radiogroup" aria-label="Connection type" className="grid grid-cols-3 gap-1 rounded-lg border border-border bg-muted/40 p-1">
              {([
                ['both', 'Sender + receiver', 'Orders out, responses in (the classic flow)'],
                ['sender', 'Sender only', 'Only send messages to the hub'],
                ['receiver', 'Receiver only', 'Only receive what the hub routes to you'],
              ] as const).map(([v, label, hint]) => (
                <button
                  key={v}
                  type="button"
                  role="radio"
                  aria-checked={role === v}
                  title={hint}
                  onClick={() => setRole(v)}
                  className={`rounded-md px-2 py-1.5 text-xs font-medium transition-colors ${role === v ? 'bg-primary text-primary-foreground shadow-sm' : 'text-muted-foreground hover:bg-muted'}`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <div className="col-span-1 space-y-1.5">
              <Label>Server IP/Hostname *</Label>
              <Input value={serverIp} onChange={(e) => setServerIp(e.target.value)} minLength={3} maxLength={24} />
            </div>
            {role !== 'receiver' && (
              <div className="space-y-1.5">
                <Label>Sender Port *</Label>
                <Input type="number" min={1} max={65535} value={senderPort} onChange={(e) => setSenderPort(e.target.value)} />
              </div>
            )}
            {role !== 'sender' && (
              <div className="space-y-1.5">
                <Label>Receiver Port *</Label>
                <Input type="number" min={1} max={65535} value={receiverPort} onChange={(e) => setReceiverPort(e.target.value)} />
              </div>
            )}
          </div>

          {role !== 'receiver' && (<div className="border-t border-border pt-3">
            <h4 className="mb-2 text-sm font-semibold">Sender Credentials</h4>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label>Username *</Label>
                <Input value={senderUsername} onChange={(e) => setSenderUsername(e.target.value)} minLength={3} maxLength={24} />
              </div>
              <div className="space-y-1.5">
                <Label>Password{isEdit ? '' : ' *'}</Label>
                <PasswordInput value={senderPassword} onChange={(e) => setSenderPassword(e.target.value)} maxLength={24} />
              </div>
            </div>
          </div>

          )}

          {role !== 'sender' && (<div className="border-t border-border pt-3">
            <h4 className="mb-2 text-sm font-semibold">Receiver Credentials</h4>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label>Username *</Label>
                <Input value={receiverUsername} onChange={(e) => setReceiverUsername(e.target.value)} minLength={3} maxLength={24} />
              </div>
              <div className="space-y-1.5">
                <Label>Password{isEdit ? '' : ' *'}</Label>
                <PasswordInput value={receiverPassword} onChange={(e) => setReceiverPassword(e.target.value)} maxLength={24} />
              </div>
            </div>
          </div>)}

          <div className="border-t border-border pt-3">
            <div className="mb-2 flex items-center justify-between">
              <h4 className="text-sm font-semibold">Profile &amp; rate limits</h4>
              <Button type="button" variant="outline" size="sm" onClick={() => void applyLoopback()}>
                Use loopback hub
              </Button>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label>Profile</Label>
                <select className="h-9 w-full rounded-md border border-border bg-background px-2 text-sm" value={profile} onChange={(e) => setProfile(e.target.value)}>
                  {(profiles.data?.profiles ?? [{ name: 'custom' }]).map((p) => (
                    <option key={p.name} value={p.name}>{p.label ?? p.name}</option>
                  ))}
                </select>
              </div>
              <div className="space-y-1.5">
                <Label>Window size (empty = profile)</Label>
                <Input type="number" min={1} max={100000} value={windowSize} onChange={(e) => setWindowSize(e.target.value)} />
              </div>
              <div className="space-y-1.5">
                <Label>My rate limit (msg/s, 0 = none)</Label>
                <Input type="number" min={0} value={rateLimit} onChange={(e) => setRateLimit(e.target.value)} />
              </div>
              <div className="space-y-1.5">
                <Label>Burst (0 = auto)</Label>
                <Input type="number" min={0} value={rateBurst} onChange={(e) => setRateBurst(e.target.value)} />
              </div>
              <div className="space-y-1.5">
                <Label>Hub-wide limit (msg/s, shared)</Label>
                <Input type="number" min={0} value={hubRateLimit} onChange={(e) => setHubRateLimit(e.target.value)} />
              </div>
              <div className="space-y-1.5">
                <Label>When over limit</Label>
                <select className="h-9 w-full rounded-md border border-border bg-background px-2 text-sm" value={rateMode} onChange={(e) => setRateMode(e.target.value as 'shape' | 'refuse')}>
                  <option value="shape">Shape (wait, then refuse)</option>
                  <option value="refuse">Refuse immediately</option>
                </select>
              </div>
            </div>
            <p className="mt-2 text-xs text-muted-foreground">Rate, burst and fault settings apply instantly. Server, ports, credentials and window size apply on the next connect.</p>
            {isAdmin && (
              <label className="mt-2 flex items-center gap-2 text-sm">
                <input type="checkbox" checked={allowFaults} onChange={(e) => setAllowFaults(e.target.checked)} />
                Allow protocol fault injection on this hub (admin)
              </label>
            )}
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={submitting}>
            {isEdit ? 'Save Configuration' : 'Save Configuration'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// ============================================================
// Database Configuration
// ============================================================

