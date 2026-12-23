# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

CodexJ is a self-hosted journaling app packaged as a standalone desktop executable. The backend is a FastAPI + SQLite app; the frontend is React + TypeScript + Vite. In production, PyInstaller bundles both into a single `CodexJ.exe` that uses pywebview for the native window. In development they run as separate processes.

## Commands

All commands assume the project root is `D:\projects\CodexJ` (or repo root on other systems).

### Backend

```powershell
# Activate the venv (PowerShell)
.\.venv\Scripts\Activate.ps1

# Run the dev server (hot-reload via fastapi dev)
fastapi dev src/backend/main.py --port 8128

# Run all tests
pytest

# Run a single test file
pytest tests/test_entries.py

# Run a single test by name
pytest tests/test_entries.py -k "test_create_entry"
```

`pytest` is configured in `pyproject.toml` with `pythonpath = ["src"]`, so imports resolve from `src/`.

### Database migrations (Alembic)

`alembic.ini` is in the repo root; run all commands from there.

```powershell
# Apply all pending migrations
alembic upgrade head

# Stamp an existing DB that pre-dates Alembic (run once, then upgrade head)
alembic stamp b1e3c8d2a9f1

# Generate a new migration from ORM model changes
alembic revision --autogenerate -m "short description"

# Roll back one migration
alembic downgrade -1
```

`render_as_batch=True` is set in `env.py` because SQLite does not support `ALTER TABLE … ADD COLUMN` in all cases.

### Frontend

The frontend imports the suite's shared brand styles from the `brand-common` git submodule
at the repo root (https://github.com/TheKrakeninKSP/brand-common). Clone with
`git clone --recurse-submodules`, or run `git submodule update --init` after a plain clone
or after a pull that moved the submodule; the build fails without it.

```powershell
cd src/frontend
npm install       # first time only
npm run dev       # dev server at http://localhost:5298
npm run build     # compile to src/frontend/dist/
npm run lint      # ESLint (zero max-warnings)
```

### Distribution build

```powershell
# From repo root — builds frontend, then PyInstaller bundle
python build.py

# Clean previous artifacts first
python build.py --clean
```

Output: `dist/CodexJ_v{VERSION}/CodexJ.exe`

### Headless server deployment (Linux daemon)

For running CodexJ on a Linux box as a background service (no native window), rather than
the pywebview-wrapped desktop build:

```bash
# Build the frontend and fetch helper binaries (singlefile, fpcalc, ffmpeg/ffprobe, deno) for this platform -
# skips build_config.py and PyInstaller entirely
python build.py --server

# Set up the venv (on the target Linux host)
python -m venv .venv
.venv/bin/pip install -r requirements.txt

# Configure secrets the same way as dev: a .env at the repo root with
# JWT_SECRET / JWT_ALGORITHM / JWT_EXPIRE_DAYS (see env var table below).
# Optionally set CODEXJ_HOST / CODEXJ_PORT (default 0.0.0.0:8128).

# Run directly:
cd src && python -m backend.serve

# Or install packaging/codexj.service as a systemd unit for daemonized, auto-restarting operation.
# This copies the units (codexj.service + codexj-backup.service/.timer) to /etc/systemd/system
# (if changed), syncs the brand-common submodule (git submodule update --init, as the service
# user), updates Python deps (.venv pip install -r requirements.txt, then pip install -U
# "yt-dlp[default]" - yt-dlp is deliberately unpinned so every deploy takes the latest - as the service
# user), rebuilds the frontend (build.py --server, as the service user - the built
# bundle is gitignored, so a restart alone serves the stale UI), reloads, enables, and
# restarts the server and backup timer; re-run after every pull (--no-build skips the rebuild):
bash packaging/install_service.sh
```

`src/backend/serve.py` reuses the same FastAPI app as the desktop build (same routes, same
`run_migrations()` startup, same SQLite DB/media/dumps layout next to wherever the process
runs from) - it just runs uvicorn directly instead of wrapping it in a pywebview window.
For backups, `python -m backend.snapshot` (`utils/db_backup.py`) writes a consistent
`VACUUM INTO` snapshot of the DB to `backup/codexj.db` (only the latest is kept), for restic to
pick up along with `media/`. It runs daily via `packaging/codexj-backup.timer` - the app itself
never schedules it. See `RESTIC-README.md`.

Admin accounts (who can open the `/admin` dashboard: user count, per-user storage, last
login) are granted only from the CLI - no API route can set `is_admin`:

```bash
cd src && python -m backend.admin list
cd src && python -m backend.admin promote <username>   # or: demote <username>
```

`requirements.txt` lists only the runtime deps needed to run from source (no pywebview,
PyInstaller, or other desktop-only packages).

## Architecture

### Dev vs. production mode

`src/backend/utils/addressing.py:is_dev_env()` returns `True` when not running as a frozen PyInstaller bundle. This gates:
- CORS middleware (only added in dev, because prod serves the built frontend from the same origin)
- JWT config source (`.env` in dev vs. embedded `build_config` module in prod)
- Resource path resolution (`get_resource_path` uses `sys._MEIPASS` in prod)

The frontend at `src/frontend/src/services/api.ts` reads `VITE_API_URL` (defaults to `http://localhost:8128`).

### Backend layers

```
src/backend/
  main.py            — FastAPI app factory; mounts routers and static files
  constants.py       — All file paths (MEDIA_PATH, DUMPS_PATH, SQLITE_DB_URL), table names, and length limits
  type_defs.py       — Shared types: id_type (UUID str), MediaStatus, MediaType, ExportStatus, ImportStatus
  globalvar.py       — IS_SESSION_PRIVILEGED (module-level singleton flag for sudo mode)
  settings.py        — ColorTheme enum
  database/
    structural.py    — SQLAlchemy ORM models + engine + init_db(); also defines Session
    querying.py      — All DB queries as plain functions (one session per call, expire_on_commit=False)
  models/            — Pydantic request/response schemas (separate from ORM models)
  routes/            — One file per resource (auth, admin, workspaces, journals, entries, tags, media, webpages, music, data_management, help)
  utils/
    auth.py          — JWT helpers, get_current_user dependency, assert_workspace_owner / assert_journal_access
    data_management.py — Encrypted export/import, recursive delete helpers (recursive_delete_*)
    entry_utils.py   — Quill Delta parsing: extract_media_refs, remap_entry_links
    addressing.py    — Path resolution (dev vs. frozen)
    music_media.py / music_lookup.py — AcoustID fingerprinting + MusicBrainz lookup (async background tasks)
    webpage_media.py / webpage_archiver.py — SingleFile-based webpage archiving (async background tasks)
    youtube_audio.py — yt-dlp "ytsearch1: -x" download for song tagging (POST /music/download); needs ffmpeg + deno: bundled copies fetched by build.py (constants.FFMPEG / DENO), else PATH
```

### Database

SQLite. The DB file lives at `<project_root>/codexj.db` (resolved by `constants.SQLITE_DB_URL`). Schema is created by `init_db()` (called at app startup via `lifespan`).

**JSON-in-columns pattern:** several `EntryModel` columns store JSON strings — `tags` (`list[str]`), `body` (Quill Delta object), `custom_metadata` (`list[MetadataField]`), `theme` (`EntryTheme`), and `media_refs` (`list[str]`). The `querying.py` functions handle serialisation/deserialisation. Full-text search over `body` and `custom_metadata` uses SQLite `ILIKE` on the raw JSON string.

**Ownership chain:** `Media → Entry → Journal → Workspace → User`. Auth helpers in `utils/auth.py` enforce this chain by walking it and returning 403/404 as appropriate.

**Binning journals/workspaces.** Deleting a journal or workspace never hard-deletes: its live entries are soft-deleted with `binned_with_container=True` and the container gets `deleted_at` set, staying as a hidden placeholder so binned entries still resolve their owner through the chain (bin list, purge, media deletion, Trim Media, export all rely on that). A container with nothing in it is removed outright, and `cleanup_binned_containers()` removes a binned journal (then workspace) once the last entry leaves it. `restore_binned_journal()` un-bins the journal, its workspace if binned, and the entries flagged `binned_with_container`. `assert_journal_access` / `assert_workspace_owner` reject binned containers (404) unless `allow_deleted=True` (bin operations only); `get_journals_by_workspace_id` / `get_workspaces_by_user_id` skip them unless `include_deleted=True`. Only account shred (`recursive_delete_*(hard=True)`) hard-deletes. Export/import carry `deleted_at`; import's skip-by-name matching only pairs live with live.

**Editing = checkout → autosaved draft → commit.** The editor never writes the entry row directly. `POST /entries/{id}/checkout` creates an `EntryDraftModel` row (one per entry, a copy of the entry plus `client_id`/`client_label` of the holder, a per-page-load id from `utils/clientIdentity.ts`); a second client gets 409 `checked_out` unless it passes `force` (which commits the old holder's draft first). `PUT /entries/{id}/draft` autosaves the full state; each save carries an increasing `rev` and the server ignores one not newer than the last applied, so out-of-order requests can't regress text; a non-holder gets 409 `checkout_lost`. `POST /entries/{id}/commit` copies the draft onto the entry, records an `EntryVersionModel` (a full snapshot: body, tags, media_refs, name, custom_metadata, theme, date_created, timezone - NULL on versions from before migration 0008) when the `track-versions` flag is on and any of those changed, and deletes the draft, releasing the checkout. `utils/draft_sweeper.py` (started in `lifespan`) commits drafts idle for 5 minutes. Binning an entry and exporting commit drafts first; Trim Media, `entry_references_media()` and storage stats include drafts. Readers, search and lists only ever see the committed entry. Frontend: `hooks/useEntryAutosave.ts` (debounce 1.5 s / max 10 s, `saveNow()` for media actions, retries with backoff, keepalive save+commit on tab close); `EntryEditor` commits through a `useBlocker` on every navigation away (hence the data router in `App.tsx`). Tests use `tests/conftest.py:save_entry()` to do checkout+draft+commit in one call.

**Tags are per-user.** `EntryModel.tags` stores tag *names*; `TagModel` rows (`user_id`, `name`, unique per user) only back the editor's suggestions via `GET /tags`. Any path that writes entry tags calls `ensure_user_tags(user_id, names)` (entry create/update, export, import), and `recursive_delete_user` deletes the user's tags. Never query tags without a `user_id`.

### Authentication & privileged mode

JWT Bearer tokens. `get_current_user` is a FastAPI dependency injected into every protected route. "Sudo mode" is a process-level flag (`globalvar.IS_SESSION_PRIVILEGED`) toggled via `/auth/privileged` — not per-request state. Routes that require it call `require_privileged_mode()` as a dependency.

Admin is a separate, per-user role: `UserModel.is_admin`, checked by the `require_admin` dependency (used by `routes/admin.py`). It is set only via `python -m backend.admin promote|demote`. `UserModel.last_login_at` is stamped by `record_user_login()` on login, unlock, and both register paths (not on every request: tokens live `JWT_EXPIRE_DAYS`). The frontend learns the role from `GET /auth/me` into `authStore.isAdmin` (not persisted).

### Frontend

React Router v7 SPA. Route layout:
- `/login`, `/register` — public
- `/*` — wrapped in `RequireAuth` → `AppLayout` (sidebar + outlet)
  - `/` → `WorkspaceOverview`
  - `/journals/:journalId` → `JournalView`
  - `/entries/:entryId` → `EntryReader`
  - `/entries/:entryId/edit` → `EntryEditor`
  - `/bin`, `/help`
  - `/admin` → `AdminDashboard` (redirects home unless `isAdmin`)

**Mini player.** `components/MiniPlayer.tsx` (in `AppLayout`) watches every `<audio>`/`<video>`: one torn down mid-play by a route change resumes in a floating `MediaCard`; once the page shows an element with the same src it hands playback back (`utils/mediaHandoff.ts` lets the reader's background autoplay stand aside). Hand-off is skipped when `editorPrefsStore.continuePlayback` is off (Settings), and opening an entry's editor stops all playback (no hand-off, open card closes). The reader shows a hidden-from-body background track as a `MediaCard` in the title header.

**Settings.** `components/SettingsModal.tsx`, opened from the sidebar's Settings row: theme (also saved to the account via `authApi.updatePreferences`), reader/editor width, keep-playing and sticky toolbar (`editorPrefsStore`, persisted locally).

State is managed with Zustand stores (`authStore`, `themeStore`, `workspaceStore`, `editorPrefsStore`). `authStore` persists token/username to `localStorage` (key `codexj-auth`) but excludes `isPrivilegedMode`. All API calls go through the single Axios instance in `services/api.ts`, which attaches the Bearer token and auto-logs out on 401.

**Brand styles live in `brand-common/`, not here.** Design tokens for all themes (`styles/tokens.css`), the base stylesheet with `.btn`/`.input`/`.label`/`.paper`/`.card-btn` (`styles/base.css`), the theme catalog + `applyTheme()` (`ts/theme.ts`), `readableTextColor()` (`ts/contrast.ts`), and the suite style guide (`STYLE_GUIDE.md`) are shared with the other apps in the suite. `src/frontend/src/styles/global.css` only `@import`s them (CodexJ-only global rules go below the imports), and `src/theme.ts` re-exports `ts/theme.ts`. To change a token or shared class, edit it in the submodule (`git switch main` there first), push brand-common, then commit the submodule bump here. `vite.config.ts` `server.fs.allow` lets the dev server read the submodule. The backend's `settings.ColorTheme` still duplicates the theme names.

### Media

Uploaded files are stored under `media/<user_id>/<uuid>.<ext>`. The path is served as a static mount at `/media` by FastAPI. `MediaModel.stored_filename` is the bare `<uuid>.<ext>`; the full URL is reconstructed from the user's id. Orphaned media cleanup uses `entry_references_media()` to check whether an entry's `media_refs` JSON still contains a URL before deleting the file.

### Export / import

Encrypted with `cryptography.fernet`. The encryption key is derived from the user's `hashkey` via HKDF (see `utils/data_management.derive_dump_key`). Dumps bundle all workspaces, journals, entries, media files, and tags. Import supports merging into an existing account with full ID remapping (`remap_entry_links` rewrites Quill Delta link attributes).

## Testing

Tests use `pytest-asyncio` with an in-process `httpx.AsyncClient` (ASGI transport). The test DB is a separate SQLite file (`codexj-test.db`) created by overriding `backend.constants.SQLITE_DB_URL` before any import of the database modules. `conftest.py` tears the file down after the session.

Key fixtures in `tests/conftest.py`:
- `client` / `alternate_user_client` — bypass auth via `dependency_overrides[get_current_user]`
- `make_workspace`, `make_journal`, `make_entry` — composable, each cleans up after itself
- `enable_privileged_mode` — sets the global flag for the duration of the test
- `stub_music_lookup` (autouse) — patches `identify_song` to `None` to keep tests offline

## Environment variables (backend `.env`)

| Variable | Default | Notes |
|---|---|---|
| `JWT_SECRET` | — | Required in dev |
| `JWT_ALGORITHM` | `HS256` | |
| `JWT_EXPIRE_DAYS` | `7` | |
| `CODEXJ_BROWSER_PATH` | — | Path to Chrome/Edge for webpage archiving |
| `CODEXJ_YTDLP_PROXY` | — | Proxy for yt-dlp only (e.g. `socks5://127.0.0.1:40000`, Cloudflare WARP in proxy mode) when YouTube has flagged the server's IP ("confirm you're not a bot") |

The `DB_NAME` and `MONGODB_URI` variables in `.env.example` are leftover from the old MongoDB era and are not used — the database is now SQLite, configured entirely by `constants.SQLITE_DB_URL`.
