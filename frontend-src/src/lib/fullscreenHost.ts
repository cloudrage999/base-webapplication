// Overlay layers (pointer trail, click effects) are fixed canvases on the page. In full screen (terminal, remote desktop,
// a chart) the browser shows only the full-screen element and what is inside it, so a canvas left on <body> would vanish.
// This keeps such a layer inside whatever is full screen, and puts it back on <body> afterwards.
export function followFullscreen(el: HTMLElement): () => void {
  const place = () => {
    const fs = document.fullscreenElement
    const host = fs && !(fs instanceof HTMLCanvasElement) && !(fs instanceof HTMLVideoElement) && !(fs instanceof HTMLImageElement) ? fs : document.body
    if (el.parentNode !== host) host.appendChild(el)
  }
  place()
  document.addEventListener('fullscreenchange', place)
  return () => document.removeEventListener('fullscreenchange', place)
}
