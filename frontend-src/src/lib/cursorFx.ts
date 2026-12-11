// What each picture pointer does when you click (and, for the cigarette, while you move). The drawing code is in components/personalize/ClickFxLayer.tsx.
export type FxName =
  | 'ring' | 'ping' | 'glints' | 'sparkle' | 'hearts' | 'smile' | 'paws' | 'confetti' | 'rain' | 'needles' | 'bolt' | 'boom' | 'bubbles' | 'snow'
  | 'fire' | 'puff' | 'splat' | 'slash' | 'rays' | 'stars' | 'coins' | 'ghost' | 'quack' | 'meow' | 'beep' | 'woof' | 'beam' | 'scribble' | 'flare' | 'crumbs' | 'blink'

export const CURSOR_FX: Record<string, FxName> = {
  'p-arrow': 'ring', 'p-night': 'ping', 'p-hand': 'ring', 'p-pencil': 'scribble', 'p-loupe': 'glints', 'p-ring': 'ping',
  'c-paw': 'paws', 'c-bunny': 'smile', 'c-bear': 'hearts', 'c-wand': 'sparkle', 'c-cloud': 'rain', 'c-icecream': 'confetti',
  'f-pizza': 'crumbs', 'f-duck': 'quack', 'f-cactus': 'needles', 'f-cupcake': 'confetti', 'f-rocket2': 'woof',
  'fun-ufo': 'beam', 'fun-ghost': 'ghost', 'fun-cat': 'meow', 'fun-bolt': 'bolt', 'fun-heart': 'hearts', 'fun-smile': 'smile', 'fun-eye': 'blink',
  'fun-bug': 'crumbs', 'fun-moon': 'stars', 'fun-donut': 'confetti', 'fun-bomb': 'boom', 'fun-clover': 'sparkle', 'fun-fish': 'bubbles',
  'fun-rocket': 'fire', 'fun-sun': 'rays', 'cool-sparkle': 'sparkle',
  'x-cig': 'puff', 'x-lighter': 'fire', 'x-candle': 'flare', 'x-gem': 'glints', 'x-crown': 'coins', 'x-shuriken': 'slash', 'x-skull': 'ghost',
  'x-robot': 'beep', 'x-potion': 'bubbles', 'x-crystal': 'stars', 'x-snow': 'snow', 'x-flame': 'fire', 'x-saturn': 'ping', 'x-brush': 'splat',
  'x-sword': 'slash', 'x-alien': 'beam',
}
/** Pointers that keep producing something while you move the mouse. */
export const AMBIENT_FX: Record<string, FxName> = { 'x-cig': 'puff' }
