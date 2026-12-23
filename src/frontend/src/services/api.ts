import axios from 'axios'
import { useAuthStore } from '../stores/authStore'

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL ?? 'http://localhost:8128',
})

api.interceptors.request.use((config) => {
  const token = useAuthStore.getState().token
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

api.interceptors.response.use(
  (res) => res,
  (err) => {
    if (err.response?.status === 401) {
      useAuthStore.getState().logout()
    }
    return Promise.reject(err)
  },
)

export default api

// ── Typed helpers ─────────────────────────────────────────────────────────────

export const authApi = {
  register: (username: string, password: string) =>
    api.post<{ access_token: string; token_type: string; hashkey: string }>(
      '/auth/register',
      { username, password },
    ),
  login: (username: string, password: string) =>
    api.post<{ access_token: string; token_type: string }>('/auth/login', {
      username,
      password,
    }),
  unlock: (username: string, hashkey: string) =>
    api.post<{ access_token: string; token_type: string }>('/auth/unlock', {
      username,
      hashkey,
    }),
  enablePrivilegedMode: (password: string) =>
    api.post<{ access_token: string; token_type: string }>('/auth/privileged', {
      password,
    }),
  disablePrivilegedMode: () =>
    api.post<{ access_token: string; token_type: string }>('/auth/privileged/disable'),
  getPrivilegedStatus: () => api.get<{ is_privileged: boolean }>('/auth/privileged'),
  me: () => api.get<CurrentUser>('/auth/me'),
  myStats: () => api.get<AccountStats>('/auth/me/stats'),
  getPreferences: () => api.get<UserPreferences>('/auth/preferences'),
  updatePreferences: (preferences: UserPreferences) =>
    api.patch<UserPreferences>('/auth/preferences', preferences),
  delete: () => api.delete<{ status: string; message: string }>('/auth/delete'),
  registerWithImport: (hashkey: string, file: File) => {
    const form = new FormData()
    form.append('hashkey', hashkey)
    form.append('file', file)
    return api.post<RegisterWithImportResponse>('/auth/register-with-import', form)
  },
}

export const workspacesApi = {
  list: () => api.get<Workspace[]>('/workspaces'),
  create: (name: string) => api.post<Workspace>('/workspaces', { name }),
  update: (id: string, name: string) =>
    api.patch<Workspace>(`/workspaces/${id}`, { name }),
  remove: (id: string) => api.delete(`/workspaces/${id}`),
}

export const journalsApi = {
  list: (workspaceId: string) =>
    api.get<Journal[]>(`/workspaces/${workspaceId}/journals`),
  create: (workspaceId: string, name: string, description?: string) =>
    api.post<Journal>(`/workspaces/${workspaceId}/journals`, {
      name,
      description,
    }),
  update: (
    workspaceId: string,
    journalId: string,
    data: Partial<{ name: string; description: string }>,
  ) => api.patch<Journal>(`/workspaces/${workspaceId}/journals/${journalId}`, data),
  move: (workspaceId: string, journalId: string, destWorkspaceId: string) =>
    api.patch<Journal>(`/workspaces/${workspaceId}/journals/${journalId}/move`, {
      workspace_id: destWorkspaceId,
    }),
  remove: (workspaceId: string, journalId: string) =>
    api.delete(`/workspaces/${workspaceId}/journals/${journalId}`),
  restore: (workspaceId: string, journalId: string) =>
    api.post<JournalRestoreResponse>(`/workspaces/${workspaceId}/journals/${journalId}/restore`),
}

/** Tell the sidebar an entry write may have changed which journal was modified
 *  last (journals are listed most recently modified first). */
export const JOURNALS_CHANGED_EVENT = 'codexj-journals-changed'
function notifyJournalsChanged<T>(response: T): T {
  window.dispatchEvent(new Event(JOURNALS_CHANGED_EVENT))
  return response
}

export const entriesApi = {
  list: (journalId: string) =>
    api.get<Entry[]>(`/journals/${journalId}/entries`),
  create: (journalId: string, data: EntryCreate) =>
    api.post<Entry>(`/journals/${journalId}/entries`, data).then(notifyJournalsChanged),
  get: (id: string) => api.get<Entry>(`/entries/${id}`),
  // Editing: check out -> autosave into the draft -> commit (see useEntryAutosave)
  checkout: (id: string, data: EntryCheckoutRequest) =>
    api.post<EntryCheckout>(`/entries/${id}/checkout`, data),
  getCheckout: (id: string) => api.get<EntryCheckoutStatus>(`/entries/${id}/checkout`),
  saveDraft: (id: string, data: EntryDraftSave) =>
    api.put<EntryDraftSaveResult>(`/entries/${id}/draft`, data),
  commit: (id: string, clientId: string) =>
    api.post<Entry>(`/entries/${id}/commit`, { client_id: clientId }).then(notifyJournalsChanged),
  remove: (id: string) => api.delete(`/entries/${id}`).then(notifyJournalsChanged),
  countDeleted: () => api.get<BinCountResponse>('/entries/bin/count'),
  listDeleted: () => api.get<BinEntry[]>('/entries/bin'),
  restore: (id: string, data: EntryRestoreRequest) =>
    api.post<Entry>(`/entries/${id}/restore`, data).then(notifyJournalsChanged),
  purge: (id: string) => api.delete(`/entries/${id}/purge`),
  move: (id: string, journalId: string) =>
    api.patch<Entry>(`/entries/${id}/move`, { journal_id: journalId }).then(notifyJournalsChanged),
  search: ({ limit, offset, ...filter }: EntrySearchParams) =>
    api.post<Entry[]>('/entries/search', filter, { params: { limit, offset } }),
  listVersions: (entryId: string) =>
    api.get<EntryVersion[]>(`/entries/${entryId}/versions`),
  getVersion: (entryId: string, versionId: string) =>
    api.get<EntryVersion>(`/entries/${entryId}/versions/${versionId}`),
}

export const tagsApi = {
  list: () =>
    api.get<Tag[]>(`/tags`),
  create: (name: string) => api.post<Tag>('/tags', { name }),
}

export interface MusicInfo {
  title: string
  artist: string
  album: string
  year: string
  mbid: string
  cover_art_base64?: string
}

export interface MusicSearchResult {
  title: string
  artist: string
  album: string
  year: string
  mbid: string
  release_mbid: string | null
}

export interface MusicDownloadRequest {
  entry_id: string
  title: string
  artist?: string
  album?: string
  year?: string
  mbid?: string | null
  release_mbid?: string | null
}

export const musicApi = {
  search: (q: string, artist?: string) =>
    api.get<MusicSearchResult[]>('/music/search', {
      params: artist ? { q, artist } : { q },
    }),
  // Queues a server-side download (yt-dlp) of the top YouTube result's audio. Returns the
  // pending audio media at once; poll mediaApi.getStatus until it completes or fails.
  download: (payload: MusicDownloadRequest) =>
    api.post<MediaRecord>('/music/download', payload),
}

export interface MediaRecord {
  id: string
  resource_path: string
  stored_filename: string
  media_type: string
  original_filename: string
  file_size: number
  created_at: string
  status: 'pending' | 'completed' | 'failed'
  error_message: string | null
  custom_metadata: Record<string, unknown> | null
}

export const mediaApi = {
  upload: (entry_id: string, file: File) => {
    const form = new FormData()
    form.append('entry_id', entry_id)
    form.append('file', file)
    return api.post<MediaRecord>(
      '/media/upload',
      form,
    )
  },
  importWebpageArchive: (entry_id: string, file: File) => {
    const form = new FormData()
    form.append('entry_id', entry_id)
    form.append('file', file)
    return api.post<MediaRecord>(
      '/media/upload-webpage-archive',
      form,
    )
  },
  saveWebpage: (entry_id: string, url: string) =>
    api.post<MediaRecord>('/media/save-webpage', { url }, { params: { entry_id } }),
  getStatus: (mediaId: string) => api.get<MediaRecord>(`/media/${mediaId}`),
  trim: () =>
    api.post<{
      status: string
      deleted_count: number
      scanned_count: number
      deleted_media_count: number
      scanned_media_count: number
    }>(
      '/media/trim',
    ),
  identifyMusic: (mediaId: string, force = false) =>
    api.post<MediaRecord>(`/media/${mediaId}/identify-music`, null, {
      params: force ? { force: true } : {},
    }),
}

export const appApi = {
  version: () => api.get<{ version: string }>('/version'),
}

export const adminApi = {
  overview: () => api.get<AdminOverview>('/admin/overview'),
}

export const dataManagementApi = {
  export: () =>
    api.post<ExportResponse>('/data-management/export'),
  download: (filename: string) =>
    api.get(`/data-management/export/download/${filename}`, {
      responseType: 'blob',
    }),
  importEncrypted: (
    file: File,
    hashkey: string,
    conflict_resolution = 'skip',
  ) => {
    const form = new FormData()
    form.append('file', file)
    form.append('hashkey', hashkey)
    form.append('conflict_resolution', conflict_resolution)
    return api.post<ImportResponse>('/data-management/import/encrypted', form)
  },
}

// ── Shared types ──────────────────────────────────────────────────────────────

export interface Workspace {
  id: string
  name: string
  created_at: string
}

export interface CurrentUser {
  username: string
  is_admin: boolean
}

export interface AccountStats {
  created_at: string
  workspace_count: number
  journal_count: number
  entry_count: number
  tag_count: number
  media_count: number
  media_bytes: number
  text_bytes: number
  total_bytes: number
}

export interface AdminUserStats {
  id: string
  username: string
  is_admin: boolean
  created_at: string
  last_login_at: string | null
  entry_count: number
  media_files: number
  media_bytes: number
  text_bytes: number
  total_bytes: number
}

export interface AdminOverview {
  user_count: number
  total_media_bytes: number
  total_text_bytes: number
  total_bytes: number
  users: AdminUserStats[]
}

export interface UserPreferences {
  theme: string
}

export interface Journal {
  id: string
  workspace_id: string
  name: string
  description?: string
  workspace_name?: string
  created_at: string
  updated_at?: string
}

export interface MetadataField {
  key: string
  value: string
}

export interface EntryTheme {
  bg_color?: string | null
  font_color?: string | null
  audio?: string | null
  audio_start?: number | null
}

export interface Entry {
  id: string
  journal_id: string
  tags: string[]
  name: string
  timezone?: string
  body: string
  custom_metadata: MetadataField[]
  theme?: EntryTheme | null
  media_refs: string[]
  date_created: string
  updated_at: string
  is_deleted: boolean
  deleted_at?: string | null
  deleted_from_workspace_id?: string | null
  deleted_from_journal_id?: string | null
}

/** A binned entry plus where it came from (GET /entries/bin). */
export interface BinEntry extends Entry {
  /** Binned because its journal/workspace was deleted, not on its own. */
  binned_with_container: boolean
  original_journal_name?: string | null
  /** The original journal's *current* workspace (it may have moved). */
  original_workspace_id?: string | null
  original_workspace_name?: string | null
  /** The original journal is itself in the Bin: restore the journal instead. */
  original_journal_deleted: boolean
}

export interface JournalRestoreResponse {
  journal: Journal
  workspace_restored: boolean
  entries_restored: number
}

export interface EntryRestoreRequest {
  workspace_id: string
  journal_id: string
}

export interface BinCountResponse {
  count: number
}

export interface EntryVersion {
  id: string
  entry_id: string
  created_at: string
  body: string | unknown
  tags: string[]
  media_refs: string[]
  // null on versions recorded before full snapshots ("not recorded")
  name?: string | null
  custom_metadata?: MetadataField[] | null
  theme?: EntryTheme | null
  date_created?: string | null
  timezone?: string | null
}

export interface EntryCreate {
  tags: string[]
  name?: string
  timezone?: string
  body: string
  custom_metadata: MetadataField[]
  date_created?: string
}

export interface EntryUpdate {
  tags?: string[]
  name?: string
  timezone?: string
  body?: string
  // Omitted fields are left unchanged; send an empty name to clear it.
  custom_metadata?: MetadataField[]
  theme?: EntryTheme | null
  date_created?: string
}

export interface EntryCheckoutRequest {
  client_id: string
  client_label?: string | null
  /** Take the checkout from another client (their draft is committed first). */
  force?: boolean
}

export interface EntryCheckoutHolder {
  client_id: string
  client_label?: string | null
  checked_out_at: string
  last_saved_at: string
}

export interface EntryCheckout {
  /** The working copy to edit (the draft). */
  entry: Entry
  rev: number
  holder: EntryCheckoutHolder
}

export interface EntryCheckoutStatus {
  holder: EntryCheckoutHolder | null
}

/** 409 detail from checkout (`checked_out`) and draft/commit (`checkout_lost`). */
export interface EntryCheckoutConflict {
  code: 'checked_out' | 'checkout_lost'
  holder: EntryCheckoutHolder | null
}

export interface EntryDraftSave extends EntryUpdate {
  client_id: string
  /** Increases with every save from this client; older ones are ignored. */
  rev: number
}

export interface EntryDraftSaveResult {
  rev: number
  saved_at: string
  stale: boolean
}

export type TagMode = 'all' | 'any'

export interface EntrySearchParams {
  q?: string
  name?: string
  journal_id?: string
  workspace_id?: string
  tags?: string[]
  tag_mode?: TagMode
  from_date?: string
  to_date?: string
  limit?: number
  offset?: number
}

export interface Tag {
  id: string
  name: string
  // entry_count: number
}

export interface ExportStatistics {
  workspaces_exported: number
  journals_exported: number
  entries_exported: number
  tags_exported: number
  media_exported: number
}

export interface ExportResponse {
  status: string
  statistics: ExportStatistics
  filename: string
  message?: string
  timestamp: string
}

export interface ImportResponse {
  status: string
  message: string
  workspaces_imported: number
  journals_imported: number
  entries_imported: number
  tags_imported: number
  skipped: number
  errors: string[]
}

export interface RegisterWithImportResponse {
  username: string
  access_token: string
  token_type: string
  import_result: { status: string }
}

