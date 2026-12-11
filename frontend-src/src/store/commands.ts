import { create } from 'zustand'
import type { ComponentType } from 'react'

// Registry behind the Ctrl/Cmd+K command palette. The shell registers the
// navigation + preference commands; any tab can register its own while
// mounted (Orders: send/stop/focus search, Hub Lab: start/stop run ...).
export interface Command {
  id: string
  title: string
  group: string
  keywords?: string
  hint?: string // shortcut shown on the right
  icon?: ComponentType<{ className?: string }>
  run: () => void
  enabled?: () => boolean
}

interface CommandsState {
  open: boolean
  helpOpen: boolean
  commands: Record<string, Command[]>
  setOpen: (v: boolean) => void
  setHelpOpen: (v: boolean) => void
  register: (owner: string, cmds: Command[]) => () => void
}

export const useCommandsStore = create<CommandsState>((set) => ({
  open: false,
  helpOpen: false,
  commands: {},
  setOpen: (open) => set({ open }),
  setHelpOpen: (helpOpen) => set({ helpOpen }),
  register: (owner, cmds) => {
    set((s) => ({ commands: { ...s.commands, [owner]: cmds } }))
    return () =>
      set((s) => {
        const next = { ...s.commands }
        delete next[owner]
        return { commands: next }
      })
  },
}))
