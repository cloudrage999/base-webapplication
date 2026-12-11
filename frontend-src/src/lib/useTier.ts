import { useMemo } from 'react'
import { usePersonalize } from '@/store/personalize'
import { resolveTier, type Tier } from './quality'

/** The graphics tier for this computer and this person's Quality setting (Personalise > Dashboard). */
export function useTier(): Tier {
  const q = usePersonalize((s) => s.quality)
  return useMemo(() => resolveTier(q), [q])
}
export const tierNow = (): Tier => resolveTier(usePersonalize.getState().quality)
