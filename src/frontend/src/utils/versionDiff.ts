import type { Entry, EntryTheme, EntryVersion, MetadataField } from '../services/api'

export const TRACK_VERSIONS_KEY = 'track-versions'

// ── Full snapshots ────────────────────────────────────────────────────────────
// Versions now record the whole entry (name, metadata, theme, date, timezone).
// Ones recorded before that only have body, tags and media; their other fields
// are null, meaning "not recorded" - never compared or shown as changes.

/** Whether the version records every field (custom_metadata is always a list then). */
export function versionHasFullSnapshot(version: EntryVersion): boolean {
  return Array.isArray(version.custom_metadata)
}

/** The entry as it was at `version`, for replaying it in the reader. Fields an
 *  older version didn't record come from the current entry. */
export function versionAsEntry(current: Entry, version: EntryVersion): Entry {
  const full = versionHasFullSnapshot(version)
  return {
    ...current,
    body: version.body as string,
    tags: version.tags,
    media_refs: version.media_refs,
    ...(full && {
      name: version.name ?? '',
      custom_metadata: version.custom_metadata ?? [],
      theme: version.theme ?? null,
      date_created: version.date_created ?? current.date_created,
      timezone: version.timezone ?? current.timezone,
    }),
  }
}

export type VersionChange =
  | { kind: 'name'; from: string; to: string }
  | { kind: 'tags'; added: string[]; removed: string[] }
  | { kind: 'color'; label: string; from: string | null; to: string | null }
  | { kind: 'audio'; change: 'added' | 'removed' | 'changed' }
  | { kind: 'audioStart'; from: number | null; to: number | null }
  | { kind: 'metadata'; added: string[]; removed: string[]; changed: string[] }
  | { kind: 'date'; from: string | null; to: string | null }

function themeOf(version: EntryVersion): EntryTheme {
  return version.theme ?? {}
}

/** What changed from `prev` to `version`, beyond the body text and media (shown
 *  separately). Only fields both versions recorded are compared. */
export function describeVersionChanges(
  version: EntryVersion,
  prev: EntryVersion | null,
): VersionChange[] {
  if (!prev) return []
  const changes: VersionChange[] = []

  const addedTags = version.tags.filter((t) => !prev.tags.includes(t))
  const removedTags = prev.tags.filter((t) => !version.tags.includes(t))
  if (addedTags.length || removedTags.length) {
    changes.push({ kind: 'tags', added: addedTags, removed: removedTags })
  }

  if (!versionHasFullSnapshot(version) || !versionHasFullSnapshot(prev)) return changes

  if ((version.name ?? '') !== (prev.name ?? '')) {
    changes.push({ kind: 'name', from: prev.name ?? '', to: version.name ?? '' })
  }

  const [now, before] = [themeOf(version), themeOf(prev)]
  if ((now.bg_color ?? null) !== (before.bg_color ?? null)) {
    changes.push({ kind: 'color', label: 'Background', from: before.bg_color ?? null, to: now.bg_color ?? null })
  }
  if ((now.font_color ?? null) !== (before.font_color ?? null)) {
    changes.push({ kind: 'color', label: 'Text colour', from: before.font_color ?? null, to: now.font_color ?? null })
  }
  if ((now.audio ?? null) !== (before.audio ?? null)) {
    changes.push({
      kind: 'audio',
      change: !before.audio ? 'added' : !now.audio ? 'removed' : 'changed',
    })
  } else if ((now.audio_start ?? null) !== (before.audio_start ?? null)) {
    changes.push({ kind: 'audioStart', from: before.audio_start ?? null, to: now.audio_start ?? null })
  }

  const meta = new Map((version.custom_metadata ?? []).map((m) => [m.key, m.value]))
  const prevMeta = new Map((prev.custom_metadata ?? []).map((m) => [m.key, m.value]))
  const added = [...meta.keys()].filter((k) => !prevMeta.has(k))
  const removed = [...prevMeta.keys()].filter((k) => !meta.has(k))
  const changed = [...meta.keys()].filter((k) => prevMeta.has(k) && prevMeta.get(k) !== meta.get(k))
  if (added.length || removed.length || changed.length) {
    changes.push({ kind: 'metadata', added, removed, changed })
  }

  const time = (iso: string | null | undefined) => (iso ? new Date(iso).getTime() : null)
  if (time(version.date_created) !== time(prev.date_created)) {
    changes.push({ kind: 'date', from: prev.date_created ?? null, to: version.date_created ?? null })
  }
  return changes
}

function isTruthy(value: string): boolean {
  return ['true', '1', 'yes'].includes(value.toLowerCase())
}

export function hasTrackVersionsFlag(metadata: MetadataField[]): boolean {
  const field = metadata.find((m) => m.key === TRACK_VERSIONS_KEY)
  return field ? isTruthy(field.value) : false
}

export function setTrackVersionsFlag(
  metadata: MetadataField[],
  enabled: boolean,
): MetadataField[] {
  const without = metadata.filter((m) => m.key !== TRACK_VERSIONS_KEY)
  return enabled ? [...without, { key: TRACK_VERSIONS_KEY, value: 'true' }] : without
}

// ── HTML → plain text ─────────────────────────────────────────────────────────

const BLOCK_TAG_RE = /<\/?(p|div|h[1-6]|li|ul|ol|blockquote|pre|br|hr|tr|td|th)[^>]*>/gi
const TAG_RE = /<[^>]+>/g
const ENTITY_MAP: Record<string, string> = { '&nbsp;': ' ', '&lt;': '<', '&gt;': '>', '&amp;': '&', '&quot;': '"', '&#39;': "'" }

export function extractTextFromHtml(html: unknown): string {
  if (typeof html !== 'string' || !html) return ''
  return html
    .replace(BLOCK_TAG_RE, ' ')
    .replace(TAG_RE, '')
    .replace(/&\w+;|&#\d+;/g, (e) => ENTITY_MAP[e] ?? ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

// ── Word-level diff (LCS-based) ───────────────────────────────────────────────

export type DiffType = 'equal' | 'added' | 'removed'
export interface DiffPart { type: DiffType; text: string }

function tokenize(text: string): string[] {
  // Split on whitespace boundaries, keeping the whitespace as part of preceding token
  return text.split(/(\s+)/).filter(Boolean)
}

function lcs(a: string[], b: string[]): number[][] {
  const m = a.length
  const n = b.length
  const dp: number[][] = Array.from({ length: m + 1 }, () => new Array(n + 1).fill(0))
  for (let i = 1; i <= m; i++) {
    for (let j = 1; j <= n; j++) {
      dp[i][j] = a[i - 1] === b[j - 1] ? dp[i - 1][j - 1] + 1 : Math.max(dp[i - 1][j], dp[i][j - 1])
    }
  }
  return dp
}

export function computeWordDiff(before: string, after: string): DiffPart[] {
  const a = tokenize(before)
  const b = tokenize(after)

  if (a.length === 0 && b.length === 0) return []
  if (a.length === 0) return [{ type: 'added', text: after }]
  if (b.length === 0) return [{ type: 'removed', text: before }]

  const dp = lcs(a, b)
  const parts: DiffPart[] = []

  let i = a.length
  let j = b.length
  const ops: Array<[DiffType, string]> = []

  while (i > 0 || j > 0) {
    if (i > 0 && j > 0 && a[i - 1] === b[j - 1]) {
      ops.push(['equal', a[i - 1]])
      i--; j--
    } else if (j > 0 && (i === 0 || dp[i][j - 1] >= dp[i - 1][j])) {
      ops.push(['added', b[j - 1]])
      j--
    } else {
      ops.push(['removed', a[i - 1]])
      i--
    }
  }

  ops.reverse()

  // Merge consecutive same-type ops
  for (const [type, text] of ops) {
    const last = parts[parts.length - 1]
    if (last && last.type === type) {
      last.text += text
    } else {
      parts.push({ type, text })
    }
  }

  return parts
}
