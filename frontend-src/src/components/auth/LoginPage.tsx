import { BrandName } from '@/components/BrandName'
import { LangToggle } from '@/components/LangToggle'
import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { m } from 'motion/react'
import { Activity, ArrowLeft, LogIn, Lock, RefreshCw, ShieldAlert, ShieldCheck, Timer, TrendingUp, User } from 'lucide-react'
import { forceMode } from '@/store/theme'
import { apiFetch, ApiError } from '@/lib/api'
import { useAuthStore } from '@/store/auth'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Checkbox } from '@/components/ui/checkbox'
import { PasswordInput } from '@/components/ui/password-input'
import { ForcedPasswordChangeDialog } from './ForcedPasswordChangeDialog'
import { CodeInput, MfaEnrollDialog } from './MfaSetup'
import type { CaptchaConfig, LoginResponse, SimpleCaptchaChallenge } from '@/types/api'

// "Remember me" remembers the USERNAME only. The password used to be stored in clear text in localStorage
// (anything that can run JS on this origin could read every saved login); the architecture review flagged it,
// so it is no longer written, and any password saved by an older version is deleted on load.
const REMEMBER_ME_KEY = 'marketSimRememberMe'
// "Remember me on this device": after a real password login the server hands out a one-time, rotating device token (never the
// password). With it this browser can sign in without typing anything for REMEMBER_DAYS. See backend/app/remember_device.py.
const DEVICE_KEY = 'marketSimDevice'
type Device = { username: string; token: string }
const readDevice = (): Device | null => { try { const d = JSON.parse(localStorage.getItem(DEVICE_KEY) || 'null'); return d?.token && d?.username ? d : null } catch { return null } }
const saveDevice = (d: Device | null) => { try { if (d) localStorage.setItem(DEVICE_KEY, JSON.stringify(d)); else localStorage.removeItem(DEVICE_KEY) } catch { /* private mode */ } }

export function LoginPage() {
  useEffect(() => {      // build the dashboard 3D scene while the person types the password
    const t = window.setTimeout(() => { void Promise.all([import('@/features/dashboard/hubKeepAlive'), import('@/lib/useTier')]).then(([k, u]) => { if (u.tierNow() !== 'flat') k.warmHub() }).catch(() => undefined) }, 1200)
    return () => window.clearTimeout(t)
  }, [])
  const login = useAuthStore((s) => s.login)
  const isDark = true      // the sign-in screen is always the dark design (no theme selector here); the app keeps the user's own theme
  useEffect(() => { forceMode(true); return () => forceMode(null) }, [])
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [rememberMe, setRememberMe] = useState(false)
  const [device, setDevice] = useState<Device | null>(() => readDevice())
  const [deviceBusy, setDeviceBusy] = useState(false)
  const deviceInFlight = useRef(false)   // the token is single-use: never redeem it twice (React strict mode runs effects twice in dev)
  const [error, setError] = useState<string | null>(() => {
    try { const n = sessionStorage.getItem('loginNotice'); if (n) sessionStorage.removeItem('loginNotice'); return n } catch { return null }
  })
  const [failCount, setFailCount] = useState(0)
  const [lockLeft, setLockLeft] = useState(0)            // seconds until the server accepts the next attempt
  const [captchaBusy, setCaptchaBusy] = useState(false)
  const captchaInput = useRef<HTMLInputElement>(null)
  const qc = useQueryClient()
  const [simpleCaptcha, setSimpleCaptcha] = useState<SimpleCaptchaChallenge | null>(null)
  const [simpleCaptchaAnswer, setSimpleCaptchaAnswer] = useState('')
  const [pendingChange, setPendingChange] = useState<{
    token: string
    username: string
    userId: number
    role: LoginResponse['role']
    enroll?: boolean
  } | null>(null)
  // second sign-in step (authenticator code) and the enrolment the MFA policy may require before the app opens
  const [mfaStep, setMfaStep] = useState<{ token: string; username: string } | null>(null)
  const [mfaCode, setMfaCode] = useState('')
  const [mfaBusy, setMfaBusy] = useState(false)
  const [pendingEnroll, setPendingEnroll] = useState<{ token: string; username: string; userId: number; role: LoginResponse['role'] } | null>(null)
  const hcaptchaWidgetId = useRef<string | null>(null)
  const hcaptchaContainerRef = useRef<HTMLDivElement>(null)

  const { data: captchaConfig } = useQuery({
    queryKey: ['captcha-config'],
    queryFn: () => apiFetch<CaptchaConfig>('/api/auth/captcha-config', { auth: false }),
    staleTime: Infinity,
  })

  // After a reload (also Ctrl+Shift+R) the page has forgotten that this address already failed: ask the server, so the captcha
  // (or the lockout notice) is shown again before the next attempt instead of after a refused one.
  useEffect(() => {
    if (!captchaConfig?.enabled) return
    let alive = true
    apiFetch<{ captcha_required: boolean; locked: boolean; lock_seconds: number }>('/api/auth/login-state', { auth: false })
      .then(async (s) => {
        if (!alive) return
        if (s.locked) { setError('Too many failed attempts from this address. Please wait and try again.'); setLockLeft(s.lock_seconds) }
        if (s.captcha_required || s.locked) await showCaptchaAfterFailure()
      })
      .catch(() => { /* the server decides at login anyway */ })
    return () => { alive = false }
  }, [captchaConfig]) // eslint-disable-line react-hooks/exhaustive-deps

  // Prefill from a previously "remembered" login, same as initRememberMe().
  useEffect(() => {
    try {
      const raw = localStorage.getItem(REMEMBER_ME_KEY)
      const saved = raw ? JSON.parse(raw) : null
      if (saved?.username) {
        setUsername(saved.username)
        if (saved.password) localStorage.setItem(REMEMBER_ME_KEY, JSON.stringify({ username: saved.username }))   // purge a legacy clear-text password
        setRememberMe(!!readDevice())   // ticked only if the user opted in on this browser before; never on by default
      }
    } catch {
      /* corrupt/legacy value -- ignore and start blank */
    }
  }, [])

  // The lock counts down on screen; when it ends the form is usable again with a fresh picture.
  useEffect(() => {
    if (lockLeft <= 0) return
    const t = window.setTimeout(() => {
      setLockLeft((n) => {
        if (n <= 1) { setError(null); void showCaptchaAfterFailure(); return 0 }
        return n - 1
      })
    }, 1000)
    return () => window.clearTimeout(t)
  }, [lockLeft]) // eslint-disable-line react-hooks/exhaustive-deps

  // Captcha only appears AFTER the first failed attempt (matches backend's
  // CAPTCHA_REQUIRED_AFTER_ATTEMPTS=1) -- no friction on a correct first try.
  async function showCaptchaAfterFailure(mode = captchaConfig?.mode) {
    if (!captchaConfig?.enabled) return
    if (mode === 'simple') {
      setCaptchaBusy(true)
      try {
        const challenge = await apiFetch<SimpleCaptchaChallenge>('/api/auth/simple-captcha', { auth: false })
        setSimpleCaptcha(challenge)
        setSimpleCaptchaAnswer('')
        window.setTimeout(() => captchaInput.current?.focus(), 50)
      } catch (e) {
        if (e instanceof ApiError && e.status === 429) setError(e.message)
      } finally { setCaptchaBusy(false) }
      return
    }
    if (!captchaConfig.site_key) return
    if (!(window as any).hcaptcha) {
      const script = document.createElement('script')
      script.src = 'https://js.hcaptcha.com/1/api.js'
      script.async = true
      script.onload = renderHcaptcha
      document.head.appendChild(script)
    } else if (hcaptchaWidgetId.current !== null) {
      ;(window as any).hcaptcha.reset(hcaptchaWidgetId.current)
    } else {
      renderHcaptcha()
    }
  }

  function renderHcaptcha() {
    if (!hcaptchaContainerRef.current || !captchaConfig?.site_key) return
    hcaptchaWidgetId.current = (window as any).hcaptcha.render(hcaptchaContainerRef.current, {
      sitekey: captchaConfig.site_key,
      theme: isDark ? 'dark' : 'light',
    })
  }

  const loginMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      apiFetch<LoginResponse>('/api/auth/login', { method: 'POST', auth: false, body: payload }),
    onSuccess: (data) => {
      setFailCount(0)
      setSimpleCaptcha(null)
      if (data.mfa_required && data.mfa_token) {          // password right: the code from the authenticator app comes next
        setMfaStep({ token: data.mfa_token, username: data.username })
        setMfaCode(''); setPassword('')
        return
      }
      finishLogin(data)
    },
    onError: async (err) => { await loginFailed(err) },
  })

  function finishLogin(data: LoginResponse) {
      try { sessionStorage.removeItem('noAutoLogin') } catch { /* */ }

      if (rememberMe) {
        try {
          localStorage.setItem(REMEMBER_ME_KEY, JSON.stringify({ username }))
        } catch {
          /* storage full/unavailable -- non-critical, skip remembering */
        }
        if (data.device_token) saveDevice({ username: data.username, token: data.device_token })
      } else {
        localStorage.removeItem(REMEMBER_ME_KEY)
        saveDevice(null)
      }

      // SECURITY (mirrors auth.py _PASSWORD_CHANGE_ALLOWLIST server-side
      // enforcement): admin-created accounts / admin password resets must
      // change their password before the main interface loads at all.
      if (data.must_change_password) {
        setPendingChange({ token: data.access_token, username: data.username, userId: data.user_id, role: data.role, enroll: !!data.mfa_enroll_required })
        return
      }
      if (data.mfa_enroll_required) {
        setPendingEnroll({ token: data.access_token, username: data.username, userId: data.user_id, role: data.role })
        return
      }
      login({ token: data.access_token, userId: data.user_id, username: data.username, role: data.role })
  }

  async function submitMfa(e: React.FormEvent) {
    e.preventDefault()
    if (!mfaStep) return
    setError(null); setMfaBusy(true)
    try {
      const data = await apiFetch<LoginResponse>('/api/auth/mfa/verify', { method: 'POST', auth: false, body: { mfa_token: mfaStep.token, code: mfaCode.trim() } })
      setMfaStep(null)
      finishLogin(data)
    } catch (err) {
      setMfaCode('')
      const expired = err instanceof ApiError && (/expired|sign in again/i.test(err.message) || err.status === 429)
      setError(err instanceof ApiError ? err.message : 'Could not check the code')
      if (expired) { setMfaStep(null); if (err instanceof ApiError && err.status === 429) await loginFailed(err) }
    } finally { setMfaBusy(false) }
  }

  async function loginFailed(err: unknown) {
      const message = err instanceof ApiError ? err.message : 'Login failed'
      setError(message)
      setPassword('')                      // a wrong password is retyped, not edited
      setFailCount((c) => c + 1)
      if (err instanceof ApiError && err.status === 429) {
        const secs = Number(/(\d+)\s*seconds?/.exec(message)?.[1] ?? 0)
        if (secs) { setLockLeft(secs); setError('Too many failed attempts: the sign-in button counts down until you can try again.') }
        setSimpleCaptcha(null)
        return                             // a new picture comes when the lock ends
      }
      if (err instanceof ApiError && err.status === 503) {   // the external captcha cannot be reached: the server now wants the picture
        await qc.invalidateQueries({ queryKey: ['captcha-config'] })
        await showCaptchaAfterFailure('simple')
        return
      }
      await showCaptchaAfterFailure()
  }

  async function continueAsDevice() {
    const d = readDevice()
    if (!d || deviceInFlight.current) return
    deviceInFlight.current = true
    try { sessionStorage.removeItem('noAutoLogin') } catch { /* */ }       // the user asked to continue: a later explicit logout sets the flag again
    setDeviceBusy(true); setError(null)
    try {
      const data = await apiFetch<LoginResponse>('/api/auth/device-login', { method: 'POST', auth: false, body: { device_token: d.token } })
      if (data.device_token) saveDevice({ username: data.username, token: data.device_token })
      if (data.mfa_enroll_required) { setPendingEnroll({ token: data.access_token, username: data.username, userId: data.user_id, role: data.role }); setDeviceBusy(false); deviceInFlight.current = false; return }
      login({ token: data.access_token, userId: data.user_id, username: data.username, role: data.role })
    } catch (err) {
      if (!(err instanceof ApiError) || err.status === 401 || err.status === 429) saveDevice(null)   // dead token: fall back to the password form
      setDevice(readDevice())
      setError(err instanceof ApiError ? err.message : 'Could not sign in with this device')
      setDeviceBusy(false); deviceInFlight.current = false
    }
  }
  function forgetDevice() {
    const d = readDevice()
    if (d) void apiFetch('/api/auth/forget-device', { method: 'POST', auth: false, body: { device_token: d.token } }).catch(() => undefined)
    saveDevice(null); setDevice(null)
  }
  // Coming back to the page (not from an explicit logout or an expired session): go straight in.
  useEffect(() => {
    let skip = false
    // NOT removed here: the login page can mount once BEFORE the logout reload (React renders the logged-out state), and consuming the
    // flag then made the page reload straight back into the app ("the exit button comes back"). It is cleared by an explicit
    // "Continue as ..." or a successful sign-in instead.
    try { skip = sessionStorage.getItem('noAutoLogin') === '1' || !!sessionStorage.getItem('loginNotice') } catch { /* */ }
    if (device && !skip) void continueAsDevice()
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    const captcha_token =
      captchaConfig?.enabled && captchaConfig.mode === 'hcaptcha' && hcaptchaWidgetId.current !== null
        ? (window as any).hcaptcha?.getResponse(hcaptchaWidgetId.current)
        : null
    loginMutation.mutate({
      username: username.trim(),
      password,
      remember_device: rememberMe,
      captcha_token,
      simple_captcha_id: simpleCaptcha?.challenge_id ?? null,
      simple_captcha_answer: simpleCaptcha ? simpleCaptchaAnswer : null,
    })
  }

  if (pendingEnroll) {
    const pe = pendingEnroll
    return (
      <MfaEnrollDialog
        token={pe.token}
        username={pe.username}
        onComplete={() => login({ token: pe.token, userId: pe.userId, username: pe.username, role: pe.role })}
        onCancel={() => { void apiFetch('/api/auth/logout', { method: 'POST', tokenOverride: pe.token }).catch(() => undefined); setPendingEnroll(null) }}
      />
    )
  }

  if (pendingChange) {
    return (
      <ForcedPasswordChangeDialog
        token={pendingChange.token}
        username={pendingChange.username}
        onComplete={(newToken) => {
          if (pendingChange.enroll) {           // the new session still has to enrol (the server keeps that flag too)
            setPendingEnroll({ token: newToken, userId: pendingChange.userId, username: pendingChange.username, role: pendingChange.role })
            setPendingChange(null)
            return
          }
          login({ token: newToken, userId: pendingChange.userId, username: pendingChange.username, role: pendingChange.role })
        }}
      />
    )
  }

  // THEME FIX (2026-10): this screen is a fixed dark design built from Tailwind scales
  // (bg-slate-950, text-slate-200, ...), but in the app's dark theme every scale is
  // MIRRORED (950 -> 50, 200 -> 800). After "dark mode -> logout" the card therefore turned
  // near-white while the inputs kept their hard-coded light text: invisible typing.
  // `scheme-light` re-declares the un-mirrored palette for this subtree (the same escape
  // hatch the Operation Log console uses) and .login-stage pins color-scheme: dark, so the
  // screen looks identical whatever theme the main app was left in.
  return (
    <div className={`login-stage scheme-light ${isDark ? '' : 'login-light'} relative flex min-h-screen items-center justify-center overflow-hidden p-4`}>
      <LangToggle className="absolute right-4 top-4 z-20 rounded-lg bg-white/10 px-3 py-2 text-xs font-bold text-slate-200 hover:bg-white/20" />
      {/* animated aurora + grid + drifting price line */}
      <div className="login-orb login-orb-a" />
      <div className="login-orb login-orb-b" />
      <div className="login-orb login-orb-c" />
      <div className="login-grid" />
      <svg className="login-line" viewBox="0 0 1200 300" preserveAspectRatio="none" aria-hidden>
        <defs>
          <linearGradient id="loginLineGrad" x1="0" x2="1">
            <stop offset="0" stopColor="#38bdf8" stopOpacity="0" />
            <stop offset="0.5" stopColor="#c084fc" stopOpacity="0.9" />
            <stop offset="1" stopColor="#f472b6" stopOpacity="0" />
          </linearGradient>
        </defs>
        <path
          d="M0 220 L80 190 L150 205 L230 140 L310 165 L400 90 L480 130 L570 70 L650 110 L740 55 L830 95 L920 40 L1010 80 L1100 30 L1200 60"
          fill="none"
          stroke="url(#loginLineGrad)"
          strokeWidth="3"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>

      <m.div
        initial={{ opacity: 0, y: 24, scale: 0.97 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.6, ease: [0.22, 1, 0.36, 1] }}
        className="login-card relative z-10 w-full max-w-md"
      >
        <div className="login-panel rounded-3xl bg-slate-950/90 p-8 shadow-2xl backdrop-blur-2xl sm:p-10">
          <m.div
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.15, duration: 0.5 }}
            className="mb-7 flex flex-col items-center text-center"
          >
            <div className="login-logo mb-4 flex h-16 w-16 items-center justify-center rounded-2xl">
              <TrendingUp className="h-8 w-8 text-white" />
            </div>
            <h1 className="bg-gradient-to-r from-sky-300 via-violet-300 to-pink-300 bg-clip-text text-3xl font-extrabold tracking-tight text-transparent">
              <BrandName plain />
            </h1>
            <p className="mt-1.5 flex items-center gap-1.5 text-sm text-slate-300/80">
              <Activity className="h-3.5 w-3.5 text-emerald-400" /> Sign in to your simulation workspace
            </p>
          </m.div>

          {error && (
            <m.div
              initial={{ opacity: 0, x: -8 }}
              animate={{ opacity: 1, x: 0 }}
              className="mb-4 flex items-center gap-2 rounded-xl border border-rose-400/30 bg-rose-500/15 px-3 py-2.5 text-sm text-rose-200"
            >
              <ShieldAlert className="h-4 w-4 shrink-0" /> {error}
            </m.div>
          )}

          {device && !mfaStep && (
            <div className="mb-5 rounded-2xl border border-violet-400/30 bg-violet-500/10 p-4 text-center">
              <button type="button" onClick={continueAsDevice} disabled={deviceBusy} className="login-btn group w-full">
                <span className="relative z-10 flex items-center justify-center gap-2"><User className="h-4 w-4" />{deviceBusy ? 'Signing in…' : `Continue as ${device.username}`}</span>
              </button>
              <button type="button" onClick={forgetDevice} className="mt-2 text-xs text-slate-300/80 underline-offset-2 hover:underline">Not you? Use another account</button>
            </div>
          )}
          {mfaStep ? (
            <m.form key="mfa" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} onSubmit={(e) => void submitMfa(e)} className="space-y-5" data-testid="mfa-step">
              <div className="flex items-start gap-3 rounded-2xl border border-sky-300/25 bg-sky-400/10 p-3 text-sm text-slate-200">
                <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-sky-300" />
                <span>Enter the 6-digit code from the authenticator app for <b>{mfaStep.username}</b>. Lost your phone? Type one of your recovery codes.</span>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="mfaCode" className="text-slate-200">Code</Label>
                <CodeInput id="mfaCode" autoFocus allowRecovery value={mfaCode} onChange={setMfaCode} className="login-input h-12 ps-3" />
              </div>
              <button type="submit" disabled={mfaBusy || mfaCode.replace(/[\s-]/g, '').length < 6} className="login-btn group disabled:cursor-not-allowed disabled:opacity-70">
                <span className="relative z-10 flex items-center justify-center gap-2"><ShieldCheck className="h-4 w-4" />{mfaBusy ? 'Checking…' : 'Verify and sign in'}</span>
              </button>
              <button type="button" onClick={() => { setMfaStep(null); setError(null) }} className="flex w-full items-center justify-center gap-1.5 text-xs text-slate-300/80 hover:underline">
                <ArrowLeft className="h-3.5 w-3.5" /> Back to the password
              </button>
            </m.form>
          ) : (
          <form onSubmit={handleSubmit} className="space-y-5">
            <div className="space-y-1.5">
              <Label htmlFor="username" className="text-slate-200">
                Username
              </Label>
              <div className="login-field">
                <User className="login-field-icon" />
                <Input
                  id="username"
                  autoComplete="username"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  minLength={3}
                  maxLength={24}
                  required
                  placeholder="Enter your username"
                  className="login-input"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                />
              </div>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="password" className="text-slate-200">
                Password
              </Label>
              <div className="login-field">
                <Lock className="login-field-icon" />
                <PasswordInput
                  id="password"
                  autoComplete="current-password"
                  maxLength={24}
                  required
                  placeholder="Enter your password"
                  className="login-input"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Checkbox id="rememberMe" checked={rememberMe} onCheckedChange={(v) => setRememberMe(Boolean(v))} className="border-slate-400" />
              <Label htmlFor="rememberMe" className="cursor-pointer font-normal text-slate-300">
                Remember me on this device (next time: no password)
              </Label>
            </div>

            {simpleCaptcha && (
              <m.div initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} className="rounded-2xl border border-violet-300/25 bg-white/[.06] p-3">
                <Label htmlFor="simpleCaptchaAnswer" className="mb-2 flex items-center gap-1.5 text-slate-200">
                  <ShieldAlert className="h-3.5 w-3.5 text-violet-300" /> Security check: type the {simpleCaptcha.length} characters you see
                </Label>
                <div className="flex items-center gap-2">
                  <img src={simpleCaptcha.image} alt="Security code picture" width={220} height={76} draggable={false}
                    className={`h-[64px] w-auto select-none rounded-xl shadow-inner ring-1 ring-white/15 transition-opacity ${captchaBusy ? 'opacity-40' : ''}`} />
                  <button type="button" onClick={() => void showCaptchaAfterFailure('simple')} disabled={captchaBusy} aria-label="Show a new picture" title="Show a new picture"
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-white/15 bg-white/10 text-slate-200 transition hover:bg-white/20 disabled:opacity-50">
                    <RefreshCw className={`h-4 w-4 ${captchaBusy ? 'animate-spin' : ''}`} />
                  </button>
                </div>
                <Input
                  ref={captchaInput}
                  id="simpleCaptchaAnswer"
                  autoComplete="off"
                  autoCapitalize="characters"
                  autoCorrect="off"
                  spellCheck={false}
                  maxLength={simpleCaptcha.length + 2}
                  required
                  placeholder="Code (not case-sensitive)"
                  className="login-input mt-2 ps-3 font-mono text-lg uppercase tracking-[0.35em] placeholder:font-sans placeholder:text-sm placeholder:normal-case placeholder:tracking-normal"
                  value={simpleCaptchaAnswer}
                  onChange={(e) => setSimpleCaptchaAnswer(e.target.value.toUpperCase())}
                />
              </m.div>
            )}
            <div ref={hcaptchaContainerRef} />

            <button type="submit" disabled={loginMutation.isPending || lockLeft > 0} className="login-btn group disabled:cursor-not-allowed disabled:opacity-70">
              <span className="relative z-10 flex items-center justify-center gap-2">
                {lockLeft > 0 ? <Timer className="h-4 w-4" /> : <LogIn className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />}
                {lockLeft > 0 ? `Try again in ${lockLeft} s` : loginMutation.isPending ? 'Logging in…' : 'Login to Market Simulator'}
              </span>
            </button>
          </form>
          )}
        </div>
      </m.div>
    </div>
  )
}
