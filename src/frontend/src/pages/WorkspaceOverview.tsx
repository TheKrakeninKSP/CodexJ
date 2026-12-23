import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { entriesApi, journalsApi, type Entry } from '../services/api'
import { useAuthStore } from '../stores/authStore'
import { useWorkspaceStore } from '../stores/workspaceStore'
import { entryThemeStyle } from '../utils/entryTheme'
import { fmtDate, fmtDateTimeTitle } from '../utils/datetime'
import styles from './WorkspaceOverview.module.css'

const SEARCH_LIMIT = 100

export default function WorkspaceOverview() {
  const navigate = useNavigate()
  const isPrivilegedMode = useAuthStore((s) => s.isPrivilegedMode)
  const activeWorkspace = useWorkspaceStore((s) => s.activeWorkspace)
  const setActiveJournal = useWorkspaceStore((s) => s.setActiveJournal)
  const journals = useWorkspaceStore((s) => s.journals)
  const [editingDescJournalId, setEditingDescJournalId] = useState<string | null>(null)
  const [editingDesc, setEditingDesc] = useState('')
  const [savingDescId, setSavingDescId] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [results, setResults] = useState<Entry[]>([])
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState('')
  const searchRequestRef = useRef(0)
  const query = search.trim()

  // Search-as-you-type across every journal in the workspace (name, text,
  // tags and metadata), debounced; stale responses are dropped.
  useEffect(() => {
    const requestId = ++searchRequestRef.current
    if (!query || !activeWorkspace) {
      setResults([])
      setSearching(false)
      setSearchError('')
      return
    }
    setSearching(true)
    const timer = window.setTimeout(() => {
      entriesApi
        .search({ q: query, workspace_id: activeWorkspace.id, limit: SEARCH_LIMIT })
        .then((r) => {
          if (requestId !== searchRequestRef.current) return
          setResults(r.data)
          setSearchError('')
        })
        .catch(() => {
          if (requestId === searchRequestRef.current) setSearchError('Search failed.')
        })
        .finally(() => {
          if (requestId === searchRequestRef.current) setSearching(false)
        })
    }, 250)
    return () => window.clearTimeout(timer)
  }, [query, activeWorkspace])

  // A different workspace starts with an empty search.
  useEffect(() => { setSearch('') }, [activeWorkspace?.id])

  const journalName = (journalId: string) =>
    journals.find((j) => j.id === journalId)?.name ?? 'Journal'

  useEffect(() => {
    // Reset editing state when privilege mode changes to prevent stale edit UI
    if (!isPrivilegedMode) {
      setEditingDescJournalId(null)
      setEditingDesc('')
    }
  }, [isPrivilegedMode])

  const handleSaveDescription = async (journalId: string) => {
    if (!activeWorkspace) return
    setSavingDescId(journalId)
    try {
      await journalsApi.update(activeWorkspace.id, journalId, { description: editingDesc })
      // Update local store journals list
      const setJournals = useWorkspaceStore.getState().setJournals
      const currentJournals = useWorkspaceStore.getState().journals
      setJournals(currentJournals.map((j) => j.id === journalId ? { ...j, description: editingDesc } : j))
    } catch {
      // fail silently — description is non-critical
    } finally {
      setSavingDescId(null)
      setEditingDescJournalId(null)
    }
  }

  if (!activeWorkspace) {
    return (
      <div className={styles.empty}>
        <p>Select or create a workspace from the sidebar.</p>
      </div>
    )
  }

  return (
    <div className={styles.page}>
      <h1 className={styles.heading}>{activeWorkspace.name}</h1>
      <div className={styles.searchRow}>
        <input
          className={`input input-rounded ${styles.searchInput}`}
          type="text"
          placeholder="Search entries in this workspace"
          aria-label="Search entries in this workspace"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Escape') setSearch('') }}
        />
        {search && (
          <button className="btn btn-ghost" onClick={() => setSearch('')}>
            Clear
          </button>
        )}
      </div>
      {query ? (
        <section className={styles.section}>
          <h2 className={styles.sectionTitle}>
            {searching
              ? 'Searching…'
              : results.length === SEARCH_LIMIT
                ? `First ${SEARCH_LIMIT} results`
                : results.length === 1 ? '1 Result' : `${results.length} Results`}
          </h2>
          {searchError ? (
            <p className={styles.error}>{searchError}</p>
          ) : !searching && results.length === 0 ? (
            <p className={styles.hint}>No entries match “{query}”.</p>
          ) : (
            <div className={styles.results}>
              {results.map((entry) => (
                <button
                  key={entry.id}
                  className={`paper ${styles.entryRow}`}
                  style={entryThemeStyle(entry.theme, { autoTextOnly: true })}
                  onClick={() =>
                    navigate(`/entries/${entry.id}`, { state: { workspaceId: activeWorkspace.id } })
                  }
                >
                  <span className={styles.entryMain}>
                    <span className={styles.entryName}>
                      {entry.name?.trim() || fmtDateTimeTitle(entry.date_created, entry.timezone)}
                    </span>
                    <span className={styles.entryMeta}>
                      {journalName(entry.journal_id)}
                      {entry.name?.trim() ? ` · ${fmtDate(entry.date_created, entry.timezone)}` : ''}
                    </span>
                  </span>
                  <span className={styles.entryTags}>
                    {entry.tags.map((tag) => (
                      <span key={tag} className={styles.entryTag}>{tag}</span>
                    ))}
                  </span>
                </button>
              ))}
            </div>
          )}
        </section>
      ) : (
      <section className={styles.section}>
        <div className={styles.sectionHeader}>
          <div>
            <h2 className={styles.sectionTitle}>{journals.length == 1 ? '1 Journal' : `${journals.length} Journals`}</h2>
          </div>
        </div>
        <div className={styles.grid}>
          {journals.map((j) => (
            <div key={j.id} className={`paper ${styles.journalCard}`}>
              <button
                className={styles.journalCardMain}
                onClick={() => {
                  setActiveJournal(j)
                  navigate(`/journals/${j.id}`)
                }}
              >
                <span className={styles.jName}>{j.name}</span>
                {j.description && editingDescJournalId !== j.id && (
                  <span className={styles.jDesc}>{j.description}</span>
                )}
              </button>
              {isPrivilegedMode && editingDescJournalId === j.id ? (
                <div className={styles.descEditRow}>
                  <input
                    className={`input ${styles.descInput}`}
                    placeholder="Journal description (optional)"
                    value={editingDesc}
                    onChange={(e) => setEditingDesc(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void handleSaveDescription(j.id)
                      if (e.key === 'Escape') setEditingDescJournalId(null)
                    }}
                    autoFocus
                  />
                  <button
                    className="btn btn-ghost"
                    style={{ fontSize: '0.8rem', padding: '0.25rem 0.6rem' }}
                    disabled={savingDescId === j.id}
                    onClick={() => void handleSaveDescription(j.id)}
                  >
                    {savingDescId === j.id ? '…' : 'Save'}
                  </button>
                  <button
                    className="btn btn-ghost"
                    style={{ fontSize: '0.8rem', padding: '0.25rem 0.6rem' }}
                    onClick={() => setEditingDescJournalId(null)}
                  >
                    Cancel
                  </button>
                </div>
              ) : isPrivilegedMode ? (
                <button
                  className={`btn btn-ghost ${styles.editDescBtn}`}
                  onClick={(e) => {
                    e.stopPropagation()
                    setEditingDescJournalId(j.id)
                    setEditingDesc(j.description ?? '')
                  }}
                >
                  {j.description ? 'Edit description' : '+ Description'}
                </button>
              ) : null}
            </div>
          ))}
          {journals.length === 0 && (
            <p className={styles.hint}>Add a journal from the sidebar to get started.</p>
          )}
        </div>
      </section>
      )}
    </div>
  )
}
