import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { authApi } from '../services/api'
import { themeOptions, type ThemeName } from '../theme'
import { useThemeStore } from '../stores/themeStore'
import { useEditorPrefsStore, CONTENT_WIDTH_MAP, type ContentWidth } from '../stores/editorPrefsStore'
import { getApiErrorMessage } from '../utils/errors'
import styles from './SettingsModal.module.css'

type Props = {
  onClose: () => void
}

const WIDTHS: ContentWidth[] = ['Narrow', 'Medium', 'Wide', 'Full']

function Toggle({ checked, onChange, label, hint }: {
  checked: boolean
  onChange: (v: boolean) => void
  label: string
  hint: string
}) {
  return (
    <label className={styles.toggleRow}>
      <span className={styles.toggleText}>
        <span className={styles.toggleLabel}>{label}</span>
        <span className={styles.hint}>{hint}</span>
      </span>
      <input
        type="checkbox"
        role="switch"
        className={styles.switch}
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
    </label>
  )
}

export default function SettingsModal({ onClose }: Props) {
  const theme = useThemeStore((s) => s.theme)
  const setTheme = useThemeStore((s) => s.setTheme)
  const {
    contentWidth, stickyToolbar, continuePlayback,
    setContentWidth, setStickyToolbar, setContinuePlayback,
  } = useEditorPrefsStore()
  const [savingTheme, setSavingTheme] = useState(false)
  const [themeError, setThemeError] = useState('')

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  // The theme is also saved to the account, so it follows you to other devices
  const handleThemeChange = async (nextTheme: ThemeName) => {
    if (nextTheme === theme || savingTheme) return
    const previousTheme = theme
    setTheme(nextTheme)
    setThemeError('')
    setSavingTheme(true)
    try {
      await authApi.updatePreferences({ theme: nextTheme })
    } catch (err: unknown) {
      setTheme(previousTheme)
      setThemeError(getApiErrorMessage(err, 'Could not update theme.'))
    } finally {
      setSavingTheme(false)
    }
  }

  // Portalled to <body>: the mobile sidebar drawer is transformed, which would
  // otherwise trap a position:fixed overlay inside it.
  return createPortal(
    <div className={styles.backdrop} onClick={onClose}>
      <div
        className={`paper ${styles.dialog}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className={styles.header}>
          <h2 id="settings-title" className={styles.title}>Settings</h2>
          <button className="btn btn-ghost" onClick={onClose} aria-label="Close">✕</button>
        </div>

        <section className={styles.section}>
          <h3 className={styles.sectionLabel}>Theme</h3>
          <div className={styles.segmented} role="radiogroup" aria-label="Theme">
            {themeOptions.map((option) => {
              const active = option.value === theme
              return (
                <button
                  key={option.value}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  className={`${styles.segment} ${active ? styles.segmentActive : ''}`}
                  onClick={() => void handleThemeChange(option.value as ThemeName)}
                  disabled={savingTheme}
                >
                  {option.label}
                </button>
              )
            })}
          </div>
          {themeError && <p className="error-text">{themeError}</p>}
        </section>

        <section className={styles.section}>
          <h3 className={styles.sectionLabel}>Reader &amp; editor width</h3>
          <div className={styles.segmented} role="radiogroup" aria-label="Reader and editor width">
            {WIDTHS.map((w) => {
              const active = contentWidth === w
              return (
                <button
                  key={w}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  className={`${styles.segment} ${active ? styles.segmentActive : ''}`}
                  onClick={() => setContentWidth(w)}
                  title={`${CONTENT_WIDTH_MAP[w]} max width`}
                >
                  {w}
                </button>
              )
            })}
          </div>
          <p className={styles.hint}>Maximum width: {CONTENT_WIDTH_MAP[contentWidth]}</p>
        </section>

        <section className={styles.section}>
          <h3 className={styles.sectionLabel}>Behaviour</h3>
          <Toggle
            checked={continuePlayback}
            onChange={setContinuePlayback}
            label="Keep playing after leaving an entry"
            hint="Media that's playing continues in a mini player in the corner."
          />
          <Toggle
            checked={stickyToolbar}
            onChange={setStickyToolbar}
            label="Sticky editor toolbar"
            hint="Keep the formatting toolbar in view while scrolling."
          />
        </section>
      </div>
    </div>,
    document.body,
  )
}
