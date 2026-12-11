import { create } from 'zustand'

// Replaces ui-modals.js's showAppConfirm()/showAppPrompt() + the single
// #appModalRoot it maintained by hand. Same idea -- one shared, imperative,
// async modal you can `await` from anywhere -- but as a tiny Zustand store
// driving ONE <ConfirmDialogHost/> mounted once in AppShell.tsx, instead of
// hand-rolled DOM node juggling. window.alert() itself is replaced by
// sonner's toast() (see main.tsx), since alert() was always fire-and-forget
// and never needed a return value.
interface ConfirmOptions {
  title?: string
  message: string
  confirmLabel?: string
  cancelLabel?: string
  destructive?: boolean
}

interface PromptOptions {
  title?: string
  message: string
  defaultValue?: string
}

export type AlertType = 'success' | 'error' | 'warning' | 'info'

interface AlertOptions {
  type: AlertType
  title: string
  message: string
}

interface ConfirmState {
  open: boolean
  mode: 'confirm' | 'prompt' | 'alert' | null
  options: ConfirmOptions | PromptOptions | AlertOptions | null
  resolve: ((value: boolean | string | null) => void) | null
}

export const useConfirmStore = create<ConfirmState>(() => ({
  open: false,
  mode: null,
  options: null,
  resolve: null,
}))

export function confirmDialog(options: ConfirmOptions): Promise<boolean> {
  return new Promise((resolve) => {
    useConfirmStore.setState({
      open: true,
      mode: 'confirm',
      options,
      resolve: (v) => resolve(Boolean(v)),
    })
  })
}

// Rich result pop-up (big animated status icon + colored header) for
// significant outcomes -- connect/disconnect, bulk-send results -- that
// deserve more presence than a corner toast. Legacy routed every alert()
// through a centered modal like this (ui-modals.js); toasts are kept for
// minor, high-frequency feedback only.
export function alertDialog(options: AlertOptions): Promise<void> {
  return new Promise((resolve) => {
    useConfirmStore.setState({
      open: true,
      mode: 'alert',
      options,
      resolve: () => resolve(),
    })
  })
}

export function promptDialog(options: PromptOptions): Promise<string | null> {
  return new Promise((resolve) => {
    useConfirmStore.setState({
      open: true,
      mode: 'prompt',
      options,
      resolve: (v) => resolve(v === null ? null : String(v)),
    })
  })
}

export function closeConfirmDialog(value: boolean | string | null) {
  const { resolve } = useConfirmStore.getState()
  resolve?.(value)
  useConfirmStore.setState({ open: false, mode: null, options: null, resolve: null })
}
