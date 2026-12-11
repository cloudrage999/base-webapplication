import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { ShieldCheck, ShieldOff, KeyRound } from 'lucide-react'
import { apiFetch, ApiError } from '@/lib/api'
import { fmtDateTime } from '@/lib/time'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { PasswordInput } from '@/components/ui/password-input'
import { CodeInput, MfaSetup, RecoveryCodes } from './MfaSetup'

type Status = { enabled: boolean; enrolled_at: string | null; recovery_left: number; policy: 'off' | 'admins' | 'all'; required: boolean }

/** Profile card: multi-factor sign-in for the signed-in person. */
export function MfaCard({ username }: { username: string }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['mfa-status'], queryFn: () => apiFetch<Status>('/api/auth/mfa/status'), staleTime: 30_000 })
  const [mode, setMode] = useState<'idle' | 'setup' | 'codes' | 'off'>('idle')
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [codes, setCodes] = useState<string[] | null>(null)
  const s = q.data
  const reset = () => { setMode('idle'); setCode(''); setPassword(''); setCodes(null); void qc.invalidateQueries({ queryKey: ['mfa-status'] }) }

  const regenerate = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true)
    try { setCodes((await apiFetch<{ recovery_codes: string[] }>('/api/auth/mfa/recovery-codes', { method: 'POST', body: { code } })).recovery_codes) }
    catch (err) { toast.error(err instanceof ApiError ? err.message : 'Could not create new codes'); setCode('') }
    finally { setBusy(false) }
  }
  const turnOff = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true)
    try { await apiFetch('/api/auth/mfa/disable', { method: 'POST', body: { password, code } }); toast.success('Multi-factor sign-in is off'); reset() }
    catch (err) { toast.error(err instanceof ApiError ? err.message : 'Could not turn it off'); setCode('') }
    finally { setBusy(false) }
  }

  return (
    <Card data-testid="mfa-card"><CardContent className="space-y-3">
      <SectionPill color="teal">Sign-in security</SectionPill>
      {!s ? <p className="text-sm text-gray-500">{q.isError ? 'Could not load the status.' : 'Loading…'}</p> : (
        <>
          {mode !== 'setup' && <div className="flex items-start gap-3">
            {s.enabled ? <ShieldCheck className="mt-0.5 h-6 w-6 shrink-0 text-success" /> : <ShieldOff className="mt-0.5 h-6 w-6 shrink-0 text-gray-400" />}
            <div className="min-w-0 text-sm">
              <div className="font-bold">{s.enabled ? 'Multi-factor sign-in is on' : 'Multi-factor sign-in is off'}</div>
              <div className="text-xs text-gray-600">
                {s.enabled
                  ? <><span>Set up</span> <span dir="ltr">{s.enrolled_at ? fmtDateTime(s.enrolled_at) : ''}</span> · <span data-testid="mfa-recovery-left">{`${s.recovery_left} ${s.recovery_left === 1 ? 'recovery code left' : 'recovery codes left'}`}</span></>
                  : <span>A code from an authenticator app on your phone, in addition to your password.</span>}
                {s.required && <> · <b>required by your administrator</b></>}
              </div>
            </div>
          </div>}
          {s.enabled && s.recovery_left <= 2 && mode === 'idle' && <p className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800 ring-1 ring-amber-200">Few recovery codes left: create new ones.</p>}

          {mode === 'idle' && (
            <div className="flex flex-wrap gap-2">
              {!s.enabled && <Button size="sm" onClick={() => setMode('setup')}><ShieldCheck className="h-4 w-4" /> Set up</Button>}
              {s.enabled && <Button size="sm" variant="outline" onClick={() => setMode('codes')}><KeyRound className="h-4 w-4" /> New recovery codes</Button>}
              {s.enabled && !s.required && <Button size="sm" variant="ghost" className="text-danger" onClick={() => setMode('off')}>Turn off</Button>}
            </div>
          )}
          {mode === 'setup' && <MfaSetup username={username} onDone={reset} onCancel={reset} />}
          {mode === 'codes' && (codes ? (
            <div className="space-y-3"><RecoveryCodes codes={codes} username={username} /><Button size="sm" className="w-full" onClick={reset}>Done</Button></div>
          ) : (
            <form onSubmit={(e) => void regenerate(e)} className="space-y-2">
              <p className="text-xs text-gray-600">Your old recovery codes stop working. Confirm with a code from the app:</p>
              <CodeInput value={code} onChange={setCode} autoFocus />
              <div className="flex gap-2"><Button type="button" size="sm" variant="outline" className="flex-1" onClick={reset}>Cancel</Button>
                <Button type="submit" size="sm" className="flex-1" disabled={busy || code.replace(/\s/g, '').length !== 6}>Create new codes</Button></div>
            </form>
          ))}
          {mode === 'off' && (
            <form onSubmit={(e) => void turnOff(e)} className="space-y-2">
              <p className="text-xs text-gray-600">Confirm with your password and a code from the app.</p>
              <PasswordInput autoComplete="current-password" placeholder="Password" value={password} onChange={(e) => setPassword(e.target.value)} required />
              <CodeInput value={code} onChange={setCode} allowRecovery />
              <div className="flex gap-2"><Button type="button" size="sm" variant="outline" className="flex-1" onClick={reset}>Cancel</Button>
                <Button type="submit" size="sm" variant="danger" className="flex-1" disabled={busy || !password || code.replace(/[\s-]/g, '').length < 6}>Turn off</Button></div>
            </form>
          )}
        </>
      )}
    </CardContent></Card>
  )
}
