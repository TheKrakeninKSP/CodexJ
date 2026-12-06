import { useEffect, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import MediaCard from './MediaCard'
import { useEditorPrefsStore } from '../stores/editorPrefsStore'
import { markHandedBack, normalizeMediaSrc, setMiniPlayerSrc } from '../utils/mediaHandoff'
import styles from './MiniPlayer.module.css'

/**
 * Keeps an entry's media playing after you navigate away from it, and hands it back
 * when you return.
 *
 * Every <audio>/<video> in the page is watched (play events, captured at the document).
 * The element that is playing gets a pause listener of its own: a media element removed
 * from the document pauses itself, and if that happens while the route has changed, the
 * page tore it down mid-playback - so its source and position go to a card in the
 * bottom-right corner that resumes from the same spot. Same-route re-renders that replace
 * the element are not handed off.
 *
 * While the card holds a track, the page is watched for an element with the same source
 * (you went back to the entry, or opened it in the editor): that element is cued to the
 * card's position and takes over playback, and the card closes.
 *
 * Opening an entry's editor stops all of it: nothing is handed off on the way in, and an
 * open card closes.
 *
 * Off when the user turns off "Keep playing after leaving an entry" in Settings.
 *
 * Optional hints on the in-page element: data-media-title, data-media-cover (image URL).
 */

interface Track {
  /** Normalized (absolute, no fragment) */
  src: string
  kind: 'audio' | 'video'
  time: number
  loop: boolean
  title: string
  entryTitle: string
  returnPath: string
  cover: string | null
  /** Distinguishes two hand-offs of the same source, so the card remounts */
  seq: number
}

interface Watched {
  el: HTMLMediaElement
  path: string
  returnPath: string
  entryTitle: string
  onPause: () => void
}

function titleFromSrc(src: string): string | null {
  try {
    const name = decodeURIComponent(new URL(src).pathname.split('/').pop() ?? '')
    // Uploaded media is stored as <uuid>.<ext>: not worth showing
    if (!name || /^[0-9a-f-]{32,36}\.\w+$/i.test(name)) return null
    return name
  } catch {
    return null
  }
}

function currentEntryTitle(): string {
  const heading = document.querySelector('main h1')?.textContent?.trim()
  if (heading) return heading
  const nameInput = document.querySelector<HTMLInputElement>('main input[aria-label="Entry name"]')
  return nameInput?.value.trim() || ''
}

let seqCounter = 0

const isEditorPath = (path: string) => /^\/entries\/[^/]+\/edit\/?$/.test(path)

export default function MiniPlayer() {
  const [track, setTrack] = useState<Track | null>(null)
  const mediaRef = useRef<HTMLMediaElement | null>(null)
  const watchedRef = useRef<Watched | null>(null)

  useEffect(() => { setMiniPlayerSrc(track?.src ?? null) }, [track])

  // Editing stops playback: close the card on the way into the editor
  const { pathname } = useLocation()
  const inEditor = isEditorPath(pathname)
  useEffect(() => {
    if (!inEditor) return
    mediaRef.current?.pause()
    setTrack(null)
  }, [inEditor])

  // Watch in-page media; take over whatever the page tears down while it plays
  useEffect(() => {
    const unwatch = () => {
      const w = watchedRef.current
      if (w) w.el.removeEventListener('pause', w.onPause)
      watchedRef.current = null
    }

    const onPlay = (e: Event) => {
      const el = e.target
      if (!(el instanceof HTMLMediaElement)) return
      if (el.closest('[data-mini-player]')) return
      // Media started in the page takes over from the mini player
      setTrack(null)
      if (watchedRef.current?.el === el) return
      unwatch()
      const w: Watched = {
        el,
        path: window.location.pathname,
        returnPath: window.location.pathname + window.location.search,
        entryTitle: currentEntryTitle(),
        onPause: () => {
          const tornDown = !el.isConnected && !el.ended && window.location.pathname !== w.path
          unwatch()
          const raw = el.currentSrc || el.src
          if (!tornDown || !raw) return
          // Settings → "Keep playing after leaving an entry"
          if (!useEditorPrefsStore.getState().continuePlayback) return
          // Editing stops playback
          if (isEditorPath(window.location.pathname)) return
          const src = normalizeMediaSrc(raw)
          setTrack({
            src,
            kind: el instanceof HTMLVideoElement ? 'video' : 'audio',
            time: el.currentTime,
            loop: el.loop,
            title: el.dataset.mediaTitle
              || el.getAttribute('data-original-filename')
              || titleFromSrc(src)
              || (el instanceof HTMLVideoElement ? 'Video' : 'Audio'),
            entryTitle: w.entryTitle,
            returnPath: w.returnPath,
            cover: el.dataset.mediaCover || null,
            seq: ++seqCounter,
          })
        },
      }
      el.addEventListener('pause', w.onPause)
      watchedRef.current = w
    }

    const onEnded = (e: Event) => {
      if (e.target === watchedRef.current?.el) unwatch()
    }

    document.addEventListener('play', onPlay, true)
    document.addEventListener('ended', onEnded, true)
    return () => {
      document.removeEventListener('play', onPlay, true)
      document.removeEventListener('ended', onEnded, true)
      unwatch()
    }
  }, [])

  // Start each handed-off track where the page left it
  useEffect(() => {
    const media = mediaRef.current
    if (!track || !media) return
    const start = () => {
      if (!media.duration || track.time < media.duration) media.currentTime = track.time
      media.play().catch(() => {})
    }
    if (media.readyState >= HTMLMediaElement.HAVE_METADATA) start()
    else media.addEventListener('loadedmetadata', start, { once: true })
    return () => media.removeEventListener('loadedmetadata', start)
  }, [track])

  // Hand the track back once the page shows an element playing the same source.
  // Pages can swap that element out while it loads (ProseMirror rebuilds a node view when
  // its attributes change), and a detached media element still plays - silently out of
  // reach. So the pick is re-checked right before playing, and replaced if it's gone.
  useEffect(() => {
    if (!track) return
    let frame = 0
    let done = false
    let candidate: HTMLMediaElement | null = null

    const drop = () => {
      candidate?.removeEventListener('loadedmetadata', go)
      candidate = null
    }

    function go() {
      const target = candidate
      if (done || !target) return
      if (!target.isConnected) { drop(); schedule(); return }
      done = true
      drop()
      observer.disconnect()
      markHandedBack(track!.src)
      const mini = mediaRef.current
      const wasPlaying = !!mini && !mini.paused
      const t = mini ? mini.currentTime : track!.time
      if (!target.duration || t < target.duration) target.currentTime = t
      if (!wasPlaying) { setTrack(null); return }
      // Its play event closes the card; if the page can't play it, the card keeps going
      target.play()
        .then(() => { if (!target.isConnected) target.pause() })
        .catch(() => {})
    }

    const scan = () => {
      frame = 0
      if (done) return
      if (candidate && !candidate.isConnected) drop()
      if (candidate) return
      const main = document.querySelector('main')
      if (!main) return
      const matches = Array.from(main.querySelectorAll<HTMLMediaElement>('audio, video'))
        .filter((el) => el.src && normalizeMediaSrc(el.src) === track.src)
      const target = matches.find((el) => !el.hidden) ?? matches[0]
      if (!target) return
      candidate = target
      if (target.readyState >= HTMLMediaElement.HAVE_METADATA) go()
      else target.addEventListener('loadedmetadata', go)
    }

    function schedule() {
      if (!frame) frame = requestAnimationFrame(scan)
    }

    const observer = new MutationObserver(schedule)
    observer.observe(document.body, {
      childList: true, subtree: true, attributes: true, attributeFilter: ['src'],
    })
    scan()
    return () => {
      done = true
      drop()
      observer.disconnect()
      if (frame) cancelAnimationFrame(frame)
    }
  }, [track])

  if (!track) return null

  return (
    <aside className={styles.floating} data-mini-player aria-label="Now playing">
      <MediaCard
        key={track.seq}
        src={track.src}
        kind={track.kind}
        title={track.title}
        cover={track.cover}
        loop={track.loop}
        preload="auto"
        mediaRef={(el) => { mediaRef.current = el }}
        onMediaPlay={() => {
          // Don't play over something already playing in the page
          const inPage = watchedRef.current?.el
          if (inPage && !inPage.paused) inPage.pause()
        }}
        onClose={() => {
          mediaRef.current?.pause()
          setTrack(null)
        }}
        subtitle={
          <Link className={styles.source} to={track.returnPath} title="Back to the entry">
            {track.entryTitle || 'Back to entry'}
          </Link>
        }
      />
    </aside>
  )
}
