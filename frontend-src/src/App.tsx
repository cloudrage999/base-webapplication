import { useAuthStore } from '@/store/auth'
import { LoginPage } from '@/components/auth/LoginPage'
import { AppShell } from '@/components/layout/AppShell'

export default function App() {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated)
  return (
    <>
      {isAuthenticated ? <AppShell /> : <LoginPage />}
    </>
  )
}
