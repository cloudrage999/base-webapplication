import { useEffect, useMemo } from 'react'
import { useFrame } from '@react-three/fiber'
import * as THREE from 'three'
import type { TopoLevel } from './HubTopology'

// The data pipeline between two stations: a long glowing tube with chevrons that run in the direction of the flow. Their speed follows the real
// message rate (slow dots at a trickle, fast streaks at thousands per second); a dead or idle link is dim and still, so "is data moving?" can
// be read from the picture at a glance. The status colour is never the only signal: a link that is down is also static and dashed.

export function DataPipe({ points, rate, level, c1, c2, reduce, radius = 0.34 }: { points: THREE.Vector3[]; rate: number; level: TopoLevel; c1: string; c2: string; reduce: boolean; radius?: number }) {
  const curve = useMemo(() => new THREE.CatmullRomCurve3(points, false, 'catmullrom', 0.5), [points])
  const tube = useMemo(() => new THREE.TubeGeometry(curve, 220, radius, 14, false), [curve, radius])
  const glow = useMemo(() => new THREE.TubeGeometry(curve, 120, radius * 2.8, 10, false), [curve, radius])
  const len = useMemo(() => curve.getLength(), [curve])
  const mat = useMemo(() => new THREE.ShaderMaterial({
    toneMapped: false, transparent: false,
    uniforms: { t: { value: 0 }, sp: { value: 1 }, a: { value: new THREE.Color(c1) }, b: { value: new THREE.Color(c2) }, L: { value: len }, on: { value: 1 }, dash: { value: 0 } },
    vertexShader: 'varying vec2 vU; void main(){ vU = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.0); }',
    fragmentShader: /* glsl */ `
      varying vec2 vU; uniform float t, sp, L, on, dash; uniform vec3 a, b;
      void main(){
        float ph = vU.x * L * 0.16 - t * sp + abs(vU.y - 0.5) * 1.6;
        float chev = pow(max(0.0, sin(ph * 6.2831853)), 5.0);
        float thin = 0.55 + 0.45 * sin(vU.x * L * 0.6 - t * sp * 3.1);
        vec3 base = mix(a, b, vU.x) * (0.45 + 0.25 * thin);
        vec3 col = base + mix(a, b, chev) * chev * 3.2;
        float d = step(0.5, fract(vU.x * L * 0.35)); col = mix(col, col * mix(1.0, d, dash), dash);       // a link that is down is dashed
        float edge = smoothstep(0.0, 0.18, abs(vU.y - 0.5) * 2.0);                                         // brighter rim = a clear border
        col += mix(a, b, 0.5) * edge * 0.5;
        gl_FragColor = vec4(col * on, 1.0);
      }`,
  }), [c1, c2, len])
  const gmat = useMemo(() => new THREE.ShaderMaterial({
    toneMapped: false, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.BackSide,
    uniforms: { a: { value: new THREE.Color(c1) }, b: { value: new THREE.Color(c2) }, k: { value: 0.22 } },
    vertexShader: 'varying vec2 vU; void main(){ vU = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.0); }',
    fragmentShader: 'varying vec2 vU; uniform vec3 a, b; uniform float k; void main(){ gl_FragColor = vec4(mix(a, b, vU.x) * k, k); }',
  }), [c1, c2])
  useEffect(() => () => { tube.dispose(); glow.dispose(); mat.dispose(); gmat.dispose() }, [tube, glow, mat, gmat])
  useFrame(({ clock }, dt) => {
    const live = level === 'ok' && rate >= 0.5
    const target = live ? 0.35 + Math.min(1, Math.log10(rate + 1) / 4) * 2.4 : 0
    mat.uniforms.sp.value += (target - mat.uniforms.sp.value) * Math.min(1, dt * 3)
    if (!reduce) mat.uniforms.t.value += dt
    mat.uniforms.on.value = level === 'idle' ? 0.35 : level === 'down' ? 0.5 : level === 'warn' ? 0.8 : 1
    mat.uniforms.dash.value = level === 'down' ? 1 : 0
    gmat.uniforms.k.value = live ? 0.2 + 0.05 * Math.sin(clock.elapsedTime * 3) : level === 'warn' ? 0.1 : 0.04
  })
  return <group><mesh geometry={tube} material={mat} /><mesh geometry={glow} material={gmat} /></group>
}

/** A wavy path from one station to another: leaves sideways, rises and sinks like the ribbon in the concept picture. */
export function wavePath(from: THREE.Vector3, to: THREE.Vector3, amp = 2.2, waves = 2.5, n = 14): THREE.Vector3[] {
  const out: THREE.Vector3[] = []
  for (let i = 0; i <= n; i++) {
    const u = i / n, e = Math.sin(u * Math.PI)
    out.push(new THREE.Vector3(from.x + (to.x - from.x) * u, from.y + (to.y - from.y) * u + Math.sin(u * Math.PI * 2 * waves) * amp * e + e * 1.2, from.z + (to.z - from.z) * u + Math.cos(u * Math.PI * waves) * amp * 0.9 * e))
  }
  return out
}
