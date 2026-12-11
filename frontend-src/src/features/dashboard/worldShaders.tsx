import { useEffect, useMemo, useRef } from 'react'
import { useFrame } from '@react-three/fiber'
import * as THREE from 'three'

// Shader pieces for the hub worlds: the sky dome (gradient, sun, stars, clouds, aurora, nebula), liquids (lava, water, toxic, ice, seen from
// below), terrain add-ons (glowing cracks, underwater caustics) and light shafts. Plain GLSL, no extra dependencies.

const NOISE = /* glsl */ `
float h31(vec3 p){ p = fract(p*0.3183099+.1); p *= 17.0; return fract(p.x*p.y*p.z*(p.x+p.y+p.z)); }
float n3(vec3 x){ vec3 i=floor(x), f=fract(x); f=f*f*(3.0-2.0*f);
  return mix(mix(mix(h31(i),h31(i+vec3(1,0,0)),f.x), mix(h31(i+vec3(0,1,0)),h31(i+vec3(1,1,0)),f.x),f.y),
             mix(mix(h31(i+vec3(0,0,1)),h31(i+vec3(1,0,1)),f.x), mix(h31(i+vec3(0,1,1)),h31(i+vec3(1,1,1)),f.x),f.y),f.z); }
float f3(vec3 p){ float v=0.0, a=0.5; for(int i=0;i<5;i++){ v+=a*n3(p); p=p*2.02+vec3(13.1,7.7,3.3); a*=0.5; } return v; }
float n2(vec2 p){ return n3(vec3(p,1.7)); }
float f2(vec2 p){ return f3(vec3(p,2.3)); }
`

export interface SkyCfg {
  top: string; mid: string; bot: string
  sun?: { dir: [number, number, number]; color: string; size: number; glow: number }
  stars: number; cloud: number; cloudCol: string
  aurora?: { a: string; b: string; k: number }
  nebula?: { a: string; b: string; k: number }
  /** Photographic HDRI sky (CC0, public/worlds/tex): the part above the horizon, rotated by `yaw` turns, tinted, then faded into the fog below the horizon. */
  hdr?: { url: string; yaw: number; k: number; tint: [number, number, number]; fade?: number }
}

// one HDRI is fetched once and shared by the dome, the reflections and every re-render
const hdrCache = new Map<string, Promise<THREE.DataTexture>>()
export function loadHdr(url: string) {
  let p = hdrCache.get(url)
  if (!p) {
    p = import('three/examples/jsm/loaders/RGBELoader.js').then(({ RGBELoader }) => new RGBELoader().loadAsync(`${import.meta.env.BASE_URL}worlds/tex/${url}`)).then((t) => {
      t.wrapS = THREE.RepeatWrapping; t.wrapT = THREE.ClampToEdgeWrapping; t.minFilter = THREE.LinearFilter; t.magFilter = THREE.LinearFilter; t.generateMipmaps = false; t.flipY = false; return t
    })
    hdrCache.set(url, p)
  }
  return p
}

export function makeSkyMaterial(cfg: SkyCfg) {
  {
    const sd = cfg.sun ? new THREE.Vector3(...cfg.sun.dir).normalize() : new THREE.Vector3(0, 1, 0)
    return new THREE.ShaderMaterial({
      side: THREE.BackSide, depthWrite: false, fog: false, toneMapped: false,
      uniforms: {
        hdr: { value: null as THREE.Texture | null }, hasHdr: { value: 0 }, hdrYaw: { value: cfg.hdr?.yaw ?? 0 }, hdrK: { value: cfg.hdr?.k ?? 1 }, hdrTint: { value: new THREE.Vector3(...(cfg.hdr?.tint ?? [1, 1, 1])) }, hdrFade: { value: cfg.hdr?.fade ?? 0.18 },
        top: { value: new THREE.Color(cfg.top) }, mid: { value: new THREE.Color(cfg.mid) }, bot: { value: new THREE.Color(cfg.bot) },
        sunDir: { value: sd }, sunCol: { value: new THREE.Color(cfg.sun?.color ?? '#ffffff') }, sunSize: { value: cfg.sun?.size ?? 0 }, sunGlow: { value: cfg.sun?.glow ?? 8 }, hasSun: { value: cfg.sun ? 1 : 0 },
        stars: { value: cfg.stars }, cloud: { value: cfg.cloud }, cloudCol: { value: new THREE.Color(cfg.cloudCol) },
        aur: { value: cfg.aurora?.k ?? 0 }, aurA: { value: new THREE.Color(cfg.aurora?.a ?? '#00ff99') }, aurB: { value: new THREE.Color(cfg.aurora?.b ?? '#8844ff') },
        neb: { value: cfg.nebula?.k ?? 0 }, nebA: { value: new THREE.Color(cfg.nebula?.a ?? '#6020a0') }, nebB: { value: new THREE.Color(cfg.nebula?.b ?? '#e04080') },
        time: { value: 0 },
      },
      vertexShader: 'varying vec3 vDir; void main(){ vDir = position; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.0); }',
      fragmentShader: /* glsl */ `
        varying vec3 vDir;
        uniform vec3 top, mid, bot, sunDir, sunCol, cloudCol, aurA, aurB, nebA, nebB;
        uniform float sunSize, sunGlow, hasSun, stars, cloud, aur, neb, time, hasHdr, hdrYaw, hdrK, hdrFade; uniform vec3 hdrTint; uniform sampler2D hdr;
        ${NOISE}
        void main(){
          vec3 d = normalize(vDir); float h = d.y;
          vec3 col = mix(mid, top, smoothstep(0.02, 0.75, h));
          col = mix(col, bot, smoothstep(0.04, -0.28, h));
          if (hasHdr > 0.5) {
            float u = atan(d.z, d.x) / 6.2831853 + 0.5 + hdrYaw;
            float v = (asin(clamp(d.y, -1.0, 1.0)) + 0.1885) / 1.7593;
            vec3 hc = texture2D(hdr, vec2(u, clamp(v, 0.0, 1.0))).rgb * hdrTint * hdrK;
            hc = hc / (1.0 + hc * 0.28) * 1.28;                       // soft shoulder so the sun and bright clouds do not clip
            col = mix(mix(bot, mid, 0.5), hc, smoothstep(0.0, hdrFade, h));
          }
          float sunl = 0.0;
          if (hasSun > 0.5) {
            float c = max(dot(d, sunDir), 0.0);
            sunl = c;
            col += sunCol * (pow(c, sunGlow) * 0.55 + pow(c, sunGlow*6.0) * 0.8);
            float disc = smoothstep(cos(sunSize), cos(sunSize*0.82), dot(d, sunDir));
            col = mix(col, sunCol*4.0, disc);
          }
          float up = smoothstep(-0.02, 0.25, h);
          if (neb > 0.0) {
            float a = f3(d*2.6 + vec3(0.0, time*0.004, 0.0)), b = f3(d*5.5 + 9.0), band = exp(-pow(d.y*2.6 + 0.35*sin(d.x*3.0), 2.0)*0.9);
            vec3 nc = mix(nebA, nebB, f3(d*3.1+4.0));
            col += nc * (pow(a, 2.4) * 2.6 + pow(b, 3.0) * 1.1) * neb * (0.45 + band);
          }
          if (stars > 0.0) {
            vec3 p = d*220.0; vec3 id = floor(p); vec3 fr = fract(p) - 0.5; float r = h31(id);
            float tw = 0.75 + 0.25*sin(time*2.0 + r*60.0);
            float s = step(0.986, r) * smoothstep(0.42, 0.0, length(fr)) * tw;
            vec3 p2 = d*90.0; vec3 id2 = floor(p2); vec3 fr2 = fract(p2) - 0.5; float r2 = h31(id2 + 3.0);
            s += step(0.992, r2) * smoothstep(0.5, 0.0, length(fr2)) * 1.6;
            col += vec3(0.85, 0.9, 1.0) * s * stars * smoothstep(-0.04, 0.2, h);
          }
          if (cloud > 0.0 && h > 0.0) {
            vec2 q = d.xz / (h + 0.22) * 1.25 + vec2(time*0.004, 0.0);
            float c = f2(q*1.2) * 0.75 + f2(q*3.1) * 0.25;
            float m = smoothstep(1.0 - cloud, 1.0 - cloud + 0.28, c) * smoothstep(0.0, 0.16, h);
            float lit = 0.55 + 0.7 * pow(sunl, 3.0) + 0.2 * f2(q*6.0);
            col = mix(col, cloudCol * lit, m * 0.92);
          }
          if (aur > 0.0 && h > 0.04) {
            vec2 q = d.xz / (h + 0.35) * 1.6;
            float w = f2(q*0.9 + time*0.02) * 6.0;
            float rib = pow(1.0 - abs(sin(q.x*2.1 + w)), 5.0);
            float rib2 = pow(1.0 - abs(sin(q.y*1.6 - w*0.7 + 2.0)), 6.0);
            float m = (rib * 0.9 + rib2 * 0.6) * smoothstep(0.04, 0.3, h) * smoothstep(1.0, 0.5, h) * (0.6 + 0.8 * f2(q*2.0 + time*0.05));
            col += mix(aurA, aurB, smoothstep(0.1, 0.7, h + 0.3*f2(q))) * m * aur * 2.4;
          }
          gl_FragColor = vec4(col, 1.0);
        }`,
    })
  }
}

export function SkyDome({ cfg, reduce }: { cfg: SkyCfg; reduce: boolean }) {
  const ref = useRef<THREE.Mesh>(null)
  const mat = useMemo(() => makeSkyMaterial(cfg), [cfg])
  useEffect(() => {
    let on = true
    if (cfg.hdr) void loadHdr(cfg.hdr.url).then((t) => { if (on) { mat.uniforms.hdr.value = t; mat.uniforms.hasHdr.value = 1 } }).catch(() => undefined)
    return () => { on = false }
  }, [cfg, mat])
  useEffect(() => () => mat.dispose(), [mat])
  useFrame(({ camera, clock }) => { if (ref.current) ref.current.position.copy(camera.position); if (!reduce) mat.uniforms.time.value = clock.elapsedTime })
  return <mesh ref={ref} material={mat} renderOrder={-100} frustumCulled={false}><sphereGeometry args={[1400, 48, 32]} /></mesh>
}

// ------------------------------------------------------------------------------------------------ liquids
export type LiquidKind = 'lava' | 'toxic' | 'water' | 'ice' | 'under'
export interface LiquidCfg { kind: LiquidKind; y: number; a: string; b: string; sky: string; sun: [number, number, number]; opacity?: number; size?: number; hdr?: boolean }

export function Liquid({ cfg, reduce }: { cfg: LiquidCfg; reduce: boolean }) {
  const mat = useMemo(() => {
    const kind = { lava: 0, toxic: 1, water: 2, ice: 3, under: 4 }[cfg.kind]
    return new THREE.ShaderMaterial({
      transparent: (cfg.opacity ?? 1) < 1, fog: false, toneMapped: cfg.kind === 'lava' || cfg.kind === 'toxic' ? false : true, side: THREE.DoubleSide,
      uniforms: { time: { value: 0 }, a: { value: new THREE.Color(cfg.a) }, b: { value: new THREE.Color(cfg.b) }, sky: { value: new THREE.Color(cfg.sky) }, sunDir: { value: new THREE.Vector3(...cfg.sun).normalize() }, kind: { value: kind }, op: { value: cfg.opacity ?? 1 },
        fogC: { value: new THREE.Color(cfg.sky) }, fogD: { value: 0.0034 } },
      vertexShader: 'varying vec3 vW; void main(){ vec4 w = modelMatrix*vec4(position,1.0); vW = w.xyz; gl_Position = projectionMatrix*viewMatrix*w; }',
      fragmentShader: /* glsl */ `
        varying vec3 vW; uniform float time, kind, op, fogD; uniform vec3 a, b, sky, sunDir, fogC;
        ${NOISE}
        void main(){
          vec2 p = vW.xz; vec3 V = normalize(cameraPosition - vW); vec3 col; float al = op;
          if (kind < 0.5) {                                   // lava: dark crust drifting over bright molten rock
            vec2 q = p*0.045; vec2 w = vec2(f2(q + time*0.03), f2(q + 5.0 - time*0.025));
            float n = f2(q*1.5 + w*1.6 + time*0.02), m = f2(q*4.0 - w*2.0 + time*0.05);
            float crust = smoothstep(0.44, 0.60, n + 0.2*m);
            float hot = smoothstep(0.62, 0.34, n + 0.25*m);
            vec3 mol = mix(a, b, hot) * (2.0 + 2.2*hot);
            col = mix(mol, vec3(0.045, 0.02, 0.018) + a*0.06*m, crust);
          } else if (kind < 1.5) {                            // toxic pool: murky green with glowing bubbles
            vec3 N = normalize(vec3((f2(p*0.22 + time*0.08) - 0.5)*0.5, 1.0, (f2(p*0.22 - time*0.07 + 4.0) - 0.5)*0.5));
            float fr = pow(1.0 - max(dot(N, V), 0.0), 3.0);
            col = mix(a, b, f2(p*0.05 + time*0.02)) * 0.8;
            float bub = smoothstep(0.7, 0.86, f2(p*0.35 + time*0.06)); col += b * bub * 2.2;
            col = mix(col, sky, fr*0.4); col += pow(max(dot(reflect(-V, N), sunDir), 0.0), 60.0) * 0.8;
          } else if (kind < 3.5) {                            // water / ice: ripples, fresnel sky reflection, sun glitter
            float sc = kind < 2.5 ? 0.18 : 0.05, sp = kind < 2.5 ? 0.12 : 0.0;
            vec3 N = normalize(vec3((f2(p*sc + time*sp) - 0.5)*0.9 + (f2(p*sc*3.0 - time*sp*1.6) - 0.5)*0.35, 1.0, (f2(p*sc + 7.0 - time*sp) - 0.5)*0.9 + (f2(p*sc*3.0 + 3.0 + time*sp*1.3) - 0.5)*0.35));
            float fr = 0.04 + 0.96*pow(1.0 - max(dot(N, V), 0.0), 5.0);
            vec3 R = reflect(-V, N);
            col = mix(a, b, 0.25 + 0.4*f2(p*0.03)) ;
            col = mix(col, sky*1.1, clamp(fr + 0.1, 0.0, 1.0));
            col += vec3(1.0, 0.95, 0.85) * pow(max(dot(R, sunDir), 0.0), kind < 2.5 ? 220.0 : 90.0) * 2.2;
            if (kind > 2.5) col += 0.12 * smoothstep(0.62, 0.9, f2(p*0.4));
          } else {                                            // the surface seen from below: bright, wobbling, with caustic light
            vec2 w = vec2(f2(p*0.06 + time*0.05), f2(p*0.06 + 3.0 - time*0.04));
            float c = pow(1.0 - abs(2.0*f2(p*0.12 + w*2.0 + time*0.08) - 1.0), 6.0);
            col = mix(a, b, 0.5 + 0.5*f2(p*0.02)) * 1.1 + b * c * 0.9;
          }
          float dist = length(cameraPosition - vW); float f = 1.0 - exp(-fogD*fogD*dist*dist);
          col = mix(col, fogC, f * (kind < 0.5 ? 0.35 : 0.8));
          gl_FragColor = vec4(col, al);
          #include <colorspace_fragment>
        }`,
    })
  }, [cfg])
  useEffect(() => () => mat.dispose(), [mat])
  useFrame(({ clock }) => { if (!reduce) mat.uniforms.time.value = clock.elapsedTime })
  const sz = cfg.size ?? 1500
  return <mesh material={mat} position={[0, cfg.y, 0]} rotation={[-Math.PI / 2, 0, 0]} renderOrder={cfg.kind === 'under' ? 5 : 0}><planeGeometry args={[sz, sz, 1, 1]} /></mesh>
}

// ------------------------------------------------------------------------------------------------ terrain material add-ons
export interface TerrainFx { glowCol?: string; glowK?: number; caustic?: string; causticK?: number }
/** Photographic PBR sets (CC0, public/worlds/tex/<name>_{a,n,r}.jpg): `ground` on flat land (top projection), `rock` on steep faces (triplanar). */
export interface TerrainTex { ground: string; rock: string; sG: number; sK: number; nS: number; rough: number }

const texCache = new Map<string, Promise<THREE.Texture>>()
function loadTex(file: string, srgb: boolean) {
  let p = texCache.get(file)
  if (!p) {
    p = new THREE.TextureLoader().loadAsync(`${import.meta.env.BASE_URL}worlds/tex/${file}`).then((t) => { t.wrapS = t.wrapT = THREE.RepeatWrapping; t.anisotropy = 8; t.colorSpace = srgb ? THREE.SRGBColorSpace : THREE.NoColorSpace; return t })
    texCache.set(file, p)
  }
  return p
}

/** Adds glowing cracks (lava), underwater caustics and photographic triplanar PBR texturing to a standard material. */
export function patchTerrain(m: THREE.MeshStandardMaterial, fx: TerrainFx, uTime: { value: number }, tx?: TerrainTex) {
  const U = { on: { value: 0 }, gA: { value: null as THREE.Texture | null }, gN: { value: null as THREE.Texture | null }, gR: { value: null as THREE.Texture | null }, kA: { value: null as THREE.Texture | null }, kN: { value: null as THREE.Texture | null }, kR: { value: null as THREE.Texture | null } }
  if (tx) void Promise.all([loadTex(`${tx.ground}_a.jpg`, true), loadTex(`${tx.ground}_n.jpg`, false), loadTex(`${tx.ground}_r.jpg`, false), loadTex(`${tx.rock}_a.jpg`, true), loadTex(`${tx.rock}_n.jpg`, false), loadTex(`${tx.rock}_r.jpg`, false)])
    .then(([gA, gN, gR, kA, kN, kR]) => { U.gA.value = gA; U.gN.value = gN; U.gR.value = gR; U.kA.value = kA; U.kN.value = kN; U.kR.value = kR; U.on.value = 1 }).catch(() => undefined)
  m.onBeforeCompile = (sh) => {
    sh.uniforms.uTime = uTime; sh.uniforms.gCol = { value: new THREE.Color(fx.glowCol ?? '#ff6a10') }; sh.uniforms.gK = { value: fx.glowK ?? 0 }
    sh.uniforms.cCol = { value: new THREE.Color(fx.caustic ?? '#bff') }; sh.uniforms.cK = { value: fx.causticK ?? 0 }
    Object.assign(sh.uniforms, { tOn: U.on, tGA: U.gA, tGN: U.gN, tGR: U.gR, tKA: U.kA, tKN: U.kN, tKR: U.kR, sG: { value: tx?.sG ?? 9 }, sK: { value: tx?.sK ?? 12 }, nS: { value: tx?.nS ?? 1 }, rK: { value: tx?.rough ?? 1 } })
    sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nattribute float glow; varying float vGlow; varying vec3 vWp; varying vec3 vWn;')
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvGlow = glow; vWp = (modelMatrix*vec4(position,1.0)).xyz; vWn = normalize(mat3(modelMatrix)*normal);')
    const TRI = tx ? `
      vec3 wn = normalize(vWn); float rockM = smoothstep(0.84, 0.68, wn.y);
      vec3 bw = pow(abs(wn), vec3(4.0)); bw /= (bw.x + bw.y + bw.z);
      vec2 uvG = vWp.xz / sG, uvX = vWp.zy / sK, uvY = vWp.xz / sK, uvZ = vWp.xy / sK;` : ''
    sh.fragmentShader = sh.fragmentShader.replace('#include <common>', `#include <common>\nvarying float vGlow; varying vec3 vWp; varying vec3 vWn; uniform float uTime, gK, cK, tOn, sG, sK, nS, rK; uniform vec3 gCol, cCol; uniform sampler2D tGA, tGN, tGR, tKA, tKN, tKR;\n${NOISE}`)
      .replace('#include <map_fragment>', tx ? `#include <map_fragment>
        ${TRI}
        if (tOn > 0.5) {
          vec3 gA = texture2D(tGA, uvG).rgb; vec3 kA = texture2D(tKA, uvX).rgb*bw.x + texture2D(tKA, uvY).rgb*bw.y + texture2D(tKA, uvZ).rgb*bw.z;
          diffuseColor.rgb *= mix(gA, kA, rockM) * 1.39;
        }` : '#include <map_fragment>')
      .replace('#include <roughnessmap_fragment>', tx ? `#include <roughnessmap_fragment>
        if (tOn > 0.5) {
          float gR = texture2D(tGR, uvG).r; float kR = texture2D(tKR, uvX).r*bw.x + texture2D(tKR, uvY).r*bw.y + texture2D(tKR, uvZ).r*bw.z;
          roughnessFactor = clamp(mix(gR, kR, rockM) * rK, 0.04, 1.0);
        }` : '#include <roughnessmap_fragment>')
      .replace('#include <normal_fragment_maps>', tx ? `#include <normal_fragment_maps>
        if (tOn > 0.5) {
          vec3 tY = texture2D(tGN, uvG).xyz*2.0 - 1.0; tY.xy *= nS; vec3 nG = vec3(tY.x + wn.x, wn.y, tY.y + wn.z);
          vec3 tX = texture2D(tKN, uvX).xyz*2.0 - 1.0; tX.xy *= nS; vec3 tYk = texture2D(tKN, uvY).xyz*2.0 - 1.0; tYk.xy *= nS; vec3 tZ = texture2D(tKN, uvZ).xyz*2.0 - 1.0; tZ.xy *= nS;
          vec3 nX = vec3(wn.x, tX.y + wn.y, tX.x + wn.z); vec3 nY = vec3(tYk.x + wn.x, wn.y, tYk.y + wn.z); vec3 nZ = vec3(tZ.x + wn.x, tZ.y + wn.y, wn.z);
          vec3 nK = normalize(nX*bw.x + nY*bw.y + nZ*bw.z);
          normal = normalize((viewMatrix * vec4(normalize(mix(normalize(nG), nK, rockM)), 0.0)).xyz);
        }` : '#include <normal_fragment_maps>')
      .replace('#include <emissivemap_fragment>', `#include <emissivemap_fragment>
        if (gK > 0.0) { float fl = 0.65 + 0.7*f2(vWp.xz*0.07 + uTime*0.35); totalEmissiveRadiance += gCol * vGlow * gK * fl * smoothstep(0.35, 0.8, f2(vWp.xz*0.4) + vGlow*0.5); }
        if (cK > 0.0) { vec2 q = vWp.xz*0.11; float c = pow(1.0 - abs(2.0*f2(q + vec2(uTime*0.1, uTime*0.07)) - 1.0), 7.0) + pow(1.0 - abs(2.0*f2(q*1.7 - uTime*0.09) - 1.0), 7.0); totalEmissiveRadiance += cCol * c * cK; }`)
  }
  m.customProgramCacheKey = () => `tf${fx.glowK ?? 0}-${fx.causticK ?? 0}-${tx ? 1 : 0}`
}

// ------------------------------------------------------------------------------------------------ light shafts
/** Slanted, softly pulsing god rays (additive). */
export function GodRays({ color, count = 9, origin = [0, 60, 0], spread = 70, len = 90, width = 9, k = 0.22, reduce, tilt = [0.25, 0.1], seed = 1 }:
  { color: string; count?: number; origin?: [number, number, number]; spread?: number; len?: number; width?: number; k?: number; reduce: boolean; tilt?: [number, number]; seed?: number }) {
  const items = useMemo(() => { let s = seed * 9301 + 49297; const r = () => { s = (s * 9301 + 49297) % 233280; return s / 233280 }; return Array.from({ length: count }, () => ({ x: (r() - 0.5) * spread * 2, z: (r() - 0.5) * spread * 2, w: width * (0.6 + r() * 0.9), ph: r() * 6.28, sp: 0.2 + r() * 0.4 })) }, [count, spread, width, seed])
  const mats = useRef<THREE.ShaderMaterial[]>([])
  const mk = useMemo(() => () => new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide, toneMapped: false, fog: false,
    uniforms: { c: { value: new THREE.Color(color) }, k: { value: k } },
    vertexShader: 'varying vec2 vU; void main(){ vU = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.0); }',
    fragmentShader: 'varying vec2 vU; uniform vec3 c; uniform float k; void main(){ float e = smoothstep(0.0,0.5,vU.x)*smoothstep(1.0,0.5,vU.x); float v = pow(e,1.6)*smoothstep(0.0,0.25,vU.y)*smoothstep(1.0,0.05,vU.y); gl_FragColor = vec4(c*v*k, v*k); }' }), [color, k])
  useFrame(({ clock }) => { if (reduce) return; mats.current.forEach((m, i) => { if (m) m.uniforms.k.value = k * (0.55 + 0.45 * Math.sin(clock.elapsedTime * items[i].sp + items[i].ph)) }) })
  return (
    <group position={origin} rotation={[tilt[0], 0, tilt[1]]}>
      {items.map((it, i) => (
        <mesh key={i} position={[it.x, -len / 2, it.z]} rotation={[0, it.ph, 0]}>
          <planeGeometry args={[it.w, len]} />
          <primitive object={(mats.current[i] = mk())} attach="material" />
        </mesh>
      ))}
    </group>
  )
}
