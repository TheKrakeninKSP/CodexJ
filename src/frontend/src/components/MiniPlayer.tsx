import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import styles from './MiniPlayer.module.css'

/**
 * Keeps an entry's media playing after you navigate away from it.
 *
 * Every <audio>/<video> in the page is watched (play events, captured at the document).
 * The element that is playing gets a pause listener of its own: a media element removed
 * from the document pauses itself, and if that happens while the route has changed, the
 * page tore it down mid-playback - so its source and position are handed to a card in the
 * bottom-right corner that resumes from the same spot. Same-route re-renders that replace
 * the element are not handed off.
 *
 * Optional hints on the in-page element: data-media-title, data-media-cover (image URL).
 */

interface Track {
  src: string
  kind: 'audio' | 'video'
  time: number
  loop: boolean
  title: string
  entryTitle: string
  returnPath: string
  cover: string | null
}

interface Watched {
  el: HTMLMediaElement
  path: string
  returnPath: string
  entryTitle: string
  onPause: () => void
}

function stripFragment(src: string): string {
  const i = src.indexOf('#')
  return i === -1 ? src : src.slice(0, i)
}

function titleFromSrc(src: string): string | null {
  try {
    const name = decodeURIComponent(new URL(src, window.location.href).pathname.split('/').pop() ?? '')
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

function fmtTime(s: number): string {
  if (!Number.isFinite(s) || s < 0) return '0:00'
  const total = Math.floor(s)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const sec = String(total % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}

export default function MiniPlayer() {
  const [track, setTrack] = useState<Track | null>(null)
  const [playing, setPlaying] = useState(false)
  const [time, setTime] = useState(0)
  const [duration, setDuration] = useState(0)
  const mediaRef = useRef<HTMLMediaElement | null>(null)
  const watchedRef = useRef<Watched | null>(null)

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
          const src = stripFragment(el.currentSrc || el.src)
          if (!tornDown || !src) return
          setTime(el.currentTime)
          setDuration(0)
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
      media.play().catch(() => setPlaying(false))
    }
    if (media.readyState >= HTMLMediaElement.HAVE_METADATA) start()
    else media.addEventListener('loadedmetadata', start, { once: true })
    return () => media.removeEventListener('loadedmetadata', start)
  }, [track])

  if (!track) return null

  const close = () => {
    mediaRef.current?.pause()
    setTrack(null)
  }
  const toggle = () => {
    const media = mediaRef.current
    if (!media) return
    if (media.paused) media.play().catch(() => {})
    else media.pause()
  }

  const mediaProps = {
    src: track.src,
    loop: track.loop,
    preload: 'auto',
    onPlay: () => {
      setPlaying(true)
      // Don't play over something already playing in the page
      const inPage = watchedRef.current?.el
      if (inPage && !inPage.paused) inPage.pause()
    },
    onPause: () => setPlaying(false),
    onEnded: () => setPlaying(false),
    onTimeUpdate: (e: React.SyntheticEvent<HTMLMediaElement>) => setTime(e.currentTarget.currentTime),
    onDurationChange: (e: React.SyntheticEvent<HTMLMediaElement>) => {
      const d = e.currentTarget.duration
      setDuration(Number.isFinite(d) ? d : 0)
    },
  }

  return (
    <aside className={styles.card} data-mini-player aria-label="Now playing">
      {track.kind === 'video' ? (
        <video
          ref={(el) => { mediaRef.current = el }}
          className={styles.video}
          playsInline
          onClick={toggle}
          {...mediaProps}
        />
      ) : (
        <audio ref={(el) => { mediaRef.current = el }} {...mediaProps} />
      )}

      <div className={styles.row}>
        {track.kind === 'audio' && (
          track.cover
            ? <img className={styles.cover} src={track.cover} alt="" />
            : <span className={styles.coverFallback} aria-hidden="true">♫</span>
        )}
        <div className={styles.info}>
          <p className={styles.title} title={track.title}>{track.title}</p>
          <Link className={styles.source} to={track.returnPath} title="Back to the entry">
            {track.entryTitle || 'Back to entry'}
          </Link>
        </div>
        <button
          type="button"
          className={styles.iconBtn}
          onClick={toggle}
          aria-label={playing ? 'Pause' : 'Play'}
          title={playing ? 'Pause' : 'Play'}
        >
          {playing ? (
            <svg viewBox="0 0 16 16" width="16" height="16" fill="currentColor" aria-hidden="true">
              <rect x="3.5" y="2.5" width="3" height="11" rx="1" />
              <rect x="9.5" y="2.5" width="3" height="11" rx="1" />
            </svg>
          ) : (
            <svg viewBox="0 0 16 16" width="16" height="16" fill="currentColor" aria-hidden="true">
              <path d="M4.5 2.8v10.4a.8.8 0 0 0 1.2.7l8.3-5.2a.8.8 0 0 0 0-1.4L5.7 2.1a.8.8 0 0 0-1.2.7z" />
            </svg>
          )}
        </button>
        <button type="button" className={styles.iconBtn} onClick={close}
          aria-label="Close player" title="Stop and close">
          <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor"
            strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
            <line x1="4" y1="4" x2="12" y2="12" />
            <line x1="12" y1="4" x2="4" y2="12" />
          </svg>
        </button>
      </div>

      <div className={styles.progressRow}>
        <span className={styles.time}>{fmtTime(time)}</span>
        <input
          type="range"
          className={styles.progress}
          min={0}
          max={duration || 0}
          step="any"
          value={Math.min(time, duration || 0)}
          disabled={!duration}
          aria-label="Seek"
          onChange={(e) => {
            const t = Number(e.target.value)
            if (mediaRef.current) mediaRef.current.currentTime = t
            setTime(t)
          }}
        />
        <span className={styles.time}>{fmtTime(duration)}</span>
      </div>
    </aside>
  )
}
