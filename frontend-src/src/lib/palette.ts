import { useThemeStore } from '@/store/theme'

// The semantic status palette for places CSS classes can't reach (canvas
// charts). Reads the same --st-* variables the Tailwind `st-*` classes use,
// so the Distribution pie, the Real-time Flow chart, the stat tiles, the
// history rows and the Operation Log can never drift apart.
export type StatusKey = 'sent' | 'accepted' | 'rejected' | 'executed' | 'pending'

export function statusRgb(key: StatusKey): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue(`--st-${key}`).trim()
  return v || '100 116 139'
}
export function statusColor(key: StatusKey, alpha = 1): string {
  return `rgb(${statusRgb(key)} / ${alpha})`
}
export function cssVar(name: string, fallback = ''): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback
}
/** Re-render trigger for canvas code: changes whenever the theme flips. */
export function useIsDark(): boolean {
  return useThemeStore((s) => s.isDark)
}

/** Status colours (accepted / rejected / executed / pending), shared by every view. */
export function statusOfMessageType(t: string): StatusKey | null {
  if (t === '0172') return 'accepted'
  if (t === '0144' || t === '0147' || t === '0182') return 'rejected'
  if (t === '0105') return 'executed'
  return null
}
