import { useCallback, useEffect, useRef, useState } from 'react'
import api, {
  entriesApi,
  type Entry,
  type EntryCheckoutConflict,
  type EntryCheckoutHolder,
  type EntryUpdate,
} from '../services/api'
import { useAuthStore } from '../stores/authStore'
import { CLIENT_ID, describeClient } from '../utils/clientIdentity'
import { getApiErrorMessage } from '../utils/errors'

/*
 * Autosave for the entry editor.
 *
 * The editor checks the entry out, then saves its full state into the
 * server-side draft 1.5 s after the last change (at most 10 s apart during a
 * long typing streak). Media actions save at once via saveNow(). commit()
 * (Done / leaving the page) folds the draft into the entry and releases the
 * checkout; on tab close a keepalive request does the same. A draft left idle
 * for 5 minutes is committed by the server, which also releases the checkout -
 * the next save here then quietly checks the entry out again.
 *
 * Each save carries a rev that only increases, and the server ignores one not
 * newer than the last it applied, so a slow request can't overwrite newer text.
 */

export const AUTOSAVE_DEBOUNCE_MS = 1500
export const AUTOSAVE_MAX_WAIT_MS = 10_000
const RETRY_DELAYS_MS = [1000, 2000, 4000, 8000, 16_000, 30_000]
// Browsers cap keepalive request bodies at 64 KiB (all in flight together).
const KEEPALIVE_MAX_BYTES = 60_000

export type SaveStatus = 'saved' | 'saving' | 'retrying' | 'failed'

export type CheckoutState =
  | { kind: 'loading' }
  | { kind: 'held' }
  /** On open: another client has it checked out. */
  | { kind: 'conflict'; holder: EntryCheckoutHolder | null }
  /** Viewing the committed copy without a checkout. */
  | { kind: 'readonly' }
  /** Another client took the checkout while this one was editing. */
  | { kind: 'taken'; holder: EntryCheckoutHolder | null }
  | { kind: 'deleted' }
  | { kind: 'error'; message: string }

interface Options {
  entryId: string | undefined
  /** The editor's current state, or null while it isn't ready. */
  getPayload: () => EntryUpdate | null
  /** Put a loaded working copy into the editor; call markBaseline() once applied. */
  onLoad: (entry: Entry, editable: boolean) => void
}

function errorStatus(err: unknown): number | undefined {
  return (err as { response?: { status?: number } })?.response?.status
}

function conflictOf(err: unknown): EntryCheckoutConflict | null {
  if (errorStatus(err) !== 409) return null
  const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
  return detail && typeof detail === 'object' && 'code' in detail
    ? (detail as EntryCheckoutConflict)
    : null
}

/** Worth retrying: no response (offline, timeout) or a server-side failure. */
function isTransient(err: unknown): boolean {
  const status = errorStatus(err)
  return status === undefined || status >= 500 || status === 408 || status === 429
}

export function useEntryAutosave({ entryId, getPayload, onLoad }: Options) {
  const [checkout, setCheckoutState] = useState<CheckoutState>({ kind: 'loading' })
  const [status, setStatusState] = useState<SaveStatus>('saved')
  const [error, setError] = useState('')

  // Refs mirror state for callbacks that outlive a render (timers, unload).
  const checkoutRef = useRef(checkout)
  const statusRef = useRef(status)
  const setCheckout = useCallback((next: CheckoutState) => {
    checkoutRef.current = next
    setCheckoutState(next)
  }, [])
  const setStatus = useCallback((next: SaveStatus) => {
    statusRef.current = next
    setStatusState(next)
  }, [])

  const getPayloadRef = useRef(getPayload)
  getPayloadRef.current = getPayload
  const onLoadRef = useRef(onLoad)
  onLoadRef.current = onLoad

  // JSON of the last state the server has; null until the loaded copy is applied.
  const lastSavedRef = useRef<string | null>(null)
  const revRef = useRef(0)
  const inFlightRef = useRef<Promise<boolean> | null>(null)
  const retryAttemptRef = useRef(0)
  const debounceTimer = useRef<number | undefined>(undefined)
  const maxWaitTimer = useRef<number | undefined>(undefined)
  const retryTimer = useRef<number | undefined>(undefined)

  const clearTimers = () => {
    window.clearTimeout(debounceTimer.current)
    window.clearTimeout(maxWaitTimer.current)
    window.clearTimeout(retryTimer.current)
    debounceTimer.current = maxWaitTimer.current = retryTimer.current = undefined
  }

  const currentJson = (): string | null => {
    const payload = getPayloadRef.current()
    return payload ? JSON.stringify(payload) : null
  }

  const isDirty = useCallback((): boolean => {
    if (lastSavedRef.current === null) return false
    const json = currentJson()
    return json !== null && json !== lastSavedRef.current
  }, [])

  /** Check the entry out; returns whether this client now holds it. */
  const acquire = useCallback(async (force: boolean, load: boolean): Promise<boolean> => {
    if (!entryId) return false
    try {
      const res = await entriesApi.checkout(entryId, {
        client_id: CLIENT_ID, client_label: describeClient(), force,
      })
      revRef.current = Math.max(revRef.current, res.data.rev)
      setCheckout({ kind: 'held' })
      if (load) {
        lastSavedRef.current = null // re-baselined by markBaseline once applied
        onLoadRef.current(res.data.entry, true)
      }
      return true
    } catch (err) {
      const conflict = conflictOf(err)
      if (conflict) {
        setCheckout(load
          ? { kind: 'conflict', holder: conflict.holder }
          : { kind: 'taken', holder: conflict.holder })
      } else if (errorStatus(err) === 404) {
        setCheckout({ kind: 'deleted' })
      } else if (load) {
        setCheckout({ kind: 'error', message: getApiErrorMessage(err, 'Failed to open the entry.') })
      }
      return false
    }
  }, [entryId, setCheckout])

  // Save the current state if it differs from what the server has. Resolves
  // true once the server has everything (or nothing needed saving).
  const flush = useCallback(async (): Promise<boolean> => {
    if (!entryId || checkoutRef.current.kind !== 'held') return false
    if (inFlightRef.current) {
      await inFlightRef.current
      return flush()
    }
    clearTimers()
    const payload = getPayloadRef.current()
    if (!payload || lastSavedRef.current === null) return true
    const json = JSON.stringify(payload)
    if (json === lastSavedRef.current) {
      if (statusRef.current !== 'saved') { setStatus('saved'); setError('') }
      return true
    }
    if (statusRef.current !== 'retrying') setStatus('saving')

    const attempt = async (): Promise<boolean> => {
      const send = () =>
        entriesApi.saveDraft(entryId, { ...payload, client_id: CLIENT_ID, rev: ++revRef.current })
      try {
        try {
          await send()
        } catch (err) {
          // Released by the server (idle commit) with nobody else holding it:
          // check out again quietly and resend.
          const conflict = conflictOf(err)
          if (conflict?.code !== 'checkout_lost' || conflict.holder) throw err
          if (!(await acquire(false, false))) return false
          await send()
        }
        lastSavedRef.current = json
        retryAttemptRef.current = 0
        setError('')
        return true
      } catch (err) {
        const conflict = conflictOf(err)
        if (conflict) {
          setCheckout({ kind: 'taken', holder: conflict.holder })
        } else if (errorStatus(err) === 404) {
          setCheckout({ kind: 'deleted' })
        } else if (isTransient(err) && retryAttemptRef.current < RETRY_DELAYS_MS.length) {
          setStatus('retrying')
          setError(getApiErrorMessage(err, 'Could not reach the server.'))
          const delay = RETRY_DELAYS_MS[retryAttemptRef.current++]
          retryTimer.current = window.setTimeout(() => { void flush() }, delay)
        } else {
          setStatus('failed')
          setError(getApiErrorMessage(err, 'Failed to save.'))
        }
        return false
      }
    }

    const pending = attempt()
    inFlightRef.current = pending
    const ok = await pending
    inFlightRef.current = null
    if (!ok) return false
    // Typed more while that was in flight? Its own timer saves it; stay "Saving…".
    if (!isDirty()) setStatus('saved')
    return true
  }, [entryId, acquire, isDirty, setCheckout, setStatus])

  /** Call after any edit: saves once typing pauses, or after the max wait. */
  const notifyChange = useCallback(() => {
    if (checkoutRef.current.kind !== 'held' || lastSavedRef.current === null) return
    if (!isDirty()) {
      window.clearTimeout(debounceTimer.current)
      window.clearTimeout(maxWaitTimer.current)
      debounceTimer.current = maxWaitTimer.current = undefined
      if (statusRef.current === 'saving') setStatus('saved')
      return
    }
    // A new edit restarts the retry cycle.
    retryAttemptRef.current = 0
    if (statusRef.current === 'saved' || statusRef.current === 'failed') setStatus('saving')
    window.clearTimeout(debounceTimer.current)
    debounceTimer.current = window.setTimeout(() => { void flush() }, AUTOSAVE_DEBOUNCE_MS)
    if (maxWaitTimer.current === undefined) {
      maxWaitTimer.current = window.setTimeout(() => { void flush() }, AUTOSAVE_MAX_WAIT_MS)
    }
  }, [flush, isDirty, setStatus])

  /** Record the just-loaded state as what the server has (no save for it). */
  const markBaseline = useCallback(() => {
    lastSavedRef.current = currentJson()
    setStatus('saved')
    setError('')
  }, [setStatus])

  // saveNow() saves after the next render, so state set alongside the media
  // insert (theme, metadata flags) is included.
  const [flushTick, setFlushTick] = useState(0)
  const flushWaiters = useRef<((ok: boolean) => void)[]>([])
  const saveNow = useCallback((): Promise<boolean> => {
    return new Promise((resolve) => {
      flushWaiters.current.push(resolve)
      setFlushTick((t) => t + 1)
    })
  }, [])
  useEffect(() => {
    if (flushTick === 0) return
    const waiters = flushWaiters.current.splice(0)
    void flush().then((ok) => waiters.forEach((resolve) => resolve(ok)))
  }, [flushTick, flush])

  const retry = useCallback(() => {
    retryAttemptRef.current = 0
    void flush()
  }, [flush])

  /** Save, then commit the draft and release the checkout. Resolves false when
   *  changes could not be saved (the caller decides whether to leave anyway). */
  const commit = useCallback(async (): Promise<boolean> => {
    if (!entryId || checkoutRef.current.kind !== 'held') return true
    let saved = await flush()
    for (let i = 0; saved && isDirty() && i < 3; i++) saved = await flush()
    if (!saved || isDirty()) return false
    try {
      await entriesApi.commit(entryId, CLIENT_ID)
      clearTimers()
      setCheckout({ kind: 'loading' }) // no longer ours; stop autosaving
      return true
    } catch (err) {
      // Taken over or deleted meanwhile: nothing of ours left to commit.
      if (conflictOf(err) || errorStatus(err) === 404) return true
      setStatus('failed')
      setError(getApiErrorMessage(err, 'Failed to save.'))
      return false
    }
  }, [entryId, flush, isDirty, setCheckout, setStatus])

  /** Take the checkout from whoever holds it and load their latest work. */
  const takeOver = useCallback(async () => {
    clearTimers()
    setStatus('saved')
    setError('')
    await acquire(true, true)
  }, [acquire, setStatus])

  /** View the committed copy without checking out. */
  const openReadOnly = useCallback(async () => {
    if (!entryId) return
    clearTimers()
    try {
      const res = await entriesApi.get(entryId)
      setCheckout({ kind: 'readonly' })
      onLoadRef.current(res.data, false)
    } catch (err) {
      setCheckout(errorStatus(err) === 404
        ? { kind: 'deleted' }
        : { kind: 'error', message: getApiErrorMessage(err, 'Failed to open the entry.') })
    }
  }, [entryId, setCheckout])

  // Check out on open
  useEffect(() => {
    void acquire(false, true)
    return clearTimers
  }, [acquire])

  // Back in view: learn about a takeover before typing into a doomed editor.
  // (Hiding the window does nothing - the server's idle commit covers it.)
  useEffect(() => {
    if (!entryId) return
    const onVisible = () => {
      if (document.visibilityState !== 'visible' || checkoutRef.current.kind !== 'held') return
      entriesApi.getCheckout(entryId).then((res) => {
        const holder = res.data.holder
        if (holder && holder.client_id !== CLIENT_ID && checkoutRef.current.kind === 'held') {
          clearTimers()
          setCheckout({ kind: 'taken', holder })
        }
      }).catch((err) => {
        if (errorStatus(err) === 404) setCheckout({ kind: 'deleted' })
      })
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [entryId, setCheckout])

  // Tab close / reload: send the last changes and commit, with keepalive so
  // the requests outlive the page. If the commit never arrives, the server's
  // idle commit catches it.
  const released = useRef(false)
  useEffect(() => {
    if (!entryId) return
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (checkoutRef.current.kind !== 'held') return
      const json = isDirty() ? currentJson() : null
      const unsaveable = json !== null && json.length > KEEPALIVE_MAX_BYTES
      if (statusRef.current === 'failed' || statusRef.current === 'retrying' || unsaveable) {
        if (unsaveable) void flush() // too big for keepalive: save normally if they stay
        e.preventDefault()
        e.returnValue = '' // legacy browsers need this to show the prompt
      }
    }
    const onPageHide = () => {
      if (checkoutRef.current.kind !== 'held') return
      const base = api.defaults.baseURL ?? ''
      const token = useAuthStore.getState().token
      const headers = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }
      const sendCommit = () =>
        fetch(`${base}/entries/${entryId}/commit`, {
          method: 'POST', keepalive: true, headers, body: JSON.stringify({ client_id: CLIENT_ID }),
        })
      const payload = isDirty() ? getPayloadRef.current() : null
      const body = payload
        ? JSON.stringify({ ...payload, client_id: CLIENT_ID, rev: ++revRef.current })
        : null
      if (body && body.length <= KEEPALIVE_MAX_BYTES) {
        fetch(`${base}/entries/${entryId}/draft`, {
          method: 'PUT', keepalive: true, headers, body,
        }).then(sendCommit).catch(() => {})
      } else {
        sendCommit().catch(() => {})
      }
      released.current = true
      setCheckout({ kind: 'loading' })
    }
    // Restored from the back/forward cache after pagehide committed: edit on.
    const onPageShow = (e: PageTransitionEvent) => {
      if (!e.persisted || !released.current) return
      released.current = false
      void acquire(false, false)
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    window.addEventListener('pagehide', onPageHide)
    window.addEventListener('pageshow', onPageShow)
    return () => {
      window.removeEventListener('beforeunload', onBeforeUnload)
      window.removeEventListener('pagehide', onPageHide)
      window.removeEventListener('pageshow', onPageShow)
    }
  }, [entryId, acquire, flush, isDirty, setCheckout])

  return {
    checkout,
    status,
    error,
    notifyChange,
    markBaseline,
    saveNow,
    retry,
    commit,
    takeOver,
    openReadOnly,
    isDirty,
  }
}
