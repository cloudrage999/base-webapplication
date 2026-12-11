import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Canvas, useThree } from '@react-three/fiber'
import { Html, OrbitControls, PerformanceMonitor } from '@react-three/drei'
import { Bloom, EffectComposer, Vignette } from '@react-three/postprocessing'
import { useAdaptive } from './adaptive'
import { TierCtx, useSceneTier } from '@/lib/quality'
import { useTier } from '@/lib/useTier'
import { Ready, Reveal, useRenderGate, useStaged } from './hubGate'
import * as THREE from 'three'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { ArrowLeft, Database, RotateCcw, Send } from 'lucide-react'
import { Hud, TopChip, chrome, fmt, DOT, GLYPH, WORD } from './sceneHud'
import { useThemeStore } from '@/store/theme'
import { usePersonalize } from '@/store/personalize'
import type { TopoLevel } from './HubTopology'
import { Boundary, LightCtx, Rig } from './HubCosmos3D'
import { Particles } from './worldKit'
import { NODE_TONE } from './systemsParts'
import { Bokeh, Keyboard, Monitor, Orbiters, Port, TowerPC } from './systemsDesk'
import { DataRiver } from './systemsFloat'
import { Arrow, GlassFrame, GlossFloor, ServerCase, HoloDisc, CircuitDome } from './systemsHolo'
import { SkyDome, type SkyCfg } from './worldShaders'
import { ScenePoster, SnapShooter } from './scenePoster'
import { DataPipe, wavePath } from './systemsPipe'

// The default look, "Computer Systems", drawn after the concept picture: two floating neon platforms in a sunset space city. Left: the Web Application
// (a glass cube holding the Sender and the Receiver). Right: the Hub Server tower. A green Request stream and an orange Response stream run between
// them; their speed follows the REAL msg/s. 360 degrees around: planet, moon, skyline and floating islands with data-centre equipment.
// Everything the panels show is real: the two rates, the status of the three nodes, a history of the rates and the share of nodes online.
// Status is never colour alone (dot + symbol + word).

interface Props { hub: TopoLevel; sender: TopoLevel; receiver: TopoLevel; ws?: TopoLevel; hubName: string | null; sendRate: number; recvRate: number; senderPort?: number | null; receiverPort?: number | null }

const A1 = '#38bdf8', A2 = '#ff9d2e'
const SUN = (v: [number, number, number]) => new THREE.Vector3(...v).normalize().toArray() as [number, number, number]
const SKY_DARK: SkyCfg = { top: '#03041a', mid: '#0b0f3a', bot: '#1d1a6a', stars: 0.5, cloud: 0, cloudCol: '#8a6aff', nebula: { a: '#2f6bff', b: '#8a4bff', k: 0.3 } }
const SKY_LIGHT: SkyCfg = { top: '#8cbcf0', mid: '#c5def5', bot: '#e8f1fb', stars: 0, cloud: 0.25, cloudCol: '#ffffff' }

function Env({ on }: { on: boolean }) {
  const { gl, scene } = useThree()
  useEffect(() => {
    if (!on) return
    const pm = new THREE.PMREMGenerator(gl), env = pm.fromScene(new RoomEnvironment(), 0.04).texture
    scene.environment = env; scene.environmentIntensity = 0.9
    return () => { scene.environment = null; env.dispose(); pm.dispose() }
  }, [gl, scene, on])
  return null
}

/** A panel in the scene, like the concept picture: icon, name, sub-line and status (dot + symbol + word + port). */
function Tag({ pos, name, sub, level, port, icon, tone, light, big = false, compact = false }: { pos: [number, number, number]; name: string; sub: string; level?: TopoLevel; port?: number | null; icon: ReactNode; tone: string; light: boolean; big?: boolean; compact?: boolean }) {
  return (
    <Html position={pos} center distanceFactor={big ? 24 : 26} zIndexRange={[20, 0]} style={{ pointerEvents: 'none' }}>
      <div className="flex select-none items-center gap-3 whitespace-nowrap rounded-2xl border-2 px-5 py-3 leading-tight"
        style={{ minWidth: compact ? 250 : big ? 330 : 400, background: light ? 'rgba(255,255,255,.92)' : `linear-gradient(135deg, ${tone}33, rgba(6,14,36,.9) 70%)`, borderColor: tone, boxShadow: light ? `0 3px 16px ${tone}66` : `0 0 22px ${tone}88, inset 0 0 14px ${tone}33`, color: light ? '#0f172a' : '#fff' }}>
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl" style={{ background: `${tone}30`, color: light ? '#0f172a' : tone }}>{icon}</span>
        <span>
          <span className="block text-[24px] font-extrabold tracking-wide">{name}</span>
          <span className="block text-[15px] opacity-85">{sub}</span>
          {level && <span className="mt-0.5 flex items-center gap-1.5 text-[14px] font-semibold"><span aria-hidden className="inline-block h-3 w-3 rounded-full" style={{ background: DOT[level], boxShadow: `0 0 8px ${DOT[level]}` }} />{GLYPH[level]} {WORD[level]}{port ? ` · port ${port}` : ''}</span>}
        </span>
      </div>
    </Html>
  )
}
function StreamTag({ pos, title, sub, rate, tone, light, live, icon }: { pos: [number, number, number]; title: string; sub: string; rate: number; tone: string; light: boolean; live: boolean; icon: ReactNode }) {
  return (
    <Html position={pos} center distanceFactor={24} zIndexRange={[15, 0]} style={{ pointerEvents: 'none' }}>
      <div className="flex select-none items-center gap-3 whitespace-nowrap rounded-2xl border-2 px-4 py-2.5 leading-tight" style={{ background: light ? 'rgba(255,255,255,.93)' : `linear-gradient(135deg, ${tone}55, rgba(8,12,26,.92) 75%)`, borderColor: tone, boxShadow: light ? `0 2px 12px ${tone}66` : `0 0 18px ${tone}88`, color: light ? '#0f172a' : '#fff' }}>
        <span className="grid h-10 w-10 place-items-center rounded-full" style={{ background: tone, color: '#06080f' }}>{icon}</span>
        <span><span className="block text-[22px] font-extrabold">{title}</span><span className="block text-[14px] opacity-85">{sub}</span><span className="block text-[15px] font-bold" style={{ color: light ? '#0f172a' : tone }}>{live ? `${fmt(rate)} msg/s` : '– idle'}</span></span>
      </div>
    </Html>
  )
}

function Station({ props, reduce, light }: { props: Props; reduce: boolean; light: boolean }) {
  const { hub, sender, receiver, hubName, sendRate, recvRate, senderPort, receiverPort } = props
  const tier = useSceneTier()
  const sendOk: TopoLevel = sender === 'ok' && hub === 'ok' ? 'ok' : sender === 'down' || hub === 'down' ? 'down' : sender === 'warn' ? 'warn' : 'idle'
  const recvOk: TopoLevel = receiver === 'ok' && hub === 'ok' ? 'ok' : receiver === 'down' || hub === 'down' ? 'down' : receiver === 'warn' ? 'warn' : 'idle'
  const send = useMemo(() => [[-10, 11.6, 1.5], [-4, 14.4, 3.5], [4, 15.2, 4.5], [12, 15, 3.5], [18, 14.6, 2.2], [21.4, 14, 0.6]].map((p) => new THREE.Vector3(...p)), [])
  const resp = useMemo(() => [[21.4, 7.4, 0.6], [16, 4.4, 2.2], [8, 3.6, 3.8], [0, 4.6, 4.8], [-6, 6.2, 3.4], [-10, 7.2, 1.5]].map((p) => new THREE.Vector3(...p)), [])
  const tone = sender === 'ok' && receiver === 'ok' ? '#22e07a' : NODE_TONE[sender === 'down' || receiver === 'down' ? 'down' : 'warn']
  return (
    <>
      <group position={[-22, 0, 1]}><HoloDisc r={19} tone={A1} light={light} seed={3} reduce={reduce} /></group>
      <group position={[29, 0, 0]}><HoloDisc r={14} tone={A1} light={light} seed={8} reduce={reduce} /></group>
      <GlossFloor light={light} reflect={tier === 'high' && !light} />
      <CircuitDome light={light} />
      <group position={[-34, 0, -6]} scale={0.8}><TowerPC pos={[0, 0, 0]} reduce={reduce} /></group>
      <group position={[-22, 0, -2]} rotation={[0, 0.2, 0]}><Monitor pos={[0, 0, 0]} /><group position={[0, 10.5, 0.4]}><GlassFrame w={26} h={17} tone={A1} /></group></group>
      <group position={[-21, 0, 10]} scale={0.62}><Keyboard pos={[0, 0, 0]} /></group>
      <group position={[29, 0, 0]}>
        <ServerCase level={hub} tone={A1} reduce={reduce} />
        <group position={[0, 1.5, 0]} scale={1.25}><Orbiters y={9} reduce={reduce} tone={A1} /></group>
      </group>
      <Port pos={[22.4, 14, 0.4]} color="#ff9d2e" />
      <Port pos={[22.4, 7.4, 0.4]} color="#3b9bff" />
      {/* statuses of the two sessions of the Web Application, above the monitor */}
      <Tag pos={[-29, 20.6, -1]} name="Sender" sub="Send Order" level={sender} port={senderPort} icon={<Send className="h-6 w-6" />} tone="#ff9d2e" light={light} compact />
      <Tag pos={[-15, 20.6, -1]} name="Receiver" sub="Get Response" level={receiver} port={receiverPort} icon={<ArrowLeft className="h-6 w-6" />} tone="#3b9bff" light={light} compact />
      <Tag pos={[29, 30, 1]} name="Hub Server" sub={hubName ?? 'no active hub'} level={hub} icon={<Database className="h-7 w-7" />} tone={A1} light={light} big />
      <DataRiver points={send} rate={sendRate} level={sendOk} c1={light ? '#e85d04' : '#ff9d2e'} c2={light ? '#ff8a1f' : '#ffe0a8'} reduce={reduce} light={light} />
      <DataRiver points={resp} rate={recvRate} level={recvOk} c1={light ? '#1d4ed8' : '#3b9bff'} c2={light ? '#2f7bff' : '#bfe0ff'} reduce={reduce} light={light} />
      <Arrow pos={[22.4, 14, 0.6]} dir={[1, -0.1, 0]} color="#ff9d2e" reduce={reduce} />
      <Arrow pos={[-10.8, 7.2, 1.6]} dir={[-1, 0.1, 0]} color="#3b9bff" reduce={reduce} />
      <StreamTag pos={[4, 20, 5]} title="Send Order" sub={senderPort ? `TCP port ${senderPort}` : 'to the hub'} rate={sendRate} tone="#ff9d2e" light={light} live={sendOk === 'ok' && sendRate >= 0.5} icon={<Send className="h-5 w-5" />} />
      <StreamTag pos={[4, 0.2, 7]} title="Response" sub={receiverPort ? `TCP port ${receiverPort}` : 'from the hub'} rate={recvRate} tone="#3b9bff" light={light} live={recvOk === 'ok' && recvRate >= 0.5} icon={<ArrowLeft className="h-5 w-5" />} />
      
      <mesh position={[-24, 11, -1.4]} visible={false}><sphereGeometry args={[0.01]} /><meshBasicMaterial color={tone} /></mesh>
      {!light && <>
        <pointLight position={[-24, 14, 16]} color="#8a7bff" intensity={420} distance={60} decay={1.7} />
        <pointLight position={[29, 12, 16]} color="#38bdf8" intensity={420} distance={60} decay={1.7} />
        <pointLight position={[0, 6, 18]} color="#ff9d2e" intensity={220} distance={50} decay={1.7} />
      </>}
    </>
  )
}

function Scene({ props, reduce, light }: { props: Props; reduce: boolean; light: boolean }) {
  const tier = useSceneTier()
  const bg = light ? '#c5def5' : '#070b2c'
  return (
    <LightCtx.Provider value={light}>
      <color attach="background" args={[bg]} />
      <fog attach="fog" args={[light ? '#c5def5' : '#070b2c', 300, 1400]} />
      <Env on={tier !== 'low'} />
      <ambientLight intensity={light ? 1.1 : 0.45} color={light ? '#ffffff' : '#8a8cff'} />
      <hemisphereLight args={[light ? '#ffffff' : '#9a8aff', light ? '#b8c8dc' : '#1a0b3a', light ? 0.9 : 0.7]} />
      <directionalLight position={[30, 50, 40]} intensity={light ? 2.0 : 0.9} color={light ? '#fff4e0' : '#b0a0ff'} />
      <directionalLight position={[-30, 40, 40]} intensity={light ? 0.9 : 0.8} color={light ? '#ffffff' : '#9fc4ff'} />
      <Station props={props} reduce={reduce} light={light} />
      <Particles count={90} box={[100, 24, 50]} vel={[0, 0.3, 0]} size={0.2} color={light ? '#ffffff' : '#ffd0a0'} reduce={reduce} opacity={light ? 0.5 : 0.55} seed={5} at={[0, 10, 0]} />
    </LightCtx.Provider>
  )
}

export function HubSystems3D({ fallback, ...props }: Props & { fallback: ReactNode }) {
  const isDark = useThemeStore((s) => s.isDark)
  const light = !isDark
  const motion = usePersonalize((s) => s.motion)
  const reduce = useThemeStore((s) => s.reduceMotion) || motion === 'off'
  const tier = useTier()
  const A = useAdaptive(tier === 'high' ? 2 : tier === 'mid' ? 1.5 : 1)
  const box = useRef<HTMLDivElement>(null)
  const rig = useRef<{ fit: () => void; touched: boolean } | null>(null)
  const look = useMemo(() => new THREE.Vector3(0, 11, 0), [])
  const run = useRenderGate(box), post = useStaged(250), [shown, setShown] = useState(false)
  const bg = light ? '#c5def5' : '#070b2c'
  useEffect(() => { setShown(false) }, [light])
  const label = `Hub link topology, computer systems. Hub ${props.hub}, sender ${props.sender}, receiver ${props.receiver}. Sending ${Math.round(props.sendRate)} messages per second, receiving ${Math.round(props.recvRate)}.`
    const pcOk = props.sender === 'ok' && props.receiver === 'ok'
  return (
    <div ref={box} className="relative overflow-hidden" style={{ height: 'clamp(360px, calc(100vh - 290px), 680px)', cursor: 'grab', background: bg }} role="group" aria-label={label}>
      <Boundary fallback={fallback}>
        {(
          <Canvas key={light ? 'l' : 'd'} frameloop={!run ? 'never' : reduce ? 'demand' : 'always'} dpr={A.dpr} camera={{ position: [0, 14, 56], fov: 58, near: 0.3, far: 3000 }} gl={{ antialias: true, powerPreference: 'high-performance' }}>
            <Ready after onReady={() => setShown(true)} />
            <TierCtx.Provider value={tier}><Scene props={props} reduce={reduce} light={light} /></TierCtx.Provider>
            {tier !== 'low' && post && !A.lite && !light && (
              <EffectComposer multisampling={tier === 'high' ? 4 : 0} enableNormalPass={false}>
                <Bloom mipmapBlur luminanceThreshold={1} luminanceSmoothing={0.2} intensity={1.25} radius={0.8} />
                <Vignette eskil={false} offset={0.3} darkness={0.5} />
              </EffectComposer>
            )}
            <OrbitControls makeDefault enableDamping dampingFactor={0.07} enablePan={false} rotateSpeed={0.7} zoomSpeed={0.8} minDistance={8} maxDistance={150} maxPolarAngle={Math.PI * 0.985} minPolarAngle={Math.PI * 0.015}
              target={[0, 11, 0]} onStart={() => { A.onStart(); if (rig.current) rig.current.touched = true }} onEnd={A.onEnd} />
            <PerformanceMonitor ms={300} iterations={8} bounds={() => [26, 58]} flipflops={1} onFallback={A.decline} />
            <Rig api={rig} camY={13} look={look} halfW={42} halfH={29} />
            <SnapShooter look="systems" light={light} ready={shown} />
          </Canvas>
        )}
      </Boundary>
      <Reveal on={shown}><ScenePoster look="systems" /></Reveal>
      <TopChip props={props} light={light} />
      <div className="absolute end-2 top-2 flex items-center gap-3">
        <button type="button" onClick={() => rig.current?.fit()} className="inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-[11px] font-semibold" style={chrome(light)}>
          <RotateCcw className="h-3 w-3" aria-hidden /> Reset view
        </button>
      </div>
      <Hud props={props} light={light} />
    </div>
  )
}

