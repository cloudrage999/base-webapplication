import { useRef } from 'react'

/** True from the first render where `v` was true, for good: an on-demand (lazy) dialog stays mounted after its first opening,
 *  so closing it still animates and reopening it is instant. */
export function useEver(v: boolean): boolean {
  const r = useRef(false)
  if (v) r.current = true
  return r.current
}
