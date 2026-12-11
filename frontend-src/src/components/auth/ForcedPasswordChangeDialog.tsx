import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { KeyRound } from 'lucide-react'
import { m } from 'motion/react'
import { apiFetch, ApiError } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { PasswordInput } from '@/components/ui/password-input'

interface Props {
  token: string
  username: string
  onComplete: (newToken: string) => void
}

const REMEMBER_ME_KEY = 'marketSimRememberMe'

// SECURITY (mirrors auth.py): shown after a login where must_change_password
// is true (admin-created account or admin password reset). The main
// interface never mounts until this completes -- the backend independently
// enforces the same thing server-side (every endpoint except this one and
// logout is rejected until the password is changed), this is just the UI.
export function ForcedPasswordChangeDialog({ token, username, onComplete }: Props) {
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [error, setError] = useState<string | null>(null)

  const mutation = useMutation({
    mutationFn: () =>
      apiFetch<{ access_token: string }>('/api/auth/change-password', {
        method: 'POST',
        auth: true,
        tokenOverride: token,
        body: { current_password: currentPassword, new_password: newPassword },
      }),
    onSuccess: (data) => {
      // The password is never stored by the app any more (only the username is remembered), so nothing to update here.
      onComplete(data.access_token)
    },
    onError: (err) => setError(err instanceof ApiError ? err.message : 'Password change failed'),
  })

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (newPassword !== confirmPassword) {
      setError('New passwords do not match')
      return
    }
    setError(null)
    mutation.mutate()
  }

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <m.div
        initial={{ opacity: 0, scale: 0.97 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ duration: 0.25 }}
        className="w-full max-w-md rounded-xl border border-border bg-surface p-8 shadow-lg"
      >
        <div className="mb-1 flex items-center gap-2 text-lg font-semibold text-gray-900">
          <KeyRound className="h-5 w-5 text-primary" /> Password Change Required
        </div>
        <p className="mb-6 text-sm text-gray-500">
          Your password was set by an administrator. Please choose a new password before continuing.
        </p>

        {error && <div className="mb-4 rounded-md bg-danger-light px-3 py-2 text-sm text-danger">{error}</div>}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="fpcCurrentPassword">Current Password</Label>
            <PasswordInput
              id="fpcCurrentPassword"
              autoComplete="current-password"
              maxLength={24}
              required
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="fpcNewPassword">New Password</Label>
            <PasswordInput
              id="fpcNewPassword"
              autoComplete="new-password"
              minLength={10}
              maxLength={24}
              required
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
            />
            <p className="text-xs text-gray-400">10-24 characters, with uppercase, lowercase, a digit, and a symbol.</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="fpcConfirmPassword">Confirm New Password</Label>
            <PasswordInput
              id="fpcConfirmPassword"
              autoComplete="new-password"
              minLength={10}
              maxLength={24}
              required
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
            />
          </div>
          <Button type="submit" className="w-full" disabled={mutation.isPending}>
            {mutation.isPending ? 'Saving…' : 'Set New Password'}
          </Button>
        </form>
      </m.div>
    </div>
  )
}
