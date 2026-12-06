"""Repair media links in entries imported from a dump before HTML bodies were remapped.

Usage (from src/, like backend.serve):
    python -m backend.repair_imported_media <dump-file> <username>           # dry run
    python -m backend.repair_imported_media <dump-file> <username> --apply

Before 6c798e7, importing a dump remapped media URLs only in legacy Quill Delta
bodies. TipTap HTML bodies kept the dump account's URLs
(/media/<old-user-id>/<old-file>) and data-media-id values, while the media files
themselves were imported under new ids and filenames - so the embeds point at
files that don't exist. Their media_refs named the old files too, so Trim Media
(also run by every export) then deleted the imported media as unreferenced.

This decrypts the original dump (prompting for its hashkey) and, for each dump media:
  - if an imported copy is still there (same SHA-256 content), maps onto it;
  - otherwise, if some entry still references it, writes the file back from the
    dump and recreates its media row on that entry;
  - otherwise (nothing references it) leaves it out - Trim Media would only
    delete it again.
Then it rewrites src / data-src / data-media-id and media_refs in the user's
entries, drafts and versions (binned ones included). Entries written after the
import are untouched unless they contain old-account URLs. Idempotent:
re-running finds nothing left to change.

With --apply it first writes a copy of the DB next to it
(<db>.pre-media-repair-<timestamp>.db). Stop the server while applying, so an
open editor's autosave can't write an old body back over the repaired one.
"""

import argparse
import base64
import getpass
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from backend.constants import MEDIA_PATH
from backend.database.structural import (
    EntryDraftModel,
    EntryModel,
    EntryVersionModel,
    JournalModel,
    MediaModel,
    Session,
    UserModel,
    WorkspaceModel,
    engine,
    run_migrations,
)
from backend.models.data_management import DumpMedia
from backend.type_defs import new_id
from backend.utils.common import utcnow
from backend.utils.data_management import (
    derive_dump_key,
    read_dump_meta,
    read_encrypted_dump,
    update_media_refs_in_body,
)
from backend.utils.entry_utils import extract_media_refs
from backend.utils.media import build_media_url


@dataclass
class RepairReport:
    """What a repair run found and changed (or, in a dry run, would change)."""

    media_matched: int = 0
    # Dump media written back from the dump: "<name> -> entry <id>".
    media_restored: list[str] = field(default_factory=list)
    # Dump media no entry references, so not restored.
    media_unreferenced: list[str] = field(default_factory=list)
    # Dump media that is referenced but has no content in the dump.
    media_missing: list[str] = field(default_factory=list)
    entries: int = 0
    drafts: int = 0
    versions: int = 0
    # "<kind> <id>" of rows that still mention the dump account's media after repair.
    still_broken: list[str] = field(default_factory=list)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _user_media(session, user_id: str) -> list[MediaModel]:
    return list(
        session.scalars(
            select(MediaModel)
            .join(EntryModel, MediaModel.entry_id == EntryModel.id)
            .join(JournalModel, EntryModel.journal_id == JournalModel.id)
            .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
            .where(WorkspaceModel.user_id == user_id)
        )
    )


def _user_rows(session, user_id: str) -> list[tuple[str, object]]:
    """(kind, row) for every entry, draft and version of the user, entries first."""
    entry_ids = list(
        session.scalars(
            select(EntryModel.id)
            .join(JournalModel, EntryModel.journal_id == JournalModel.id)
            .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
            .where(WorkspaceModel.user_id == user_id)
        )
    )
    rows: list[tuple[str, object]] = []
    for kind, model in (
        ("entry", EntryModel),
        ("draft", EntryDraftModel),
        ("version", EntryVersionModel),
    ):
        column = model.id if model is EntryModel else model.entry_id
        rows += [(kind, r) for r in session.scalars(select(model).where(column.in_(entry_ids)))]
    return rows


def _entry_id(kind: str, row) -> str:
    return row.id if kind == "entry" else row.entry_id


def _old_urls(old_user_id: str, stored_filename: str) -> list[str]:
    """Both URL forms a dump may embed: relative, and pre-2.1.1 absolute."""
    return [
        build_media_url(old_user_id, stored_filename),
        f"http://localhost:8128/media/{old_user_id}/{stored_filename}",
    ]


def _referencing_entry(rows, keys: list[str]) -> str | None:
    """Id of the first entry whose (or whose draft's / version's) body mentions a key."""
    for kind, row in rows:
        body = row.body or ""
        if any(key in body for key in keys):
            return _entry_id(kind, row)
    return None


def _restore_row(item: DumpMedia, entry_id: str) -> tuple[MediaModel, bytes]:
    """A new media row for a dump media, and the file content to write for it."""
    _, ext = os.path.splitext(item.stored_filename)
    content = base64.b64decode(item.content_base64)
    media = MediaModel(
        id=new_id(),
        entry_id=entry_id,
        original_filename=item.original_filename,
        stored_filename=f"{uuid.uuid4().hex}{ext}",
        media_type=getattr(item.media_type, "value", item.media_type),
        file_size=len(content),
        status=getattr(item.status, "value", item.status),
        error_message=item.error_message,
        custom_metadata=json.dumps(item.custom_metadata or {}),
        created_at=item.created_at or utcnow(),
    )
    return media, content


def _audio_url(theme_json: str | None, id_map: dict, media_files: dict, user_id: str):
    """(new theme JSON or None if unchanged, background audio URL or None)."""
    if not theme_json:
        return None, None
    try:
        theme = json.loads(theme_json)
    except ValueError:
        return None, None
    if not isinstance(theme, dict) or not theme.get("audio"):
        return None, None
    new_theme = None
    if theme["audio"] in id_map:
        theme = {**theme, "audio": id_map[theme["audio"]]}
        new_theme = json.dumps(theme)
    stored = media_files.get(theme["audio"])
    return new_theme, build_media_url(user_id, stored) if stored else None


def _repair_row(row, url_map, id_map, media_files, user_id) -> bool:
    """Rewrite one entry / draft / version row in place; True if it changed."""
    try:
        body = json.loads(row.body) if row.body else None
    except ValueError:
        return False
    new_body = update_media_refs_in_body(body, url_map, id_map)
    new_theme, audio_url = _audio_url(row.theme, id_map, media_files, user_id)
    if new_body == body and new_theme is None:
        return False
    refs = list(extract_media_refs(new_body))
    if audio_url and audio_url not in refs:
        refs.append(audio_url)
    row.body = json.dumps(new_body)
    row.media_refs = json.dumps(refs)
    if new_theme is not None:
        row.theme = new_theme
    return True


def repair(dump: dict, user_id: str, *, apply: bool) -> RepairReport:
    report = RepairReport()
    old_user_id = dump["user"]["id"]
    url_map: dict[str, str] = {}
    id_map: dict[str, str] = {}
    written: list[str] = []

    with Session() as session:
        user_media = _user_media(session, user_id)
        media_files = {m.id: m.stored_filename for m in user_media}
        rows = _user_rows(session, user_id)

        by_hash: dict[str, list[MediaModel]] = {}
        for media in user_media:
            path = os.path.join(MEDIA_PATH, str(user_id), media.stored_filename)
            if os.path.exists(path):
                by_hash.setdefault(_sha256(Path(path).read_bytes()), []).append(media)

        try:
            for raw in dump.get("media", []):
                item = DumpMedia(**raw)
                label = f"{item.original_filename} ({item.stored_filename})"
                old_urls = _old_urls(old_user_id, item.stored_filename)
                content = base64.b64decode(item.content_base64) if item.content_base64 else None

                candidates = by_hash.get(_sha256(content)) if content else None
                if candidates and any(m.id == item.id for m in candidates):
                    # The dump's own media row is still here (the account was never
                    # re-imported, or this media survived): its links already work.
                    report.media_matched += 1
                    continue
                if candidates:
                    # Identical content uploaded more than once: any copy is the same
                    # file, but prefer the one imported under the same name.
                    new = next(
                        (m for m in candidates if m.original_filename == item.original_filename),
                        candidates[0],
                    )
                    report.media_matched += 1
                else:
                    entry_id = _referencing_entry(rows, old_urls + [item.id])
                    if entry_id is None:
                        report.media_unreferenced.append(label)
                        continue
                    if content is None:
                        report.media_missing.append(label)
                        continue
                    new, data = _restore_row(item, entry_id)
                    report.media_restored.append(f"{label} -> entry {entry_id}")
                    media_files[new.id] = new.stored_filename
                    if apply:
                        user_dir = os.path.join(MEDIA_PATH, str(user_id))
                        os.makedirs(user_dir, exist_ok=True)
                        path = os.path.join(user_dir, new.stored_filename)
                        Path(path).write_bytes(data)
                        written.append(path)
                        session.add(new)

                for url in old_urls:
                    url_map[url] = build_media_url(user_id, new.stored_filename)
                id_map[item.id] = new.id

            # Imported into the same account id: old URLs look just like live ones.
            old_marker = f"/media/{old_user_id}/" if old_user_id != user_id else None
            for kind, row in rows:
                if _repair_row(row, url_map, id_map, media_files, user_id):
                    counter = {"entry": "entries", "draft": "drafts", "version": "versions"}[kind]
                    setattr(report, counter, getattr(report, counter) + 1)
                body = row.body or ""
                # id_map only holds remapped ids (a dump media whose row is still here
                # is skipped above), so an old id left in a body is a real leftover.
                if (old_marker and old_marker in body) or any(
                    f'"{i}' in body for i in id_map if id_map[i] != i
                ):
                    report.still_broken.append(f"{kind} {_entry_id(kind, row)}")

            if apply:
                session.commit()
            else:
                session.rollback()
        except BaseException:
            session.rollback()
            for path in written:
                Path(path).unlink(missing_ok=True)
            raise
    return report


def _backup_db() -> Path:
    db_path = Path(engine.url.database).resolve()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = db_path.with_name(f"{db_path.stem}.pre-media-repair-{stamp}.db")
    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    try:
        conn.execute("VACUUM INTO ?", (str(backup),))
    finally:
        conn.close()
    return backup


def _print_list(title: str, items: list[str]) -> None:
    if items:
        print(f"{title} ({len(items)}):")
        for item in items:
            print(f"  {item}")


def main(argv: list[str] | None = None) -> int:
    """Decrypt the dump, run the repair for the named user, print the report."""
    parser = argparse.ArgumentParser(prog="python -m backend.repair_imported_media")
    parser.add_argument("dump", help="the dump file the account was imported from")
    parser.add_argument("username", help="the account the dump was imported into")
    parser.add_argument("--apply", action="store_true", help="write the changes")
    args = parser.parse_args(argv)

    content = Path(args.dump).read_bytes()
    meta = read_dump_meta(content)
    if not meta or not meta.get("username"):
        sys.stderr.write("Unrecognised dump format (no meta/username).\n")
        return 1
    hashkey = getpass.getpass(f"Hashkey of dump account '{meta['username']}': ")
    dump = read_encrypted_dump(content, derive_dump_key(hashkey, meta["username"]))
    if dump is None:
        sys.stderr.write("Failed to decrypt dump: wrong hashkey or corrupted file.\n")
        return 1

    run_migrations()
    with Session() as session:
        user = session.scalar(select(UserModel).where(UserModel.username == args.username))
    if user is None:
        sys.stderr.write(f"No such user: {args.username}\n")
        return 1

    if args.apply:
        print(f"DB backup written to {_backup_db()}")
    report = repair(dump, user.id, apply=args.apply)

    verb = "Restored" if args.apply else "Would restore"
    print(f"Media still present, matched by content: {report.media_matched}")
    _print_list(f"{verb} from the dump", report.media_restored)
    _print_list("Not restored - no entry references them", report.media_unreferenced)
    _print_list("Referenced but missing from the dump", report.media_missing)
    verb = "Repaired" if args.apply else "Would repair"
    print(
        f"{verb}: {report.entries} entries, {report.drafts} drafts, "
        f"{report.versions} versions"
    )
    _print_list("Still referencing the dump account's media", report.still_broken)
    if not args.apply:
        print("Dry run - nothing written. Re-run with --apply to save.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
