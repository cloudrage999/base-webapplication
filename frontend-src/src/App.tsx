import { useAuthStore } from '@/store/auth'
import { LoginPage } from '@/components/auth/LoginPage'
import { HubKeepAlive } from '@/features/dashboard/hubKeepAlive'
import { AppShell } from '@/components/layout/AppShell'

export default function App() {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated)
  return (
    <>
      <HubKeepAlive />
      {isAuthenticated ? <AppShell /> : <LoginPage />}
    </>
  )
}
