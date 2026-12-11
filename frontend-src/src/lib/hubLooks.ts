// The nine looks of the dashboard hub-link element. Chosen in Personalise (not on the dashboard); kept per user by the personalize store.
// This file is deliberately tiny and has no 3D imports, so the Personalise panel can list the looks without loading three.js.
export type VisualId = 'systems' | 'cosmos' | 'frozen' | 'lava' | 'magic' | 'poison' | 'forest' | 'desert' | 'sea'
// The code of every look is kept; only the ones in ENABLED are offered. To bring a scene back, add its id to ENABLED (a user's saved choice of a disabled look falls back to 'systems').
export const ENABLED: VisualId[] = ['systems', 'cosmos']
export const ALL_VISUALS: { id: VisualId; label: string; hint: string }[] = [
  { id: 'systems', label: 'Systems', hint: 'Default. A 3D data-centre hall: the hub, sender and receiver are simple server racks; server rows, cooling, power, storage, network core and a monitoring wall around you (dark and light)' },
  { id: 'cosmos', label: 'Asteroids', hint: 'Hub planet in the centre orbit, sender and receiver on an outer orbit, many kinds of far stars, an occasional spaceship' },
  { id: 'frozen', label: 'Frozen', hint: 'Ice night: crystal sender, frost castle hub, aurora, snowy mountains, wind, sleet' },
  { id: 'lava', label: 'Lava', hint: 'Volcano sender, obsidian fortress hub, lava lake, erupting volcanoes, embers' },
  { id: 'magic', label: 'Magic', hint: 'Rune-crystal sender, ringed-planet hub, orbs, magic rays, soul-arrows, a black hole' },
  { id: 'poison', label: 'Poison', hint: 'Poison and spooky: caged toxic orb, gothic hub, green fog, bats, ghosts, rare lightning' },
  { id: 'forest', label: 'Forest', hint: 'Tree-core sender, great-tree hub, treehouse receiver, waterfalls, rain that comes and goes, a sea in the mist' },
  { id: 'desert', label: 'Desert', hint: 'Sunset dunes and mesas, dish sender, domed hub, sand wind, and sometimes a camel caravan' },
  { id: 'sea', label: 'Sea', hint: 'Underwater: submarine sender, saucer hub, light rays, fish, bubbles and a whale' },
]
export const VISUALS = ALL_VISUALS.filter((x) => ENABLED.includes(x.id))
export const isVisualId = (v: unknown): v is VisualId => VISUALS.some((x) => x.id === v)
