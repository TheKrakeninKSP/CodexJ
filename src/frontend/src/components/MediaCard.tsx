import { useRef, useState, type ReactNode } from 'react'
import styles from './MediaCard.module.css'

/**
 * A compact player card: cover (or the video itself), title, a subtitle line,
 * play/pause, an optional close button and a seek bar. Used by the floating mini player
 * and for an entry's background track in the reader's title header.
 *
 * The title and cover are also set on the media element (data-media-title /
 * data-media-cover), so the mini player can carry them over when it takes the track.
 */

interface Props {
  src: string
  kind: 'audio' | 'video'
  title: string
  cover?: string | null
  subtitle?: ReactNode
  loop?: boolean
  preload?: 'auto' | 'metadata' | 'none'
  onClose?: () => void
  /** Receives the underlying media element */
  mediaRef?: (el: HTMLMediaElement | null) => void
  onMediaPlay?: () => void
  className?: string
  /**
   * One short row (play, title over a slim seek bar, time) with no cover - for headers.
   * The cover is still set on the media element for the mini player to pick up.
   */
  compact?: boolean
}

function fmtTime(s: number): string {
  if (!Number.isFinite(s) || s < 0) return '0:00'
  const total = Math.floor(s)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const sec = String(total % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}

export default function MediaCard({
  src, kind, title, cover, subtitle, loop, preload = 'metadata', onClose, mediaRef,
  onMediaPlay, className, compact = false,
}: Props) {
  const [playing, setPlaying] = useState(false)
  const [time, setTime] = useState(0)
  const [duration, setDuration] = useState(0)
  const elRef = useRef<HTMLMediaElement | null>(null)

  const setRef = (el: HTMLMediaElement | null) => {
    elRef.current = el
    mediaRef?.(el)
  }

  const toggle = () => {
    const media = elRef.current
    if (!media) return
    if (media.paused) media.play().catch(() => {})
    else media.pause()
  }

  const mediaProps = {
    src,
    loop,
    preload,
    'data-media-title': title,
    'data-media-cover': cover || undefined,
    onPlay: () => { setPlaying(true); onMediaPlay?.() },
    onPause: () => setPlaying(false),
    onEnded: () => setPlaying(false),
    onTimeUpdate: (e: React.SyntheticEvent<HTMLMediaElement>) => setTime(e.currentTarget.currentTime),
    onDurationChange: (e: React.SyntheticEvent<HTMLMediaElement>) => {
      const d = e.currentTarget.duration
      setDuration(Number.isFinite(d) ? d : 0)
    },
  }

  const media = kind === 'video' ? (
    <video ref={setRef} className={styles.video} playsInline onClick={toggle} {...mediaProps} />
  ) : (
    <audio ref={setRef} {...mediaProps} />
  )

  const playButton = (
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
  )

  const seekBar = (
    <input
      type="range"
      className={compact ? `${styles.progress} ${styles.progressSlim}` : styles.progress}
      min={0}
      max={duration || 0}
      step="any"
      value={Math.min(time, duration || 0)}
      disabled={!duration}
      aria-label="Seek"
      onChange={(e) => {
        const t = Number(e.target.value)
        if (elRef.current) elRef.current.currentTime = t
        setTime(t)
      }}
    />
  )

  if (compact) {
    return (
      <div className={`${styles.card} ${styles.compact}${className ? ` ${className}` : ''}`}>
        {media}
        {playButton}
        <div className={styles.info}>
          <p className={styles.compactTitle} title={title}>
            {title}
            {subtitle && <span className={styles.compactSubtitle}> · {subtitle}</span>}
          </p>
          {seekBar}
        </div>
        <span className={styles.compactTime}>{fmtTime(time)} / {fmtTime(duration)}</span>
      </div>
    )
  }

  return (
    <div className={`${styles.card}${className ? ` ${className}` : ''}`}>
      {media}

      <div className={styles.row}>
        {kind === 'audio' && (
          cover
            ? <img className={styles.cover} src={cover} alt="" />
            : <span className={styles.coverFallback} aria-hidden="true">♫</span>
        )}
        <div className={styles.info}>
          <p className={styles.title} title={title}>{title}</p>
          {subtitle && <div className={styles.subtitle}>{subtitle}</div>}
        </div>
        {playButton}
        {onClose && (
          <button type="button" className={styles.iconBtn} onClick={onClose}
            aria-label="Close player" title="Stop and close">
            <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor"
              strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
              <line x1="4" y1="4" x2="12" y2="12" />
              <line x1="12" y1="4" x2="4" y2="12" />
            </svg>
          </button>
        )}
      </div>

      <div className={styles.progressRow}>
        <span className={styles.time}>{fmtTime(time)}</span>
        {seekBar}
        <span className={styles.time}>{fmtTime(duration)}</span>
      </div>
    </div>
  )
}
