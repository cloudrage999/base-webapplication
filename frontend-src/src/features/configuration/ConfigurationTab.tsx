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
  Gauge,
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

import { HubConfigSection } from './HubConfigSection'
import { DbConfigSection } from './DbConfigSection'
import { RateLimitSection } from './RateLimitSection'
import { SystemConfigSection, InfraSecretsSection } from './SystemConfigSection'
import { SubTabs, useSub } from '@/components/ui/SubTabs'
import { KeyRound } from 'lucide-react'

// Port of configuration.js, including Import/Export. Passwords are never
// exported for hubs or DB configs -- exported files carry connection
// details only. Import walks you through each imported item one at a
// time (Add dialog pre-filled, minus password) so you re-enter
// credentials before each save, then auto-advances to the next --
// matching the legacy behavior exactly.
type CfgSub = 'connections' | 'ratelimit' | 'system' | 'secrets'
const CFG_SUBS: readonly CfgSub[] = ['connections', 'ratelimit', 'system', 'secrets']

export function ConfigurationTab() {
  const isAdmin = useAuthStore((s) => s.role === 'admin')
  const [sub, setSub] = useSub<CfgSub>('config', CFG_SUBS, 'connections')
  const cur: CfgSub = !isAdmin ? 'connections' : sub
  return (
    <div className="space-y-4">
      {/* Hub and database configuration keep exactly their old layout (stacked cards); the admin-only parts get their own tabs. */}
      {isAdmin && (
        <SubTabs id="cfg" label="Configuration sections" value={cur} onChange={setSub}
          tabs={[{ id: 'connections', label: 'Hub & Database', icon: Plug }, { id: 'ratelimit', label: 'Rate limit', icon: Gauge }, { id: 'system', label: 'System', icon: SlidersHorizontal }, { id: 'secrets', label: 'Infrastructure secrets', icon: KeyRound }]} />
      )}
      {cur === 'connections' && <><HubConfigSection /><DbConfigSection /></>}
      {isAdmin && cur === 'ratelimit' && <RateLimitSection />}
      {isAdmin && cur === 'system' && <SystemConfigSection />}
      {isAdmin && cur === 'secrets' && <InfraSecretsSection />}
    </div>
  )
}

// ============================================================
// Hub Configuration
// ============================================================

// Colour-codes system-config keys by the subsystem they belong to.
