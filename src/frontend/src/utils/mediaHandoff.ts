/**
 * Shared between the floating mini player and pages that autoplay media (the reader's
 * background track): lets a page tell that the mini player is about to hand a track
 * back inline, so it doesn't restart that track itself.
 */

/** Absolute URL without a media fragment (#t=…), for comparing media sources. */
export function normalizeMediaSrc(src: string): string {
  let url = src
  try { url = new URL(src, window.location.href).href } catch { /* keep as is */ }
  const i = url.indexOf('#')
  return i === -1 ? url : url.slice(0, i)
}

let miniPlayerSrc: string | null = null
let lastHandback: { src: string; at: number } | null = null

/** Called by the mini player whenever its track changes. */
export function setMiniPlayerSrc(src: string | null): void {
  miniPlayerSrc = src ? normalizeMediaSrc(src) : null
}

/** Called by the mini player as it hands a track back to an element in the page. */
export function markHandedBack(src: string): void {
  lastHandback = { src: normalizeMediaSrc(src), at: Date.now() }
}

/** True when the mini player holds this source, or just handed it back to the page. */
export function isHandoffTarget(src: string): boolean {
  if (!src) return false
  const s = normalizeMediaSrc(src)
  if (miniPlayerSrc === s) return true
  return !!lastHandback && lastHandback.src === s && Date.now() - lastHandback.at < 5000
}
