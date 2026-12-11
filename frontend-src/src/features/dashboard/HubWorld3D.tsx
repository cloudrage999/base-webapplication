import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Canvas, useFrame, useThree } from '@react-three/fiber'
import { OrbitControls, PerformanceMonitor } from '@react-three/drei'
import { useAdaptive } from './adaptive'
import { StationOrModel } from './worldModels'
import { ATMOS } from './worldAtmos'
import { TierCtx, useSceneTier } from '@/lib/quality'
import { tierNow, useTier } from '@/lib/useTier'
import { Ready, Reveal, useRenderGate, useStaged } from './hubGate'
import * as THREE from 'three'
import { RotateCcw } from 'lucide-react'
import { Bloom, BrightnessContrast, EffectComposer, HueSaturation, N8AO, ToneMapping, Vignette } from '@react-three/postprocessing'
import { ToneMappingMode } from 'postprocessing'
import { useThemeStore } from '@/store/theme'
import { usePersonalize } from '@/store/personalize'
import type { TopoLevel } from './HubTopology'
import { Boundary, River } from './HubCosmos3D'
import { Caption } from './worldKit'
import { Rig } from './HubCosmos3D'
import { GEO, type ArtId } from './HubArt'
import { StationDetail } from './stationDetail'
import { Environment, WORLDS, prefetchWorld, type WorldDef } from './worldScenes'
import type { WorldId } from './worldGen'
import type { HeightField } from './worldGen'
import { Floating, HubBody, Platform, ReceiverBody, SenderBody, coreColor, type HubKind, type ReceiverKind, type SenderKind, type SPal } from './worldStations'

// The worlds as complete, procedural 3D environments (terrain, sky, liquids, props: see worldScenes.tsx) around three 3D stations; drag to fly
// all the way around (360 degrees), scroll to zoom. The stream between the stations is the same
// River as in Cosmos and follows the real message rate. Status = core colour + symbol + word in the caption.

interface Props { hub: TopoLevel; sender: TopoLevel; receiver: TopoLevel; hubName: string | null; sendRate: number; recvRate: number; senderPort?: number | null; receiverPort?: number | null }
interface Cfg { pal: SPal; sender: SenderKind; hub: HubKind; receiver: ReceiverKind; rough: boolean; stream: [string, string]; key: string; fill: string; bg: string
  fx: { count: number; vel: [number, number, number]; size: number; color: string; sway?: number; opacity?: number }[] }
const CFG: Record<ArtId, Cfg> = {
  frozen: { pal: { hull: '#8fa6c4', trim: '#cfe2f5', glow: '#38bdf8', accent: '#9be7ff', glass: '#9fdcff' }, sender: 'crystal', hub: 'castle', receiver: 'dome', rough: false, stream: ['#38bdf8', '#e0f7ff'], key: '#d6ecff', fill: '#4a7ac0', bg: '#0b1d3a',
    fx: [{ count: 320, vel: [-5, -2.2, 0], size: 0.22, color: '#ffffff', opacity: 0.85 }] },
  lava: { pal: { hull: '#3b2b30', trim: '#6a4540', glow: '#ff7a1a', accent: '#ffb347', glass: '#ff9a4a' }, sender: 'volcano', hub: 'castle', receiver: 'spikedome', rough: true, stream: ['#ff7a1a', '#ffd166'], key: '#ffa860', fill: '#7a2a14', bg: '#1a0805',
    fx: [{ count: 240, vel: [1, 5, 0], size: 0.28, color: '#ff9a3c', sway: 0.8 }] },
  poison: { pal: { hull: '#2f3d28', trim: '#4a6234', glow: '#7dff3a', accent: '#c8ff4a', glass: '#7dff8a' }, sender: 'orbcage', hub: 'castle', receiver: 'dome', rough: true, stream: ['#7dff3a', '#e2ffb0'], key: '#c0f08a', fill: '#2a6a2a', bg: '#07140a',
    fx: [{ count: 200, vel: [0.4, 1.1, 0], size: 0.3, color: '#b6ff5a', sway: 0.6, opacity: 0.7 }] },
  magic: { pal: { hull: '#2c2378', trim: '#6a58c8', glow: '#c4b5fd', accent: '#fcd34d', glass: '#b8a4ff' }, sender: 'rune', hub: 'planet', receiver: 'dome', rough: true, stream: ['#c4b5fd', '#fcd34d'], key: '#d6c8ff', fill: '#5a40c0', bg: '#0a0524',
    fx: [{ count: 260, vel: [0.3, 1.3, 0], size: 0.22, color: '#fcd34d', sway: 0.5 }] },
  desert: { pal: { hull: '#8a6a44', trim: '#d4aa68', glow: '#ffb347', accent: '#ffd27a', glass: '#ffd9a0' }, sender: 'spikedome', hub: 'dome', receiver: 'dome', rough: false, stream: ['#ffb347', '#fff1b0'], key: '#ffd29a', fill: '#b0602a', bg: '#7a3a14',
    fx: [{ count: 260, vel: [16, 0.5, 0], size: 0.2, color: '#f3c98a', opacity: 0.55 }] },
  forest: { pal: { hull: '#7a5a34', trim: '#a8884e', glow: '#4ade80', accent: '#5eead4', glass: '#8affc0', leaf: '#2f9f4a' }, sender: 'tree', hub: 'tree', receiver: 'treehouse', rough: true, stream: ['#4ade80', '#5eead4'], key: '#eaffd8', fill: '#3a9a60', bg: '#0c2a1c',
    fx: [{ count: 110, vel: [0.3, 0.4, 0], size: 0.3, color: '#b8ffd8', sway: 1 }] },
  sea: { pal: { hull: '#4a7090', trim: '#86b8d8', glow: '#38e1ff', accent: '#7ff0ff', glass: '#9fe4ff' }, sender: 'sub', hub: 'saucer', receiver: 'dome', rough: false, stream: ['#38e1ff', '#e0ffff'], key: '#9fe4ff', fill: '#2a7ab8', bg: '#05355a',
    fx: [{ count: 240, vel: [0, 2, 0], size: 0.22, color: '#d8f6ff', opacity: 0.75, sway: 0.4 }] },
}

export const prefetchLook = (w: WorldId) => prefetchWorld(w, tierNow() === 'high')
/** Keeps the camera above the ground (and under the sea surface) wherever it is dragged. */
function Keep({ field }: { field: React.MutableRefObject<{ hf: HeightField; d: WorldDef } | null> }) {
  const camera = useThree((s) => s.camera)
  useFrame(() => {
    const f = field.current; if (!f) return
    const lo = f.hf.h(camera.position.x, camera.position.z) + 4, hi = f.d.surfY ? f.d.surfY - 3 : 1e9
    if (camera.position.y < lo) camera.position.y = lo
    if (camera.position.y > hi) camera.position.y = hi
  })
  return null
}

/** Marks every mesh inside as a shadow caster/receiver (the stations are built from many small meshes). */
function Shadowed({ children }: { children: ReactNode }) {
  const g = useRef<THREE.Group>(null)
  const tier = useSceneTier()
  useEffect(() => { if (tier !== 'low') g.current?.traverse((o) => { if ((o as THREE.Mesh).isMesh) { o.castShadow = true; o.receiveShadow = true } }) })
  return <group ref={g}>{children}</group>
}
const SX = 25                                                               // station spacing
function Scene({ world, props, reduce, field, rig }: { world: ArtId; props: Props; reduce: boolean; field: React.MutableRefObject<{ hf: HeightField; d: WorldDef } | null>; rig: React.MutableRefObject<{ fit: () => void; touched: boolean } | null> }) {
  const tier = useSceneTier()
  const c = CFG[world], wd = WORLDS[world]
  const { hub, sender, receiver, hubName, sendRate, recvRate, senderPort, receiverPort } = props
  const sendOk: TopoLevel = sender === 'ok' && hub === 'ok' ? 'ok' : sender === 'down' || hub === 'down' ? 'down' : sender === 'warn' ? 'warn' : 'idle'
  const recvOk: TopoLevel = receiver === 'ok' && hub === 'ok' ? 'ok' : receiver === 'down' || hub === 'down' ? 'down' : receiver === 'warn' ? 'warn' : 'idle'
  const RH = 8, RS = 5, y0 = 3.5
  const P = useMemo(() => ({ s: new THREE.Vector3(-SX, y0 + RS * 0.7, 0), h: new THREE.Vector3(0, y0 + RH * 0.5, 0), r: new THREE.Vector3(SX, y0 + RS * 0.6, 0) }), [])
  const bow = useMemo(() => ({ s: new THREE.Vector3(0, 2.4, 0), r: new THREE.Vector3(0, -1.6, 0) }), [])
  const shadow = '0 1px 6px rgba(0,0,0,.95)'
  const onField = useCallback((hf: HeightField, d: WorldDef) => { field.current = { hf, d } }, [field])
  const gy = wd.spec.flatY + 0.2
  const pad = (x: number, r: number, l: TopoLevel) => (
    <group position={[x, gy, 0]}>
      <mesh rotation={[-Math.PI / 2, 0, 0]}><ringGeometry args={[r * 1.05, r * 1.18, 64]} /><meshBasicMaterial color={coreColor(c.pal, l)} transparent opacity={l === 'idle' ? 0.35 : 0.85} toneMapped={false} fog={false} /></mesh>
      <mesh rotation={[-Math.PI / 2, 0, 0]}><circleGeometry args={[r * 1.05, 64]} /><meshBasicMaterial color={coreColor(c.pal, l)} transparent opacity={l === 'idle' ? 0.05 : 0.14} toneMapped={false} depthWrite={false} fog={false} /></mesh>
      {tier === 'high' && l !== 'idle' && <pointLight position={[0, 3, 0]} color={coreColor(c.pal, l)} intensity={420} distance={34} decay={1.8} />}
    </group>
  )
  return (
    <>
      <Environment world={world} reduce={reduce} hq={tier === 'high'} ibl={tier !== 'low'} sh={tier === 'low' ? 0 : tier === 'mid' ? 1024 : 3072} tier={tier === 'flat' ? 'low' : tier} onField={onField} />
      <Keep field={field} />
      <Shadowed>
      <Floating pos={[-SX, y0, 0]} phase={0} reduce={reduce}><StationOrModel world={world} role="sender" scale={RS}><group scale={RS}><Platform pal={c.pal} level={sender} reduce={reduce} rough={c.rough} /><StationDetail pal={c.pal} level={sender} reduce={reduce} seed={1} /><SenderBody kind={c.sender} pal={c.pal} level={sender} reduce={reduce} /></group></StationOrModel></Floating>
      <Floating pos={[0, y0, 0]} phase={2} reduce={reduce}><StationOrModel world={world} role="hub" scale={RH}><group scale={RH}><Platform pal={c.pal} level={hub} reduce={reduce} rough={c.rough} /><StationDetail pal={c.pal} level={hub} reduce={reduce} seed={2} big /><HubBody kind={c.hub} pal={c.pal} level={hub} reduce={reduce} /></group></StationOrModel></Floating>
      <Floating pos={[SX, y0, 0]} phase={4} reduce={reduce}><StationOrModel world={world} role="receiver" scale={RS}><group scale={RS}><Platform pal={c.pal} level={receiver} reduce={reduce} rough={c.rough} /><StationDetail pal={c.pal} level={receiver} reduce={reduce} seed={3} /><ReceiverBody kind={c.receiver} pal={c.pal} level={receiver} reduce={reduce} /></group></StationOrModel></Floating>
      </Shadowed>
      {pad(-SX, RS, sender)}{pad(0, RH, hub)}{pad(SX, RS, receiver)}
      <Caption pos={[-SX, 14, 0]} name="Sender" sub="order session" level={sender} port={senderPort} ink="#ffffff" subInk="#e2ecf7" shadow={shadow} />
      <Caption pos={[0, 22.5, 0]} name="HUB" sub={hubName ?? 'no active hub'} level={hub} ink="#ffffff" subInk="#e2ecf7" shadow={shadow} />
      <Caption pos={[SX, 14, 0]} name="Receiver" sub="response session" level={receiver} port={receiverPort} ink="#ffffff" subInk="#e2ecf7" shadow={shadow} />
      <River from={P.s} to={P.h} fromR={RS * 1.1} toR={RH * 1.1} bow={bow.s} rate={sendRate} level={sendOk} reduce={reduce} label colors={c.stream} width={0.3} />
      <River from={P.h} to={P.r} fromR={RH * 1.1} toR={RS * 1.1} bow={bow.r} rate={recvRate} level={recvOk} reduce={reduce} label colors={c.stream} width={0.3} />
      <Rig api={rig} camY={wd.spec.id === 'sea' ? 10 : 12} look={LOOK} halfW={36} halfH={21} />
    </>
  )
}
const LOOK = new THREE.Vector3(0, 9, 0)

export function HubWorld3D({ world, fallback, ...props }: Props & { world: ArtId; fallback: ReactNode }) {
  const g = GEO[world]
  const motion = usePersonalize((s) => s.motion)
  const reduce = useThemeStore((s) => s.reduceMotion) || motion === 'off'
  const tier = useTier()
  const A = useAdaptive(tier === 'high' ? 2 : tier === 'mid' ? 1.4 : 1)
  const box = useRef<HTMLDivElement>(null)
  const rig = useRef<{ fit: () => void; touched: boolean } | null>(null)
  const field = useRef<{ hf: HeightField; d: WorldDef } | null>(null)
  const run = useRenderGate(box), post = useStaged(), [shown, setShown] = useState(false)
  const label = `Hub link topology, ${g.title} world. Hub ${props.hub}, sender ${props.sender}, receiver ${props.receiver}. Sending ${Math.round(props.sendRate)} messages per second, receiving ${Math.round(props.recvRate)}.`
  return (
    <div ref={box} className="relative overflow-hidden" style={{ height: 'clamp(420px, 44vw, 640px)', width: '100%', cursor: 'grab', background: CFG[world].bg }} role="img" aria-label={label}>
      <Boundary fallback={fallback}>
        {(
          <Canvas key={world} shadows={tier === 'low' || A.lite ? false : tier === 'high' ? 'soft' : 'basic'} frameloop={!run ? 'never' : reduce ? 'demand' : 'always'} dpr={A.dpr} camera={{ position: [0, 16, 60], fov: 45, near: 0.5, far: 3000 }} gl={{ antialias: true, powerPreference: 'high-performance' }}>
            <Ready after={post || tier === 'low' || A.lite} onReady={() => setShown(true)} />
            <TierCtx.Provider value={tier}><Scene world={world} props={props} reduce={reduce} field={field} rig={rig} /></TierCtx.Provider>
            {tier !== 'low' && post && !A.lite && (tier === 'high' ? (
              <EffectComposer multisampling={2} enableNormalPass={false}>
                <N8AO aoRadius={5} distanceFalloff={1.2} intensity={2.6} color="#05080c" quality="medium" halfRes />
                <Bloom mipmapBlur luminanceThreshold={1} luminanceSmoothing={0.25} intensity={0.85} radius={0.8} />
                <ToneMapping mode={ToneMappingMode.ACES_FILMIC} />
                <HueSaturation saturation={ATMOS[world].sat} />
                <BrightnessContrast brightness={-0.05} contrast={ATMOS[world].con} />
                <Vignette eskil={false} offset={0.3} darkness={0.5} />
              </EffectComposer>
            ) : (
              <EffectComposer multisampling={0} enableNormalPass={false}>
                <Bloom mipmapBlur luminanceThreshold={1} luminanceSmoothing={0.25} intensity={1.0} radius={0.7} />
                <Vignette eskil={false} offset={0.3} darkness={0.5} />
              </EffectComposer>
            ))}
            <OrbitControls makeDefault enableDamping dampingFactor={0.07} enablePan={false} rotateSpeed={0.6} zoomSpeed={0.9} minDistance={16} maxDistance={world === 'sea' ? 100 : 95} minPolarAngle={Math.PI * 0.12} maxPolarAngle={Math.PI * 0.495} target={[0, 4, 0]} onStart={() => { A.onStart(); if (rig.current) rig.current.touched = true }} onEnd={A.onEnd} />
            <PerformanceMonitor ms={300} iterations={8} bounds={() => [24, 55]} flipflops={1} onFallback={A.decline} />
          </Canvas>
        )}
      </Boundary>
      <Reveal on={shown}>{fallback}</Reveal>
      <button type="button" onClick={() => rig.current?.fit()} className="absolute end-2 top-2 inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-semibold" style={{ background: 'rgba(8,12,22,.82)', borderColor: 'rgba(255,255,255,.25)', color: '#fff' }}>
        <RotateCcw className="h-3 w-3" aria-hidden /> Reset view
      </button>
      <span className="pointer-events-none absolute start-2 top-1.5 rounded px-1 text-[10px] text-white/80" style={{ textShadow: '0 1px 4px rgba(0,0,0,.8)' }}>{g.title}</span>
    </div>
  )
}
