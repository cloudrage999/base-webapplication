import { Hint } from '@/components/ui/hint'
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

export function DbConfigSection() {
  const queryClient = useQueryClient()
  const [formOpen, setFormOpen] = useState(false)
  const [formMode, setFormMode] = useState<'add' | 'edit' | 'clone'>('add')
  const [formInitial, setFormInitial] = useState<DbConfig | null>(null)

  const [exportOpen, setExportOpen] = useState(false)
  const [importQueue, setImportQueue] = useState<Partial<DbConfig>[] | null>(null)
  const [importIndex, setImportIndex] = useState(0)
  const importInputRef = useRef<HTMLInputElement>(null)

  const {
    data,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['config', 'db'],
    queryFn: () => apiFetch<DbConfigListResponse>('/api/config/db'),
  })
  const configs = data?.configs ?? []

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['config', 'db'] })

  const saveMutation = useMutation({
    mutationFn: (payload: DbConfigPayload) => apiFetch('/api/config/db', { method: 'POST', body: payload }),
    onSuccess: () => {
      invalidate()
      toast.success('DB configuration saved')

      if (importQueue) {
        const nextIndex = importIndex + 1
        if (nextIndex < importQueue.length) {
          const next = importQueue[nextIndex]
          setImportIndex(nextIndex)
          setFormMode('add')
          setFormInitial(next as DbConfig)
          const taken = configs.some((c) => c.config_name === next.config_name)
          toast.info(
            taken
              ? `"${next.config_name}" (${nextIndex + 1}/${importQueue.length}) — this name already exists, change it, then enter the password and Save.`
              : `Importing "${next.config_name}" (${nextIndex + 1}/${importQueue.length}) — enter the password, then Save.`,
          )
          return
        }
        setImportQueue(null)
        toast.success(`Import complete — ${importQueue.length} DB config(s) imported.`)
      }
      setFormOpen(false)
    },
    onError: (err: Error) => toast.error(err.message),
  })

  const deleteMutation = useMutation({
    mutationFn: (name: string) => apiFetch(`/api/config/db/${encodeURIComponent(name)}`, { method: 'DELETE' }),
    onSuccess: (_d, name) => {
      invalidate()
      toast.success(`DB configuration "${name}" deleted`)
    },
    onError: (err: Error) => toast.error(err.message),
  })

  const activateMutation = useMutation({
    mutationFn: (name: string) => apiFetch(`/api/config/db/${encodeURIComponent(name)}/activate`, { method: 'POST' }),
    onSuccess: (_d, name) => {
      invalidate()
      toast.success(`"${name}" is now the active DB configuration`)
    },
    onError: (err: Error) => toast.error(err.message),
  })

  const openAdd = () => {
    setFormMode('add')
    setFormInitial(null)
    setFormOpen(true)
  }
  const openEdit = (cfg: DbConfig) => {
    setFormMode('edit')
    setFormInitial(cfg)
    setFormOpen(true)
  }
  const openClone = (cfg: DbConfig) => {
    setFormMode('clone')
    setFormInitial({ ...cfg, config_name: `${cfg.config_name}-copy` })
    setFormOpen(true)
  }

  const handleDelete = async (cfg: DbConfig) => {
    const ok = await confirmDialog({
      title: 'Delete DB Config',
      message: `Delete DB configuration "${cfg.config_name}"?`,
      confirmLabel: 'Delete',
      destructive: true,
    })
    if (ok) deleteMutation.mutate(cfg.config_name)
  }

  const [dbTest, setDbTest] = useState<{ cfg: DbConfig; testing: boolean; res: DbTestResponse | null; error: string | null } | null>(null)
  const handleQuickTest = async (cfg: DbConfig) => {
    setDbTest({ cfg, testing: true, res: null, error: null })
    try {
      const res = await apiFetch<DbTestResponse>('/api/config/db/test', {
        method: 'POST',
        body: { config_name: cfg.config_name },
      })
      setDbTest({ cfg, testing: false, res, error: null })
    } catch (err) {
      setDbTest({ cfg, testing: false, res: null, error: err instanceof Error ? err.message : 'Test failed' })
    }
  }

  const handleExportSelection = (selected: DbConfig[]) => {
    for (const cfg of selected) {
      downloadJson(`${sanitizeFilename(cfg.config_name)}.json`, {
        version: '5.0',
        type: 'db',
        exported_at: new Date().toISOString(),
        db_configs: [
          {
            config_name: cfg.config_name,
            db_name: cfg.db_name,
            db_server_ip: cfg.db_server_ip,
            db_port: cfg.db_port,
            db_sid: cfg.db_sid,
            db_username: cfg.db_username,
            db_connect_type: cfg.db_connect_type,
            db_dsn: cfg.db_dsn,
            db_auth_mode: cfg.db_auth_mode,
            db_client_mode: cfg.db_client_mode,
            db_protocol: cfg.db_protocol,
            db_ssl_dn_match: cfg.db_ssl_dn_match,
            db_wallet_location: cfg.db_wallet_location,
            db_connect_timeout: cfg.db_connect_timeout,
          },
        ],
      })
    }
    toast.success(`Exported ${selected.length} DB config(s)`)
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
        const importedConfigs: Partial<DbConfig>[] = Array.isArray(data.db_configs) ? data.db_configs : []
        if (importedConfigs.length === 0) {
          toast.error('This file has no DB configuration(s) to import. Use the Hub Configuration Import button for hub config files.')
          return
        }
        setImportQueue(importedConfigs)
        setImportIndex(0)
        const first = importedConfigs[0]
        setFormMode('add')
        setFormInitial(first as DbConfig)
        setFormOpen(true)
        const taken = configs.some((c) => c.config_name === first.config_name)
        toast.info(
          `Found ${importedConfigs.length} DB config(s). Passwords aren't exported — ` +
            (taken ? `"${first.config_name}" already exists, change the name, ` : `re-enter the password, `) +
            'then Save. Next item opens automatically.',
        )
      } catch (err) {
        toast.error(`Import failed: ${err instanceof Error ? err.message : 'invalid file'}`)
      }
    }
    reader.readAsText(file)
  }

  return (
    <Card className="border-t-4 border-t-teal-400">
      <CardHeader className="flex flex-wrap items-center justify-between gap-2 border-none pb-0">
        <SectionPill icon={Database} color="teal" className="mb-0">
          Database Configuration
        </SectionPill>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="aqua" disabled={configs.length === 0} onClick={() => setExportOpen(true)}>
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
            <Plus className="h-3.5 w-3.5" /> Add DB
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        {error && <p className="p-6 text-center text-danger">Failed to load: {(error as Error).message}</p>}
        {!error && isLoading && <p className="p-6 text-center text-gray-400">Loading DB configs…</p>}
        {!error && !isLoading && configs.length === 0 && (
          <div className="p-10 text-center text-gray-500">
            <p>No DB configurations yet.</p>
            <Button className="mt-4" variant="success" onClick={openAdd}>
              <Plus className="h-3.5 w-3.5" /> Add First DB Config
            </Button>
          </div>
        )}
        {!error && configs.length > 0 && (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {configs.map((cfg) => (
              <div key={cfg.config_name} className="hover-pop rounded-xl border-2 border-border p-4">
                <div className="mb-2 flex items-start justify-between">
                  <div>
                    <h3 className="flex items-center gap-2 font-semibold">
                      <Database className="h-3.5 w-3.5 text-primary" /> {cfg.config_name}
                    </h3>
                    {cfg.is_active && (
                      <Badge variant="success" className="mt-1">
                        Active
                      </Badge>
                    )}
                  </div>
                  <div className="flex gap-1">
                    <Button variant="ghost" size="icon" title="Share with a team group (no password)" aria-label="Share database configuration" onClick={() => { const { is_active: _a, updated_at: _u, ...rest } = cfg; shareToTeam({ kind: 'db_config', title: `DB ${cfg.config_name}`, payload: rest as unknown as Record<string, unknown> }) }}>
                      <Share2 className="h-3.5 w-3.5" />
                    </Button>
                    <Button variant="ghost" size="icon" title="Edit" onClick={() => openEdit(cfg)}>
                      <Pencil className="h-3.5 w-3.5" />
                    </Button>
                    <Button variant="ghost" size="icon" title="Clone" onClick={() => openClone(cfg)}>
                      <Copy className="h-3.5 w-3.5" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      title="Delete"
                      className="text-danger hover:bg-fill-danger hover:text-white"
                      onClick={() => handleDelete(cfg)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
                <div className="space-y-1 text-sm text-gray-600">
                  <div>
                    {cfg.db_server_ip}:{cfg.db_port}
                  </div>
                  <div>{dbTarget(cfg)}</div>
                  <div>
                    {cfg.db_username}
                    {cfg.db_auth_mode && cfg.db_auth_mode !== 'default' ? ` as ${cfg.db_auth_mode.toUpperCase()}` : ''}
                  </div>
                </div>
                <div className="mt-3 flex gap-2">
                  <Button
                    size="sm"
                    variant="success"
                    className="flex-1"
                    disabled={cfg.is_active || activateMutation.isPending}
                    onClick={() => activateMutation.mutate(cfg.config_name)}
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" /> {cfg.is_active ? 'Active' : 'Set Active'}
                  </Button>
                  <Button size="sm" variant="info" onClick={() => handleQuickTest(cfg)}>
                    Test
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
      </CardContent>

      <DbFormDialog
        open={formOpen}
        onOpenChange={setFormOpen}
        mode={formMode}
        initial={formInitial}
        existingNames={configs.map((c) => c.config_name)}
        onSave={(payload) => saveMutation.mutate(payload)}
        submitting={saveMutation.isPending}
      />

      <TestResultDialog
        open={dbTest !== null}
        onOpenChange={(o) => !o && setDbTest(null)}
        kind="db"
        title={dbTest?.cfg.config_name ?? ''}
        subtitle={dbTest ? (dbTest.cfg.db_connect_type === 'dsn' ? 'connect string' : `${dbTest.cfg.db_server_ip}:${dbTest.cfg.db_port}`) : undefined}
        testing={dbTest?.testing ?? false}
        error={dbTest?.error ?? null}
        onRetry={dbTest ? () => handleQuickTest(dbTest.cfg) : undefined}
        rows={
          dbTest?.res
            ? [{ label: 'Database', value: dbTarget(dbTest.cfg), status: dbTest.res.db.status === 'ok' ? 'ok' : 'fail', detail: dbTest.res.db.detail }]
            : []
        }
      />

      <ExportSelectDialog
        open={exportOpen}
        onOpenChange={setExportOpen}
        title="Export DB Configuration(s)"
        items={configs.map((c) => ({ key: c.config_name, label: c.config_name }))}
        onConfirm={(keys) => handleExportSelection(configs.filter((c) => keys.includes(c.config_name)))}
      />
    </Card>
  )
}

export interface DbFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  mode: 'add' | 'edit' | 'clone'
  initial: DbConfig | null
  existingNames: string[]
  onSave: (payload: DbConfigPayload) => void
  submitting: boolean
}

export const DB_SELECT = 'h-9 w-full rounded-md border border-input bg-surface px-2 text-sm'

export function dbTarget(cfg: Pick<DbConfig, 'db_connect_type' | 'db_dsn' | 'db_name' | 'db_sid'>): string {
  if (cfg.db_connect_type === 'dsn') return cfg.db_dsn && cfg.db_dsn.length > 60 ? `${cfg.db_dsn.slice(0, 57)}…` : cfg.db_dsn || '(connect string)'
  const useSid = cfg.db_connect_type === 'sid' || (cfg.db_connect_type !== 'service' && !!cfg.db_sid)
  return useSid ? `SID ${cfg.db_sid ?? ''}` : `service ${cfg.db_name}`
}

export function DbFormDialog({ open, onOpenChange, mode, initial, existingNames, onSave, submitting }: DbFormDialogProps) {
  const isEdit = mode === 'edit'
  const [configName, setConfigName] = useState('')
  const [dbName, setDbName] = useState('')
  const [dbServerIp, setDbServerIp] = useState('')
  const [dbPort, setDbPort] = useState('1521')
  const [dbSid, setDbSid] = useState('')
  const [dbUsername, setDbUsername] = useState('')
  const [dbPassword, setDbPassword] = useState('')
  const [connectType, setConnectType] = useState<DbConfigPayload['db_connect_type']>('sid')
  const [dsn, setDsn] = useState('')
  const [authMode, setAuthMode] = useState<DbConfigPayload['db_auth_mode']>('default')
  const [clientMode, setClientMode] = useState<DbConfigPayload['db_client_mode']>('auto')
  const [protocol, setProtocol] = useState<DbConfigPayload['db_protocol']>('tcp')
  const [dnMatch, setDnMatch] = useState(true)
  const [wallet, setWallet] = useState('')
  const [timeoutS, setTimeoutS] = useState('10')
  const [testStatus, setTestStatus] = useState<{ ok: boolean; message: string } | null>(null)
  const [testPopup, setTestPopup] = useState(false)
  const [testing, setTesting] = useState(false)
  const clientInfo = useQuery({ queryKey: ['db-client-info'], queryFn: () => apiFetch<DbClientInfo>('/api/config/db/client-info'), enabled: open, staleTime: 60_000 })

  useEffect(() => {
    if (!open) return
    setConfigName(initial?.config_name ?? '')
    setDbName(initial?.db_name ?? '')
    setDbServerIp(initial?.db_server_ip ?? '')
    setDbPort(initial?.db_port ? String(initial.db_port) : '1521')
    setDbSid(initial?.db_sid ?? '')
    setDbUsername(initial?.db_username ?? '')
    setDbPassword('')
    // "auto" (SID if filled, else service) is what existing rows have; show it as the explicit choice it resolves to
    const ct = initial?.db_connect_type ?? 'auto'
    setConnectType(ct === 'auto' ? (initial?.db_sid ? 'sid' : initial ? 'service' : 'sid') : ct)
    setDsn(initial?.db_dsn ?? '')
    setAuthMode(initial?.db_auth_mode ?? 'default')
    setClientMode(initial?.db_client_mode ?? 'auto')
    setProtocol(initial?.db_protocol ?? 'tcp')
    setDnMatch(initial?.db_ssl_dn_match ?? true)
    setWallet(initial?.db_wallet_location ?? '')
    setTimeoutS(String(initial?.db_connect_timeout ?? 10))
    setTestStatus(null)
  }, [open, initial])

  const buildPayload = (): DbConfigPayload => ({
    config_name: configName.trim(),
    db_name: connectType === 'service' ? dbName.trim() : '',
    db_server_ip: connectType === 'dsn' ? '' : dbServerIp.trim(),
    db_port: parseInt(dbPort, 10) || 1521,
    db_sid: connectType === 'sid' ? dbSid.trim() || null : null,
    db_username: dbUsername.trim(),
    db_password: dbPassword || (isEdit ? 'KEEP_EXISTING' : ''),
    db_connect_type: connectType,
    db_dsn: connectType === 'dsn' ? dsn.trim() || null : null,
    db_auth_mode: authMode,
    db_client_mode: clientMode,
    db_protocol: protocol,
    db_ssl_dn_match: dnMatch,
    db_wallet_location: protocol === 'tcps' && wallet.trim() ? wallet.trim() : null,
    db_connect_timeout: Math.min(120, Math.max(1, parseInt(timeoutS, 10) || 10)),
    original_config_name: isEdit && initial && initial.config_name !== configName.trim() ? initial.config_name : null,
  })

  const validate = (payload: DbConfigPayload): string | null => {
    if (payload.config_name.length < 3 || payload.config_name.length > 24) return 'Config Name must be 3-24 characters'
    if (!payload.db_username) return 'Username is required.'
    if (payload.db_connect_type === 'dsn') {
      if (!payload.db_dsn) return 'Connect string / descriptor is required.'
    } else {
      if (!payload.db_server_ip) return 'Host is required.'
      if (payload.db_connect_type === 'service' && !payload.db_name) return 'Service name is required.'
      if (payload.db_connect_type === 'sid' && !payload.db_sid) return 'SID is required.'
    }
    if (!payload.db_password && !isEdit) {
      return 'Password is required for a new DB configuration.'
    }
    if (mode === 'add' && existingNames.includes(payload.config_name)) {
      return `A DB configuration named "${payload.config_name}" already exists — please change the name before saving.`
    }
    return null
  }

  const handleTest = async () => {
    const payload = buildPayload()
    setTesting(true)
    setTestStatus(null)
    setTestPopup(true)
    try {
      const res = await apiFetch<DbTestResponse>('/api/config/db/test', { method: 'POST', body: payload })
      setTestStatus({ ok: res.db.status === 'ok', message: res.db.detail })
    } catch (err) {
      setTestStatus({ ok: false, message: err instanceof Error ? err.message : 'Test failed' })
    } finally {
      setTesting(false)
    }
  }

  const handleSubmit = () => {
    const payload = buildPayload()
    const err = validate(payload)
    if (err) {
      toast.error(err)
      return
    }
    onSave(payload)
  }

  const title = mode === 'add' ? 'Add DB Configuration' : mode === 'clone' ? 'Clone DB Configuration' : `Edit: ${initial?.config_name ?? ''}`

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
          {clientInfo.data && (
            <p className={`rounded-md border px-2 py-1.5 text-xs ${clientInfo.data.driver_mode === 'none' ? 'border-danger text-danger' : 'border-input text-gray-600'}`}>
              This server runs the Oracle driver in <b>{clientInfo.data.driver_mode}</b> mode
              {clientInfo.data.client_version ? ` (client ${clientInfo.data.client_version})` : ''} — reaches {clientInfo.data.reaches}.
              {clientInfo.data.note ? ` ${clientInfo.data.note}` : ''}
            </p>
          )}
          <div className="space-y-1.5">
            <Label>Config Name *</Label>
            <Input value={configName} onChange={(e) => setConfigName(e.target.value)} minLength={3} maxLength={24} />
            {isEdit && <p className="text-xs text-warning">Renaming updates this config in place.</p>}
          </div>
          <div className="grid grid-cols-3 gap-3">
            <div className="space-y-1.5">
              <Label>Username *</Label>
              <Input value={dbUsername} onChange={(e) => setDbUsername(e.target.value)} maxLength={128} />
            </div>
            <div className="space-y-1.5">
              <Label>Password</Label>
              <PasswordInput value={dbPassword} onChange={(e) => setDbPassword(e.target.value)} maxLength={128} />
            </div>
            <div className="space-y-1.5">
              <Label>Role</Label>
              <select className={DB_SELECT} value={authMode} onChange={(e) => setAuthMode(e.target.value as DbConfigPayload['db_auth_mode'])}>
                <option value="default">default</option>
                <option value="sysdba">SYSDBA</option>
                <option value="sysoper">SYSOPER</option>
                <option value="sysbackup">SYSBACKUP</option>
                <option value="sysdg">SYSDG</option>
                <option value="syskm">SYSKM</option>
                <option value="sysasm">SYSASM</option>
              </select>
            </div>
          </div>
          {authMode !== 'default' && (
            <p className="text-xs text-warning">
              Privileged role: needed for SYS (SYSTEM and normal users use <b>default</b>). One connection is opened per query instead of a pool. This app only reads
              reference data — a read-only account with role <b>default</b> is the safer choice.
            </p>
          )}
          <div className="space-y-1.5">
            <Label>Connection type</Label>
            <select
              className={DB_SELECT}
              value={connectType === 'dsn' ? 'dsn' : 'basic'}
              onChange={(e) => setConnectType(e.target.value === 'dsn' ? 'dsn' : dbName.trim() && !dbSid.trim() ? 'service' : 'sid')}
            >
              <option value="basic">Basic (hostname, port, SID or service name)</option>
              <option value="dsn">TNS / connect string (RAC SCAN, failover, TLS…)</option>
            </select>
          </div>
          {connectType === 'dsn' ? (
            <div className="space-y-1.5">
              <Label>Connect string or TNS alias *</Label>
              <textarea
                className="min-h-[72px] w-full rounded-md border border-input bg-surface px-2 py-1.5 font-mono text-xs"
                value={dsn}
                maxLength={2000}
                placeholder="host1:1521,host2:1521/SERVICE   or   (DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=…)(PORT=1521))(CONNECT_DATA=(SERVICE_NAME=…)))   or a tnsnames.ora alias"
                onChange={(e) => setDsn(e.target.value)}
              />
            </div>
          ) : (
            <div className="space-y-3 rounded-md border border-input p-3">
              <div className="grid grid-cols-3 gap-3">
                <div className="col-span-2 space-y-1.5">
                  <Label>Hostname *</Label>
                  <Input value={dbServerIp} onChange={(e) => setDbServerIp(e.target.value)} maxLength={255} />
                </div>
                <div className="space-y-1.5">
                  <Label>Port *</Label>
                  <Input type="number" value={dbPort} onChange={(e) => setDbPort(e.target.value)} />
                </div>
              </div>
              <div className="grid grid-cols-[6rem_1fr] items-center gap-x-3 gap-y-2 text-sm">
                <label className="flex items-center gap-2"><input type="radio" name="db-target" checked={connectType === 'sid'} onChange={() => setConnectType('sid')} /> SID</label>
                <Input value={dbSid} disabled={connectType !== 'sid'} onChange={(e) => setDbSid(e.target.value)} maxLength={128} placeholder="e.g. nsc (Oracle 11.2 and older single-instance databases)" />
                <label className="flex items-center gap-2"><input type="radio" name="db-target" checked={connectType === 'service'} onChange={() => setConnectType('service')} /> Service name</label>
                <Input value={dbName} disabled={connectType !== 'service'} onChange={(e) => setDbName(e.target.value)} maxLength={128} placeholder="e.g. orclpdb1 (pluggable databases, 12c and later)" />
              </div>
            </div>
          )}
          <details className="rounded-md border border-input p-2 text-sm">
            <summary className="cursor-pointer select-none font-medium">Advanced (driver, TLS, timeout)</summary>
            <div className="mt-3 grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label>Driver mode</Label>
                <select className={DB_SELECT} value={clientMode} onChange={(e) => setClientMode(e.target.value as DbConfigPayload['db_client_mode'])}>
                  <option value="auto">Auto (server decides)</option>
                  <option value="thin">Thin (Oracle 12.1+)</option>
                  <option value="thick">Thick (needs Instant Client; Oracle 11.2+)</option>
                </select>
              </div>
              <div className="space-y-1.5">
                <Label>Connect timeout (s)</Label>
                <Input type="number" min={1} max={120} value={timeoutS} onChange={(e) => setTimeoutS(e.target.value)} />
              </div>
              {connectType !== 'dsn' && (
                <>
                  <div className="space-y-1.5">
                    <Label>Protocol</Label>
                    <select className={DB_SELECT} value={protocol} onChange={(e) => setProtocol(e.target.value as DbConfigPayload['db_protocol'])}>
                      <option value="tcp">TCP</option>
                      <option value="tcps">TCPS (TLS)</option>
                    </select>
                  </div>
                  {protocol === 'tcps' && (
                    <>
                      <label className="flex items-end gap-2 pb-2 text-sm">
                        <Checkbox checked={dnMatch} onCheckedChange={(v) => setDnMatch(v === true)} /> Verify server certificate name
                      </label>
                      <div className="col-span-2 space-y-1.5">
                        <Label>Wallet directory (on the server)</Label>
                        <Input value={wallet} onChange={(e) => setWallet(e.target.value)} maxLength={255} placeholder="/opt/oracle/wallet" />
                      </div>
                    </>
                  )}
                </>
              )}
            </div>
            <div className="mt-2 flex items-center gap-1 text-xs text-gray-500">Thin or Thick?
              <Hint>Thin needs no Oracle client but only reaches Oracle 12.1 and later; Thick reaches Oracle 11.2 and later (with a 19.x Instant Client). The mode is chosen once per server (ORACLE_CLIENT_MODE); a configuration set to Thick on a Thin server fails with a clear message.</Hint>
            </div>
          </details>
        </div>
        <DialogFooter className="justify-between sm:justify-between">
          <Button variant="info" onClick={handleTest} disabled={testing}>
            {testing ? 'Testing…' : 'Test'}
          </Button>
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button onClick={handleSubmit} disabled={submitting}>
              Save
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
      <TestResultDialog
        open={testPopup}
        onOpenChange={setTestPopup}
        kind="db"
        title={configName || 'New configuration'}
        subtitle={dbServerIp ? `${dbServerIp}:${dbPort}` : undefined}
        testing={testing}
        error={null}
        rows={testStatus ? [{ label: 'Database', value: dbName, status: testStatus.ok ? 'ok' : 'fail', detail: testStatus.message }] : []}
        onRetry={handleTest}
      />
    </Dialog>
  )
}

// ============================================================
// System Configuration (admin-only)
// ============================================================

