import { useEffect, useRef, useState } from 'react'
import { Check, Copy, Download, KeyRound, ShieldCheck, Smartphone } from 'lucide-react'
import { m } from 'motion/react'
import { apiFetch, ApiError } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

type Setup = { secret: string; otpauth: string; qr_svg: string }

/** The 6-digit field used everywhere a code is typed: digits only, numeric keyboard on phones, one-time-code autofill. */
export function CodeInput({ value, onChange, id, autoFocus, allowRecovery = false, className = '' }: {
  value: string; onChange: (v: string) => void; id?: string; autoFocus?: boolean; allowRecovery?: boolean; className?: string
}) {
  return (
    <Input
      id={id}
      autoFocus={autoFocus}
      inputMode={allowRecovery ? 'text' : 'numeric'}
      autoComplete="one-time-code"
      autoCapitalize="none"
      autoCorrect="off"
      spellCheck={false}
      maxLength={allowRecovery ? 11 : 7}
      placeholder={allowRecovery ? '123456 or abcd-efgh' : '123 456'}
      className={`text-center font-mono text-xl tracking-[0.3em] placeholder:text-sm placeholder:tracking-normal ${className}`}
      value={value}
      onChange={(e) => onChange(allowRecovery ? e.target.value : e.target.value.replace(/[^\d ]/g, ''))}
      required
    />
  )
}

export function RecoveryCodes({ codes, username }: { codes: string[]; username: string }) {
  const [copied, setCopied] = useState(false)
  const text = `Market Simulator recovery codes for ${username}\nEach code works once, instead of the authenticator app.\n\n${codes.join('\n')}\n`
  const copy = async () => { try { await navigator.clipboard.writeText(text); setCopied(true); window.setTimeout(() => setCopied(false), 1500) } catch { /* no clipboard */ } }
  const download = () => {
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' }))
    a.download = `market-simulator-recovery-codes-${username}.txt`
    a.click(); window.setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  }
  return (
    <div className="rounded-xl border border-amber-300 bg-amber-50 p-4">
      <p className="mb-3 text-sm font-semibold text-gray-900">Save these recovery codes now. They are shown only once.</p>
      <p className="mb-3 text-xs text-gray-600">If you lose your phone, each code signs you in once instead of the app.</p>
      <ol className="mb-3 grid grid-cols-2 gap-1.5 font-mono text-sm" data-testid="mfa-recovery-codes">
        {codes.map((c) => <li key={c} className="rounded-md bg-surface px-2 py-1 text-center ring-1 ring-border">{c}</li>)}
      </ol>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" onClick={() => void copy()}>{copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />} {copied ? 'Copied' : 'Copy'}</Button>
        <Button type="button" variant="outline" size="sm" onClick={download}><Download className="h-4 w-4" /> Download .txt</Button>
      </div>
    </div>
  )
}

/** Set up an authenticator app: scan (or type) the key, confirm one code, keep the recovery codes. */
export function MfaSetup({ token, username, onDone, onCancel }: { token?: string; username: string; onDone: () => void; onCancel?: () => void }) {
  const [setup, setSetup] = useState<Setup | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [codes, setCodes] = useState<string[] | null>(null)
  const [keyCopied, setKeyCopied] = useState(false)
  const started = useRef(false)

  const start = async () => {
    setError(null); setBusy(true)
    try { setSetup(await apiFetch<Setup>('/api/auth/mfa/setup', { method: 'POST', tokenOverride: token })); setCode('') }
    catch (e) { setError(e instanceof ApiError ? e.message : 'Could not start the setup') }
    finally { setBusy(false) }
  }
  useEffect(() => { if (!started.current) { started.current = true; void start() } }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const confirm = async (e: React.FormEvent) => {
    e.preventDefault(); setError(null); setBusy(true)
    try {
      const r = await apiFetch<{ recovery_codes: string[] }>('/api/auth/mfa/enable', { method: 'POST', tokenOverride: token, body: { code } })
      setCodes(r.recovery_codes)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'That code did not work')
      if (err instanceof ApiError && err.status === 409) void start()          // the setup expired: a fresh QR code
      setCode('')
    } finally { setBusy(false) }
  }

  if (codes) {
    return (
      <m.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} className="space-y-4">
        <div className="flex items-center gap-2 text-sm font-semibold text-success"><ShieldCheck className="h-5 w-5" /> Multi-factor sign-in is on.</div>
        <RecoveryCodes codes={codes} username={username} />
        <Button type="button" className="w-full" onClick={onDone}>I saved my codes, continue</Button>
      </m.div>
    )
  }
  return (
    <form onSubmit={(e) => void confirm(e)} className="space-y-4">
      <ol className="space-y-1 text-sm text-gray-700">
        <li className="flex gap-2"><Smartphone className="mt-0.5 h-4 w-4 shrink-0 text-primary" />1. Open an authenticator app on your phone (Google Authenticator, Microsoft Authenticator, Authy, 1Password…).</li>
        <li className="flex gap-2"><KeyRound className="mt-0.5 h-4 w-4 shrink-0 text-primary" />2. Scan this code, or type the key below it.</li>
        <li className="flex gap-2"><Check className="mt-0.5 h-4 w-4 shrink-0 text-primary" />3. Enter the 6-digit code the app shows.</li>
      </ol>
      <div className="flex flex-col items-center gap-2">
        <div className="flex h-[205px] w-[205px] items-center justify-center overflow-hidden rounded-xl bg-white p-1 shadow-inner ring-1 ring-border" data-testid="mfa-qr">
          {setup ? <span className="block [&>svg]:h-[195px] [&>svg]:w-[195px]" dangerouslySetInnerHTML={{ __html: setup.qr_svg }} aria-label="QR code for your authenticator app" role="img" />
            : <span className="text-xs text-gray-500">{busy ? 'Preparing…' : ''}</span>}
        </div>
        {setup && (
          <button type="button" className="group flex items-center gap-1.5 rounded-md px-2 py-1 font-mono text-xs text-gray-700 hover:bg-muted" title="Copy the key"
            onClick={() => { void navigator.clipboard?.writeText(setup.secret.replace(/ /g, '')).then(() => { setKeyCopied(true); window.setTimeout(() => setKeyCopied(false), 1500) }).catch(() => undefined) }}>
            <span data-testid="mfa-secret" dir="ltr">{setup.secret}</span>{keyCopied ? <Check className="h-3.5 w-3.5 text-success" /> : <Copy className="h-3.5 w-3.5 opacity-60 group-hover:opacity-100" />}
          </button>
        )}
      </div>
      {error && <div className="rounded-md bg-danger-light px-3 py-2 text-sm text-danger" role="alert">{error}</div>}
      <CodeInput id="mfaSetupCode" value={code} onChange={setCode} />
      <div className="flex gap-2">
        {onCancel && <Button type="button" variant="outline" className="flex-1" onClick={onCancel}>Cancel</Button>}
        <Button type="submit" className="flex-1" disabled={busy || !setup || code.replace(/\s/g, '').length !== 6}>{busy && setup ? 'Checking…' : 'Turn on'}</Button>
      </div>
    </form>
  )
}

/** Full-screen step after a sign-in when the administrator requires multi-factor sign-in and this account has not set it up yet. */
export function MfaEnrollDialog({ token, username, onComplete, onCancel }: { token: string; username: string; onComplete: () => void; onCancel: () => void }) {
  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <m.div initial={{ opacity: 0, scale: 0.97 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 0.25 }}
        className="w-full max-w-md rounded-xl border border-border bg-surface p-8 shadow-lg">
        <div className="mb-1 flex items-center gap-2 text-lg font-semibold text-gray-900"><ShieldCheck className="h-5 w-5 text-primary" /> Set up multi-factor sign-in</div>
        <p className="mb-5 text-sm text-gray-500">Your administrator requires a code from an authenticator app at every sign-in. It takes about a minute.</p>
        <MfaSetup token={token} username={username} onDone={onComplete} onCancel={onCancel} />
      </m.div>
    </div>
  )
}
