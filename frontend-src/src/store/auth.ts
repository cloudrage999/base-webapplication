import { create } from 'zustand'
import { claimWorkingState } from '@/lib/working-state'
import { persist } from 'zustand/middleware'
import type { UserRole } from '@/types/api'

interface AuthState {
  authToken: string | null
  userId: number | null
  username: string | null
  role: UserRole | null
  isAuthenticated: boolean
  login: (args: { token: string; userId: number; username: string; role: UserRole }) => void
  logout: () => void
}

// Persisted under the SAME localStorage keys the old app used
// (authToken/userId/username/userRole via config.js + auth.js), via a
// custom storage adapter below -- not required for correctness (this is
// a clean rewrite, not a shared runtime with the old app), but it means
// a person who's already logged in when this ships isn't forced to
// re-login the moment the new bundle deploys.
export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      authToken: null,
      userId: null,
      username: null,
      role: null,
      isAuthenticated: false,
      login: ({ token, userId, username, role }) => {
        // A different user than last time on this browser must not inherit the previous
        // user's saved tab state (see lib/working-state.ts).
        claimWorkingState(userId)
        set({ authToken: token, userId, username, role, isAuthenticated: true })
      },
      logout: () =>
        set({ authToken: null, userId: null, username: null, role: null, isAuthenticated: false }),
    }),
    {
      name: 'marketsim-auth',
      storage: {
        getItem: () => {
          const authToken = localStorage.getItem('authToken')
          const userId = localStorage.getItem('userId')
          const username = localStorage.getItem('username')
          const role = localStorage.getItem('userRole') as UserRole | null
          if (!authToken || !userId || !username || !role) return null
          return {
            state: {
              authToken,
              userId: parseInt(userId, 10),
              username,
              role,
              isAuthenticated: true,
            },
            version: 0,
          }
        },
        setItem: (_name, value) => {
          // BUG FIX (2026-09): this used to only ever WRITE keys when the
          // new value was truthy, and never cleared them otherwise -- so
          // logout() (which sets everything to null) left the OLD,
          // now-revoked token sitting in localStorage untouched. On the
          // logout flow's window.location.reload(), getItem() below would
          // immediately rehydrate that stale token as if the user were
          // still logged in, and every subsequent API call would then
          // fail with "Invalid or expired token" (the backend really did
          // revoke it) -- which looked like "logout doesn't work" and
          // cascaded into every tab showing an auth error. Each field now
          // explicitly mirrors the state, clearing it when null/falsy.
          const s = value.state as Partial<AuthState>
          if (s.authToken) localStorage.setItem('authToken', s.authToken)
          else localStorage.removeItem('authToken')
          if (s.userId != null) localStorage.setItem('userId', String(s.userId))
          else localStorage.removeItem('userId')
          if (s.username) localStorage.setItem('username', s.username)
          else localStorage.removeItem('username')
          if (s.role) localStorage.setItem('userRole', s.role)
          else localStorage.removeItem('userRole')
        },
        removeItem: () => {
          localStorage.removeItem('authToken')
          localStorage.removeItem('userId')
          localStorage.removeItem('username')
          localStorage.removeItem('userRole')
        },
      },
    },
  ),
)
