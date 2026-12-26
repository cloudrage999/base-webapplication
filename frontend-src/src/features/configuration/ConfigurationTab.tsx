import { SlidersHorizontal, KeyRound } from 'lucide-react'
import { useAuthStore } from '@/store/auth'
import { SubTabs, useSub } from '@/components/ui/SubTabs'
import { SystemConfigSection, SecretsSection } from './SystemConfigSection'
import { PRODUCT_SETTINGS } from '@/app/product'

// Configuration (administrators): the product's own settings sections first (app/product.tsx), then the platform's
// Settings (changed while the application runs) and Secrets (status of the stack's passwords and keys, changed on the server).
const BASE = [
  { id: 'system', label: 'Settings', icon: SlidersHorizontal },
  { id: 'secrets', label: 'Secrets', icon: KeyRound },
]

export function ConfigurationTab() {
  const isAdmin = useAuthStore((s) => s.role === 'admin')
  const tabs = [...PRODUCT_SETTINGS.map(({ id, label, icon }) => ({ id, label, icon })), ...BASE]
  const ids = tabs.map((t) => t.id)
  const [sub, setSub] = useSub<string>('config', ids, ids[0])
  if (!isAdmin) return <p className="py-10 text-center text-sm text-gray-500">Configuration is for administrators.</p>
  const Own = PRODUCT_SETTINGS.find((s) => s.id === sub)?.Component
  return (
    <div className="space-y-4">
      <SubTabs id="cfg" label="Configuration sections" value={sub} onChange={setSub} tabs={tabs} />
      {Own && <Own />}
      {sub === 'system' && <SystemConfigSection />}
      {sub === 'secrets' && <SecretsSection />}
    </div>
  )
}
