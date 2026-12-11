// Helpers for very large order files (millions of lines).
// - readLinesStreaming: decodes the File in 4 MiB slices and splits into lines
//   as it goes, yielding to the UI between slices, so the tab never freezes and
//   no multi-hundred-MB string is ever built (File.text() + replace + split
//   peaks at several times the file size).
// - linesToBlob: builds a Blob from line pieces without one giant join().

export async function readLinesStreaming(
  file: File,
  onProgress?: (bytesRead: number, lines: number) => void,
): Promise<string[]> {
  const out: string[] = []
  const dec = new TextDecoder('utf-8')
  const SLICE = 4 * 1024 * 1024
  let tail = ''
  let pos = 0
  while (pos < file.size) {
    const buf = await file.slice(pos, pos + SLICE).arrayBuffer()
    pos += SLICE
    const text = tail + dec.decode(buf, { stream: pos < file.size })
    const parts = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n')
    tail = parts.pop() ?? ''
    for (const p of parts) if (p.trim().length > 0) out.push(p)
    onProgress?.(Math.min(pos, file.size), out.length)
    await new Promise((r) => setTimeout(r, 0))
  }
  tail = tail.replace(/\r/g, '')
  if (tail.trim().length > 0) out.push(tail)
  return out
}

export function linesToBlob(lines: string[]): Blob {
  const STEP = 50_000
  const parts: string[] = []
  for (let i = 0; i < lines.length; i += STEP) parts.push(lines.slice(i, i + STEP).join('\n') + (i + STEP < lines.length ? '\n' : ''))
  return new Blob(parts, { type: 'text/plain' })
}

/** PUT-style upload of a File as the raw request body with progress (XMLHttpRequest is the only browser API that reports upload
 *  progress). The browser streams the File from disk, so a multi-GB file is never held in the tab's memory. */
export function uploadFileRaw(
  url: string,
  file: File,
  token: string,
  onProgress?: (sent: number, total: number) => void,
): Promise<{ ok: boolean; status: number; body: unknown; text: string }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    xhr.setRequestHeader('Authorization', `Bearer ${token}`)
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(e.loaded, e.total) }
    xhr.onerror = () => reject(new Error('network error while uploading (the connection was closed — the file may be larger than the server accepts)'))
    xhr.ontimeout = () => reject(new Error('upload timed out'))
    xhr.onload = () => {
      let body: unknown = null
      try { body = JSON.parse(xhr.responseText) } catch { /* not JSON */ }
      resolve({ ok: xhr.status >= 200 && xhr.status < 300, status: xhr.status, body, text: xhr.responseText })
    }
    xhr.send(file)
  })
}
