// The ONE file a product edits to become itself: its name, its mark, and the tabs it adds to the platform's own
// (Home, Team Workspace, Monitoring, Configuration, Admin Panel, Logs). Everything else in the shell reads from here.
import type { ComponentType } from 'react'
import { Boxes, type LucideIcon } from 'lucide-react'

export const PRODUCT = {
  /** Shown in the sidebar, the top bar, the sign-in page and the browser tab. `accent` is the coloured part. */
  name: 'App', accent: 'Base',
  tagline: 'The platform every product starts from',
  icon: Boxes as LucideIcon,
}

export interface ProductTab {
  id: string
  label: string
  icon: LucideIcon
  /** Alt+letter shortcut; must not clash with the platform's (h, t, m, c, a, l). */
  letter: string
  adminOnly?: boolean
  /** The tab's module, loaded on first visit (and prefetched while the browser is idle). */
  load: () => Promise<Record<string, ComponentType<any>>>
  /** The component exported by that module. */
  component: string
  /** Pass `active` to the component (for tabs that pause their polling while hidden). */
  wantsActive?: boolean
  /** One line saying what the tab is for, shown where an administrator turns tabs on and off for a person. */
  hint?: string
}

/** The product's own tabs, shown after Home in this order. The base has none. */
export const PRODUCT_TABS: ProductTab[] = []

/** Optional: the product's own block at the top of Home (its "start here": recent work, favourites, quick actions).
 *  Loaded lazily, like a tab. */
export const PRODUCT_HOME: (() => Promise<{ default: ComponentType }>) | null = null

/** Optional: the product's own sections in Configuration (administrators), shown before Settings and Secrets. */
export const PRODUCT_SETTINGS: { id: string; label: string; icon: LucideIcon; Component: ComponentType }[] = []

/** Optional: Quick-tour steps for the product's own tabs. `find` matches visible text in the tab; `sel` is a CSS selector. */
export const PRODUCT_TOURS: Record<string, { title: string; text: string; sel?: string; find?: RegExp }[]> = {}
