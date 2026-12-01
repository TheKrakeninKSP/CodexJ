"""Data management utilities - encryption, export, import operations"""

import base64
import json
import os
import re
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend.constants import APP_VERSION, DUMPS_PATH, MEDIA_PATH
from backend.database.querying import (
    commit_entry_draft,
    count_entries_in_journal,
    create_entry,
    create_entry_version,
    create_journal,
    create_media,
    create_tag,
    create_workspace,
    delete_entry_by_id,
    delete_journal_by_id,
    delete_media_by_id,
    delete_tags_by_user_id,
    delete_user_by_id,
    delete_workspace_by_id,
    ensure_user_tags,
    get_entries_by_journal_id,
    get_entry_by_id,
    get_journal_by_id,
    get_journals_by_workspace_id,
    get_media_by_entry_id,
    get_tag_by_name,
    get_user_by_username,
    get_workspace_by_id,
    get_workspaces_by_user_id,
    set_journal_deleted_at,
    set_workspace_deleted_at,
    update_entry,
    update_tag_created_at,
)
from backend.database.structural import (
    EntryModel,
    JournalModel,
    MediaModel,
    TagModel,
    WorkspaceModel,
)
from backend.models.data_management import UserDataDump
from backend.models.entry import EntryRestore, EntrySoftDelete, EntryUpdate
from backend.type_defs import id_type
from backend.utils.common import utcnow
from backend.utils.entry_utils import extract_media_refs, remap_entry_links
from backend.utils.media import build_media_url, delete_media_file, entry_media_refs

# Key Derivation
def derive_dump_key(hashkey: str, username: str) -> str:
    """Derive a Fernet-compatible key from the user's plaintext hashkey and username using HKDF."""
    kdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=username.encode("utf-8"),
        info=b"codexj-export-v1",
    )
    key_bytes = kdf.derive(hashkey.encode("utf-8"))
    return base64.urlsafe_b64encode(key_bytes).decode("utf-8")


# Encryption Functions
def get_fernet(secret_key: str) -> Optional[Fernet]:
    """Generate a Fernet cipher from the secret key."""
    try:
        key_bytes = secret_key.encode("utf-8").ljust(32, b"0")[:32]
        key = base64.urlsafe_b64encode(key_bytes)
        return Fernet(key)
    except Exception as e:
        sys.stderr.write(f"Error generating Fernet object: {e}\n")
        return None


def encrypt_data(data: str, secret_key: str) -> bytes:
    """Encrypt a string using the provided secret key."""
    f = get_fernet(secret_key)
    if f is None:
        raise ValueError("Failed to create encryption cipher")
    return f.encrypt(data.encode("utf-8"))


def decrypt_data(token: bytes, secret_key: str) -> Optional[str]:
    """Decrypt data using the provided secret key."""
    try:
        f = get_fernet(secret_key)
        if f is None:
            return None
        return f.decrypt(token).decode("utf-8")
    except InvalidToken:
        sys.stderr.write("Error: Invalid encryption key or corrupted file.\n")
        return None
    except Exception as e:
        sys.stderr.write(f"Error decrypting data: {e}\n")
        return None


async def soft_delete_entry(entry_id: id_type, *, with_container: bool = False) -> bool:
    """Move an entry to the bin. with_container marks it as binned because its
    journal/workspace was binned, so "Restore journal" brings it back."""
    try:
        # Commit any in-progress edit first: the bin shows committed content and
        # the checkout is released (the editor's next autosave gets 404).
        _, entry = commit_entry_draft(entry_id)
        if entry is None:
            return False
        journal = get_journal_by_id(entry.journal_id)
        if journal is None:
            return False
        soft_delete_object = EntrySoftDelete(
            is_deleted=True,
            deleted_from_workspace_id=journal.workspace_id,
            deleted_from_journal_id=journal.id,
            binned_with_container=with_container,
        )
        update_entry(entry_id, soft_delete_object)
        return True
    except Exception as e:
        sys.stderr.write(f"Error soft deleting entry {entry_id}: {e}\n")
        return False


async def recursive_delete_entry(entry_id: id_type, hard: bool = False) -> bool:
    try:
        if hard:
            linked_media = get_media_by_entry_id(entry_id)
            if linked_media:
                entry = get_entry_by_id(entry_id)
                journal = get_journal_by_id(entry.journal_id) if entry else None
                workspace = (
                    get_workspace_by_id(journal.workspace_id) if journal else None
                )
                for media in linked_media:
                    if workspace:
                        delete_media_file(workspace.user_id, media.stored_filename)
                    delete_media_by_id(media.id)
            delete_entry_by_id(entry_id)
            return True
        else:
            return await soft_delete_entry(entry_id)

    except Exception as e:
        sys.stderr.write(f"Error recursively deleting entry {entry_id}: {e}\n")
        return False


async def recursive_delete_journal(journal_id: id_type, hard: bool = False) -> bool:
    """Bin a journal: its live entries go to the bin and the journal is kept,
    hidden, as their home (removed outright if it ends up holding nothing).
    hard=True deletes the journal with its entries and media (account shred)."""
    try:
        for entry in get_entries_by_journal_id(journal_id):
            if hard:
                await recursive_delete_entry(entry.id, hard=True)
            elif not entry.is_deleted:
                await soft_delete_entry(entry.id, with_container=True)
        if hard or count_entries_in_journal(journal_id) == 0:
            delete_journal_by_id(journal_id)
        else:
            set_journal_deleted_at(journal_id, utcnow())
        return True
    except Exception as e:
        sys.stderr.write(f"Error recursively deleting journal {journal_id}: {e}\n")
        return False


async def recursive_delete_workspace(workspace_id: id_type, hard: bool = False) -> bool:
    """Bin a workspace: bins each live journal (see recursive_delete_journal)
    and keeps the workspace, hidden, while any binned journal remains in it.
    hard=True deletes everything in it, binned journals included."""
    try:
        for journal in get_journals_by_workspace_id(workspace_id, include_deleted=hard):
            await recursive_delete_journal(journal.id, hard=hard)
        if hard or not get_journals_by_workspace_id(workspace_id, include_deleted=True):
            delete_workspace_by_id(workspace_id)
        else:
            set_workspace_deleted_at(workspace_id, utcnow())
        return True
    except Exception as e:
        sys.stderr.write(f"Error recursively deleting workspace {workspace_id}: {e}\n")
        return False


def cleanup_binned_containers(journal_id: id_type) -> None:
    """Remove a binned journal once no entries point at it any more, then its
    workspace if that's binned and now holds no journals. Call after an entry
    leaves a journal (purge, or restore elsewhere)."""
    journal = get_journal_by_id(journal_id)
    if journal is None or journal.deleted_at is None:
        return
    if count_entries_in_journal(journal_id) > 0:
        return
    delete_journal_by_id(journal_id)
    workspace = get_workspace_by_id(journal.workspace_id)
    if (
        workspace is not None
        and workspace.deleted_at is not None
        and not get_journals_by_workspace_id(workspace.id, include_deleted=True)
    ):
        delete_workspace_by_id(workspace.id)


def restore_binned_journal(journal_id: id_type) -> int:
    """Un-bin a journal (and its workspace, if that was binned too) and restore
    the entries that were binned along with it. Entries binned individually
    beforehand stay in the bin. Returns how many entries were restored."""
    journal = get_journal_by_id(journal_id)
    if journal is None or journal.deleted_at is None:
        return 0
    workspace = get_workspace_by_id(journal.workspace_id)
    if workspace is not None and workspace.deleted_at is not None:
        set_workspace_deleted_at(workspace.id, None)
    set_journal_deleted_at(journal.id, None)
    restored = 0
    for entry in get_entries_by_journal_id(journal.id):
        if entry.is_deleted and entry.binned_with_container:
            update_entry(entry.id, EntryRestore(journal_id=journal.id))
            restored += 1
    return restored


async def recursive_delete_user(user_id: id_type) -> bool:
    try:
        linked_workspaces = get_workspaces_by_user_id(user_id, include_deleted=True)
        for workspace in linked_workspaces:
            await recursive_delete_workspace(workspace.id, hard=True)
        delete_tags_by_user_id(user_id)
        delete_user_by_id(user_id)
        return True
    except Exception as e:
        sys.stderr.write(f"Error recursively deleting user {user_id}: {e}\n")
        return False


# Dump File Management
def generate_dump_filename(username: str) -> str:
    """Generate a dump filename with timestamp."""
    now = datetime.now(timezone.utc)
    return f"codexj_dump_user[{username}]_{now.strftime('%Y%m%d_%H%M%S')}.bin"


def save_encrypted_dump(
    dump_data: UserDataDump, fernet_key: str, filename: str
) -> Tuple[bool, str]:
    """Save data as encrypted JSON to DUMPS_PATH.

    Writes a JSON wrapper: {"meta": {"user_id": ..., "version": ...}, "payload": <fernet token>}
    The meta section is unencrypted and contains the user_id needed to re-derive the key at import.
    """
    try:
        username = dump_data.user.username
        user_id = dump_data.user.id
        version = dump_data.version
        json_str = dump_data.model_dump_json()
        os.makedirs(DUMPS_PATH, exist_ok=True)
        user_dir = os.path.join(DUMPS_PATH, str(user_id))
        os.makedirs(user_dir, exist_ok=True)
        file_path = os.path.join(user_dir, filename)
        f = Fernet(fernet_key.encode("utf-8"))
        payload_token = f.encrypt(json_str.encode("utf-8")).decode("utf-8")
        wrapper = {
            "meta": {"username": username, "version": version},
            "payload": payload_token,
        }
        with open(file_path, "wb") as fp:
            fp.write(json.dumps(wrapper, ensure_ascii=False).encode("utf-8"))
        return True, file_path
    except Exception as e:
        sys.stderr.write(f"Error saving encrypted dump: {e}\n")
        return False, str(e)


def read_dump_meta(file_content: bytes) -> Optional[dict]:
    """Read the unencrypted meta section from a new-format dump without decrypting.

    Returns the meta dict (e.g. {"user_id": ..., "version": ...}) or None for old-format dumps.
    """
    try:
        wrapper = json.loads(file_content.decode("utf-8"))
        if isinstance(wrapper, dict) and "meta" in wrapper and "payload" in wrapper:
            return wrapper["meta"]
    except Exception:
        pass
    return None


def read_encrypted_dump(file_content: bytes, fernet_key: str) -> Optional[dict]:
    """Read and decrypt data from encrypted dump bytes."""
    try:
        wrapper = json.loads(file_content.decode("utf-8"))
        if isinstance(wrapper, dict) and "payload" in wrapper:
            payload_bytes = wrapper["payload"].encode("utf-8")
            f = Fernet(fernet_key.encode("utf-8"))
            decrypted = f.decrypt(payload_bytes).decode("utf-8")
            return json.loads(decrypted)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        sys.stderr.write(f"Error parsing JSON from dump: {e}\n")
        return None
    except Exception as e:
        sys.stderr.write(f"Error reading dump: {e}\n")
        return None


# Media Handling
def encode_media_file(user_id: id_type, stored_filename: str) -> Optional[str]:
    """Read and base64-encode a media file."""
    try:
        file_path = os.path.join(MEDIA_PATH, str(user_id), stored_filename)
        if not os.path.exists(file_path):
            return None
        with open(file_path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")
    except Exception as e:
        sys.stderr.write(f"Error encoding media file: {e}\n")
        return None


def decode_and_save_media(
    user_id: id_type,
    content_base64: str,
    original_filename: str,
    *,
    fallback_ext: str = "",
) -> Tuple[bool, str, str]:
    """
    Decode base64 content and save to user's media directory.

    Returns (success, stored_filename, resource_url).
    """
    try:
        user_dir = os.path.join(MEDIA_PATH, str(user_id))
        os.makedirs(user_dir, exist_ok=True)

        content = base64.b64decode(content_base64)
        # Always prefer fallback_ext (derived from stored_filename in the dump) so that
        # files like webpages (whose original_filename is a page title with no extension)
        # are saved with the correct extension (.html etc.).
        if fallback_ext:
            ext = fallback_ext
        else:
            _, ext = os.path.splitext(original_filename)
        stored_filename = f"{uuid.uuid4().hex}{ext}"
        file_path = os.path.join(user_dir, stored_filename)
        with open(file_path, "wb") as f:
            f.write(content)
        url = build_media_url(user_id, stored_filename)
        return True, stored_filename, url
    except Exception as e:
        sys.stderr.write(f"Error saving media file: {e}\n")
        return False, "", str(e)


# Validation
def validate_dump_structure(data: dict) -> Tuple[bool, str]:
    """Validate the structure of an imported dump."""
    required_keys = ["version", "user", "workspaces", "journals", "entries"]
    for key in required_keys:
        if key not in data:
            return False, f"Missing required key: {key}"

    version = data.get("version", "")
    # Dumps are only readable by the same major version of the app (2.x moved to UUID ids).
    if not version or version.split(".")[0] != APP_VERSION.split(".")[0]:
        return False, f"Unsupported dump version: {version}"

    return True, "Valid"


# src / data-src (media URL) and data-media-id attributes written by the editor's
# image, video, audio, pdf and webpage nodes.
_HTML_MEDIA_ATTR_RE = re.compile(r'(\s(?:src|data-src|data-media-id)=")([^"]*)(")')


def _remap_html_media(html: str, url_map: dict, id_map: dict) -> str:
    def _replace(m: re.Match) -> str:
        value = m.group(2)
        if m.group(1).strip().startswith("data-media-id"):
            new_value = id_map.get(value, value)
        else:
            # URLs in HTML attributes may have & escaped
            raw = value.replace("&amp;", "&")
            new_value = url_map.get(raw, value)
        return f"{m.group(1)}{new_value}{m.group(3)}"

    return _HTML_MEDIA_ATTR_RE.sub(_replace, html)


def update_media_refs_in_body(body, url_map: dict, id_map: Optional[dict] = None):
    """Update media URLs (and embedded media ids) in an entry body to new values.

    Handles HTML strings (current TipTap format) and Quill Delta dicts (legacy)."""
    id_map = id_map or {}
    if isinstance(body, str):
        return _remap_html_media(body, url_map, id_map)
    if not isinstance(body, dict) or "ops" not in body:
        return body

    new_ops = []
    for op in body.get("ops", []):
        if isinstance(op.get("insert"), dict):
            insert = op["insert"].copy()
            for key in ["image", "video", "audio", "webpage", "pdf"]:
                if key not in insert:
                    continue

                value = insert[key]
                if isinstance(value, str) and value in url_map:
                    insert[key] = url_map[value]
                elif isinstance(value, dict):
                    # Audio/webpage embeds can be objects (e.g. {"src": "...", ...}).
                    remapped = value.copy()
                    media_url = value.get("src") or value.get("url")
                    if isinstance(media_url, str) and media_url in url_map:
                        if "src" in remapped:
                            remapped["src"] = url_map[media_url]
                        if "url" in remapped:
                            remapped["url"] = url_map[media_url]
                        # If neither key is present, normalize to src.
                        if "src" not in remapped and "url" not in remapped:
                            remapped["src"] = url_map[media_url]
                    # Imported media get fresh ids, so embeds must point at them.
                    old_media_id = value.get("media_id")
                    if isinstance(old_media_id, str) and old_media_id in id_map:
                        remapped["media_id"] = id_map[old_media_id]
                    if remapped != value:
                        insert[key] = remapped
            new_ops.append(
                {"insert": insert, **{k: v for k, v in op.items() if k != "insert"}}
            )
        else:
            new_ops.append(op)

    return {"ops": new_ops}


@dataclass
class ImportResult:
    status: str = "completed"
    workspaces_imported: int = 0
    journals_imported: int = 0
    entries_imported: int = 0
    tags_imported: int = 0
    skipped: int = 0
    errors: List[str] = field(default_factory=list)


def _as_utc(value: datetime) -> datetime:
    # SQLite hands back naive datetimes (stored as UTC); dumps carry aware ones.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def import_dump_data(
    data: UserDataDump,
    username: str,
    conflict_resolution: str = "create_new",
) -> ImportResult:
    """
    Import workspaces, journals, entries, media and tags from a decrypted dump dict.

    conflict_resolution controls what happens when a workspace/journal/entry already exists:
      - "skip"        : keep existing, map IDs so children are still imported
      - "overwrite"   : keep existing but continue (same as skip for now)
      - "create_new"  : always insert a new record (default; used by register-with-import)
    """
    result = ImportResult()

    ws_id_map: dict[id_type, id_type] = {}
    jr_id_map: dict[id_type, id_type] = {}
    entry_id_map: dict[id_type, id_type] = {}
    media_url_map: dict[str, str] = {}
    media_id_map: dict[id_type, id_type] = {}
    # Bodies of entries created in this run, keyed by new entry id, so they can be
    # re-remapped once media_url_map is fully populated (media imports after entries).
    created_entry_bodies: dict[id_type, dict] = {}
    created_source_entry_ids: set[id_type] = set()

    # ── Workspaces ────────────────────────────────────────────────────────────
    user = get_user_by_username(username)
    if not user:
        result.errors.append(f"User '{username}' not found")
        return result
    user_id = user.id
    existing_workspaces_by_name = {
        workspace.name: workspace for workspace in get_workspaces_by_user_id(user_id)
    }
    for ws_data in data.workspaces:
        source_ws_id = ws_data.id
        # Binned workspaces are always created fresh (still binned) and live
        # ones only match live ones - see the journal loop below.
        if conflict_resolution != "create_new" and ws_data.deleted_at is None:
            existing = existing_workspaces_by_name.get(ws_data.name)
            if existing:
                ws_id_map[source_ws_id] = existing.id
                result.skipped += 1
                continue

        workspace = WorkspaceModel(
            user_id=user_id,
            name=ws_data.name,
            created_at=(
                ws_data.created_at if hasattr(ws_data, "created_at") else utcnow()
            ),
            deleted_at=ws_data.deleted_at,
        )
        workspace_id = create_workspace(workspace)
        ws_id_map[source_ws_id] = workspace_id
        if workspace.deleted_at is None:
            existing_workspaces_by_name[workspace.name] = workspace
        result.workspaces_imported += 1

    # ── Journals ──────────────────────────────────────────────────────────────
    for jr_data in data.journals:
        source_journal_id = jr_data.id
        new_ws_id = ws_id_map.get(jr_data.workspace_id)
        if not new_ws_id:
            result.errors.append(f"Journal '{jr_data.name}': workspace not found")
            continue

        existing_journals_by_name = {
            journal.name: journal for journal in get_journals_by_workspace_id(new_ws_id)
        }
        # A live dump journal only merges into a live journal of the same name
        # (get_journals_by_workspace_id skips binned ones); a binned dump journal
        # is always created fresh and binned, so its entries stay orphaned
        # rather than landing in - or reviving - a live journal.
        if conflict_resolution != "create_new" and jr_data.deleted_at is None:
            existing = existing_journals_by_name.get(jr_data.name)
            if existing:
                jr_id_map[source_journal_id] = existing.id
                result.skipped += 1
                continue

        journal = JournalModel(
            workspace_id=new_ws_id,
            name=jr_data.name,
            description=jr_data.description,
            created_at=(
                jr_data.created_at if hasattr(jr_data, "created_at") else utcnow()
            ),
            deleted_at=jr_data.deleted_at,
        )
        journal_id = create_journal(journal)
        jr_id_map[source_journal_id] = journal_id
        result.journals_imported += 1

    # ── Entries ───────────────────────────────────────────────────────────────
    for entry_data in data.entries:
        new_jr_id = jr_id_map.get(entry_data.journal_id)
        is_deleted = bool(
            entry_data.is_deleted if hasattr(entry_data, "is_deleted") else False
        )
        if not new_jr_id:
            result.errors.append(f"Entry '{entry_data.name}': journal not found")
            continue

        entry_tags = entry_data.tags if hasattr(entry_data, "tags") else []

        body = entry_data.body if hasattr(entry_data, "body") else {}

        if conflict_resolution == "skip":
            existing_entries = get_entries_by_journal_id(new_jr_id)
            existing_match = next(
                (
                    existing_entry
                    for existing_entry in existing_entries
                    if existing_entry.name == entry_data.name
                    and existing_entry.date_created == entry_data.date_created
                    and existing_entry.is_deleted == is_deleted
                ),
                None,
            )
            if existing_match:
                # Map the source entry id to the pre-existing entry so media that
                # references it below isn't dropped as "entry not found".
                entry_id_map[entry_data.id] = existing_match.id
                result.skipped += 1
                continue

        if entry_data.deleted_from_workspace_id:
            deleted_workspace_id = ws_id_map.get(entry_data.deleted_from_workspace_id)
        else:
            deleted_workspace_id = None
        if entry_data.deleted_from_journal_id:
            deleted_journal_id = jr_id_map.get(entry_data.deleted_from_journal_id)
        else:
            deleted_journal_id = None

        entry = EntryModel(
            journal_id=new_jr_id,
            tags=json.dumps(entry_tags),
            name=entry_data.name,
            timezone=entry_data.timezone,
            body=json.dumps(body),
            custom_metadata=json.dumps(
                [item.model_dump() for item in entry_data.custom_metadata]
            ),
            # The background-audio media id is remapped once media is imported
            theme=(
                json.dumps(entry_data.theme.model_dump() | {"audio": None})
                if entry_data.theme
                else None
            ),
            media_refs=json.dumps(extract_media_refs(body)),
            date_created=(
                entry_data.date_created
                if hasattr(entry_data, "date_created")
                else utcnow()
            ),
            updated_at=(
                entry_data.updated_at if hasattr(entry_data, "updated_at") else utcnow()
            ),
            is_deleted=is_deleted,
            deleted_at=(
                entry_data.deleted_at if hasattr(entry_data, "deleted_at") else None
            ),
            deleted_from_workspace_id=deleted_workspace_id,
            deleted_from_journal_id=deleted_journal_id,
            binned_with_container=is_deleted and entry_data.binned_with_container,
        )
        entry_id = create_entry(entry)
        source_entry_id = entry_data.id
        entry_id_map[source_entry_id] = entry_id
        created_entry_bodies[entry_id] = body
        created_source_entry_ids.add(source_entry_id)
        result.entries_imported += 1

    # ── Media ─────────────────────────────────────────────────────────────────
    for media_data in data.media:
        if not media_data.content_base64:
            result.errors.append(f"Media '{media_data.original_filename}': no content")
            continue

        # Map source entry_id to new entry_id (media requires entry_id)
        source_entry_id = media_data.entry_id
        new_entry_id = entry_id_map.get(source_entry_id)
        if not new_entry_id:
            result.errors.append(
                f"Media '{media_data.original_filename}': entry not found (source entry_id: {source_entry_id})"
            )
            continue

        _, _fallback_ext = os.path.splitext(
            media_data.stored_filename if hasattr(media_data, "stored_filename") else ""
        )
        success, stored_filename, new_url = decode_and_save_media(
            user_id,
            media_data.content_base64,
            media_data.original_filename,
            fallback_ext=_fallback_ext,
        )

        if success:
            media_doc = MediaModel(
                entry_id=new_entry_id,
                original_filename=media_data.original_filename,
                stored_filename=stored_filename,
                media_type=media_data.media_type,
                file_size=media_data.file_size,
                created_at=media_data.created_at or utcnow(),
                custom_metadata=json.dumps(
                    media_data.custom_metadata
                    if hasattr(media_data, "custom_metadata")
                    else {}
                ),
                status=(
                    media_data.status if hasattr(media_data, "status") else "completed"
                ),
                error_message=(
                    media_data.error_message
                    if hasattr(media_data, "error_message")
                    else None
                ),
            )
            create_media(media_doc)

            # Entry bodies in the dump embed whatever URL format the exporting
            # install's build_media_url() produced at the time - map both the
            # current (relative) and legacy (absolute, pre-2.1.1) forms so dumps
            # from either era remap correctly.
            media_url_map[build_media_url(data.user.id, media_data.stored_filename)] = (
                new_url
            )
            media_url_map[
                f"http://localhost:8128/media/{data.user.id}/{media_data.stored_filename}"
            ] = new_url
            media_id_map[media_data.id] = media_doc.id
        else:
            result.errors.append(
                f"Media '{media_data.original_filename}': failed to save file"
            )

    # ── Remap media URLs in entry bodies ─────────────────────────────────────
    # Media is imported after entries, so entry bodies/media_refs above still
    # point at the *old* dump's media URLs and ids, and links to other entries still
    # use the old entry ids. Now that the maps are complete, go back and rewrite the
    # bodies of the entries created in this run.
    entry_data_by_source_id = {e.id: e for e in data.entries}
    for source_entry_id in created_source_entry_ids:
        new_entry_id = entry_id_map[source_entry_id]
        original_body = created_entry_bodies[new_entry_id]
        remapped_body = update_media_refs_in_body(
            original_body, media_url_map, media_id_map
        )
        remapped_body = remap_entry_links(remapped_body, entry_id_map)
        update = EntryUpdate()
        if remapped_body != original_body:
            update.body = json.dumps(remapped_body)
            update.media_refs = json.dumps(extract_media_refs(remapped_body))
        theme = entry_data_by_source_id[source_entry_id].theme
        new_audio_id = media_id_map.get(theme.audio) if theme and theme.audio else None
        if new_audio_id:
            update.theme = json.dumps(theme.model_dump() | {"audio": new_audio_id})
        if update.body is None and update.theme is None:
            continue
        imported_entry = get_entry_by_id(new_entry_id)
        # Keep the imported timestamp rather than bumping it to now
        update.updated_at = imported_entry.updated_at if imported_entry else utcnow()
        update_entry(new_entry_id, update)

    # ── Entry versions (only for entries created in this run) ─────────────────
    for version_data in data.entry_versions:
        if version_data.entry_id not in created_source_entry_ids:
            continue
        version_body = remap_entry_links(
            update_media_refs_in_body(version_data.body, media_url_map, media_id_map),
            entry_id_map,
        )
        version_theme = version_data.theme
        if version_theme is not None and version_theme.audio:
            version_theme = version_theme.model_copy(
                update={"audio": media_id_map.get(version_theme.audio, version_theme.audio)}
            )
        create_entry_version(
            entry_id_map[version_data.entry_id],
            body=json.dumps(version_body),
            tags=json.dumps(version_data.tags),
            media_refs=json.dumps(
                entry_media_refs(
                    user.id,
                    version_body,
                    version_theme.audio if version_theme else None,
                )
            ),
            created_at=version_data.created_at,
            # Older dumps lack these: they stay NULL ("not recorded").
            name=version_data.name,
            custom_metadata=(
                json.dumps([m.model_dump() for m in version_data.custom_metadata])
                if version_data.custom_metadata is not None
                else None
            ),
            theme=json.dumps(version_theme.model_dump()) if version_theme else None,
            date_created=version_data.date_created,
            timezone=version_data.timezone,
        )

    # ── Tags (scoped to the importing user) ──────────────────────────────
    for tag_data in data.tags:
        existing_tag = get_tag_by_name(user.id, tag_data.name)
        if existing_tag is None:
            create_tag(
                TagModel(
                    user_id=user.id,
                    name=tag_data.name,
                    created_at=tag_data.created_at,
                )
            )
            result.tags_imported += 1
        elif _as_utc(tag_data.created_at) < _as_utc(existing_tag.created_at):
            update_tag_created_at(existing_tag.id, tag_data.created_at)
    # Older dumps could omit tags an entry uses (export skipped ones it
    # couldn't find), so register every imported entry's tags too.
    result.tags_imported += ensure_user_tags(
        user.id, (tag for entry_data in data.entries for tag in entry_data.tags)
    )

    result.status = "completed" if not result.errors else "failed"
    return result
