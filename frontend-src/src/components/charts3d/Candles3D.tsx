import { useMemo, useState } from 'react'
import { Edges, Html } from '@react-three/drei'
import { Walls } from './Stage'
import Scene from './Scene'
import { c3 } from '@/lib/color3d'
import { statusColor, useIsDark } from '@/lib/palette'

export interface Candle3 { t: number; o: number; h: number; l: number; c: number }
const W = 10, H = 3.4

/** Candlesticks as solid bars with a wick; the newest 60 are shown. Green closed higher than it opened, red lower. */
export default function Candles3D({ candles, height = 420 }: { candles: Candle3[]; height?: number }) {
  const dark = useIsDark()
  const [hot, setHot] = useState<number | null>(null)
  const use = candles.slice(-60)
  const g = useMemo(() => c3(statusColor('accepted')), [dark]), r = useMemo(() => c3(statusColor('rejected')), [dark])
  if (use.length < 2) return <p className="grid h-48 place-items-center text-center text-xs text-gray-500">Candles appear once the last price has been seen in two periods.</p>
  let lo = Math.min(...use.map((c) => c.l)), hi = Math.max(...use.map((c) => c.h)); const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.01 || 1; lo -= pad; hi += pad
  const Y = (v: number) => ((v - lo) / (hi - lo)) * H
  const step = W / use.length, bw = step * 0.62
  const f = hot != null ? use[hot] : null
  return (
    <Scene height={Math.max(height, 300)} camera={[0, 4.2, 9.5]} target={[0, 1.5, 0]} hint="drag to rotate · hover a candle">
      <Walls w={W} h={H} d={1.8} fmt={(x) => (lo + (hi - lo) * x).toLocaleString(undefined, { maximumFractionDigits: 2 })} color="#7c8cff" />
      {use.map((c, i) => {
        const up = c.c >= c.o, col = up ? g : r, x = -W / 2 + step * (i + 0.5)
        const top = Y(Math.max(c.o, c.c)), bot = Y(Math.min(c.o, c.c)), body = Math.max(0.04, top - bot)
        const on = hot === i
        return (
          <group key={c.t} position={[x, 0, 0]} onPointerOver={(e) => { e.stopPropagation(); setHot(i) }} onPointerOut={() => setHot(null)}>
            <mesh position={[0, (Y(c.h) + Y(c.l)) / 2, 0]}><boxGeometry args={[0.03, Math.max(0.03, Y(c.h) - Y(c.l)), 0.03]} /><meshBasicMaterial color={col} /></mesh>
            <mesh position={[0, bot + body / 2, 0]}>
              <boxGeometry args={[bw, body, bw * 1.6]} />
              <meshStandardMaterial color={col} roughness={0.35} metalness={0.2} emissive={col} emissiveIntensity={on ? 0.6 : 0.22} />
              <Edges color={on ? '#ffffff' : col.clone().multiplyScalar(1.7)} />
            </mesh>
          </group>
        )
      })}
      {f && <Html position={[0, H + 0.5, 0]} center style={{ pointerEvents: 'none' }}><div className="whitespace-nowrap rounded-lg bg-black/70 px-2 py-1 text-center text-xs font-bold text-white">{new Date(f.t).toLocaleTimeString()} · O {f.o} H {f.h} L {f.l} C {f.c}</div></Html>}
    </Scene>
  )
}
