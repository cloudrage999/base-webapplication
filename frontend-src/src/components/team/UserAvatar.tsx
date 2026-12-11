import { useEffect, useState } from 'react'
import { BASE_URL } from '@/lib/config'
import { useAuthStore } from '@/store/auth'

// One avatar for the whole app (top bar, profile, chat). A picture is fetched with the user's token (an <img src> cannot send the
// Authorization header), turned into an object URL and cached per user + version, so a list of messages from the same person
// downloads the picture once. No picture -> the chosen emoji on the chosen colour -> the first letters of the name.
const cache = new Map<string, Promise<string | null>>()

function load(uid: number, ver: number): Promise<string | null> {
  const key = `${uid}:${ver}`
  let p = cache.get(key)
  if (!p) {
    p = fetch(`${BASE_URL}/api/workspace/profiles/${uid}/avatar?v=${ver}`, { headers: { Authorization: `Bearer ${useAuthStore.getState().authToken}` } })
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => (b ? URL.createObjectURL(b) : null))
      .catch(() => null)
    cache.set(key, p)
    if (cache.size > 200) cache.delete(cache.keys().next().value as string)
  }
  return p
}

export function UserAvatar({ uid, name, emoji, color, ver = 0, size = 28, className = '' }: { uid?: number; name: string; emoji?: string; color?: string; ver?: number; size?: number; className?: string }) {
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    let gone = false
    setSrc(null)
    if (uid && ver > 0) void load(uid, ver).then((u) => { if (!gone) setSrc(u) })
    return () => { gone = true }
  }, [uid, ver])
  const bg = color || '#7c3aed'
  const box = { width: size, height: size }
  if (src) return <img src={src} alt="" aria-hidden width={size} height={size} className={`shrink-0 rounded-full object-cover ${className}`} style={box} draggable={false} />
  return (
    <span aria-hidden className={`inline-flex shrink-0 items-center justify-center rounded-full font-extrabold uppercase text-white ${className}`}
      style={{ ...box, background: `linear-gradient(135deg, ${bg}, ${bg}bb)`, fontSize: size * (emoji ? 0.5 : 0.4) }}>
      {emoji || (name || '?').slice(0, 2)}
    </span>
  )
}

/** Square-crops a picture of any size to a small WebP/JPEG so the upload is tens of KB, not the original 30 MB. */
export async function shrinkPicture(file: File, px = 320): Promise<Blob> {
  const bmp = await createImageBitmap(file)
  const side = Math.min(bmp.width, bmp.height)
  const cv = document.createElement('canvas')
  cv.width = cv.height = Math.min(px, side)
  cv.getContext('2d')!.drawImage(bmp, (bmp.width - side) / 2, (bmp.height - side) / 2, side, side, 0, 0, cv.width, cv.height)
  bmp.close?.()
  for (const type of ['image/webp', 'image/jpeg']) {
    const b = await new Promise<Blob | null>((res) => cv.toBlob(res, type, 0.9))
    if (b && b.type === type) return b
  }
  throw new Error('This browser could not convert the picture')
}
