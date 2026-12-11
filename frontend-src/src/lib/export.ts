// Shared by Configuration's Hub/DB export buttons -- one downloaded JSON
// file per selected item, named after the item itself, matching the old
// configuration.js behavior exactly (item 7, 2026-08: export was split
// per-type and per-item rather than one dated bundle of everything).
export function downloadJson(filename: string, data: unknown) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

export function sanitizeFilename(name: string): string {
  return name.replace(/[^a-zA-Z0-9._-]+/g, '_') || 'export'
}
