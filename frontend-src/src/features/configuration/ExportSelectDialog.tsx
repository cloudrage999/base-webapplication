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


export interface ExportSelectDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  items: { key: string; label: string }[]
  onConfirm: (selectedKeys: string[]) => void
}

export function ExportSelectDialog({ open, onOpenChange, title, items, onConfirm }: ExportSelectDialogProps) {
  const [selected, setSelected] = useState<Set<string>>(new Set())

  useEffect(() => {
    if (open) setSelected(new Set(items.map((i) => i.key)))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const toggle = (key: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const handleConfirm = () => {
    if (selected.size === 0) {
      toast.error('Select at least one item to export.')
      return
    }
    onConfirm(Array.from(selected))
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <div className="max-h-80 space-y-1 overflow-y-auto">
          {items.map((item) => (
            <label key={item.key} className="flex items-center gap-2 border-b border-border py-2 last:border-0">
              <Checkbox checked={selected.has(item.key)} onCheckedChange={() => toggle(item.key)} />
              <span>{item.label}</span>
            </label>
          ))}
        </div>
        <p className="text-xs text-gray-500">
          One JSON file per selected item will download, named after it. Passwords are never included.
        </p>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleConfirm}>Export Selected</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

