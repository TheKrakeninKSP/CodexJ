"""Repair media links in entries imported from a dump before HTML bodies were remapped.

Usage (from src/, like backend.serve):
    python -m backend.repair_imported_media <dump-file> <username>           # dry run
    python -m backend.repair_imported_media <dump-file> <username> --apply

Before 6c798e7, importing a dump remapped media URLs only in legacy Quill Delta
bodies. TipTap HTML bodies kept the dump account's URLs
(/media/<old-user-id>/<old-file>) and data-media-id values, while the media files
themselves were imported under new ids and filenames - so the embeds point at
files that don't exist.

This decrypts the original dump (prompting for its hashkey), pairs each dump media
with the imported file by SHA-256 of its content, and rewrites src / data-src /
data-media-id and media_refs in the user's entries, drafts and versions (binned
ones included). Entries written after the import are untouched unless they
contain old-account URLs. Idempotent: re-running finds nothing left to change.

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
    media_matched: int = 0
    # Dump media with no imported file of identical content (e.g. trimmed since).
    media_unmatched: list[str] = field(default_factory=list)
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


def _user_entry_ids(session, user_id: str) -> list[str]:
    return list(
        session.scalars(
            select(EntryModel.id)
            .join(JournalModel, EntryModel.journal_id == JournalModel.id)
            .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
            .where(WorkspaceModel.user_id == user_id)
        )
    )


def build_maps(
    dump: dict, user_id: str, user_media: list[MediaModel], report: RepairReport
) -> tuple[dict[str, str], dict[str, str]]:
    """Pair dump media with imported media by content; return (url_map, id_map)."""
    by_hash: dict[str, list[MediaModel]] = {}
    for media in user_media:
        path = os.path.join(MEDIA_PATH, str(user_id), media.stored_filename)
        if os.path.exists(path):
            by_hash.setdefault(_sha256(Path(path).read_bytes()), []).append(media)

    old_user_id = dump["user"]["id"]
    url_map: dict[str, str] = {}
    id_map: dict[str, str] = {}
    for item in dump.get("media", []):
        content = item.get("content_base64")
        candidates = by_hash.get(_sha256(base64.b64decode(content))) if content else None
        if not candidates:
            report.media_unmatched.append(
                f"{item.get('original_filename')} ({item.get('stored_filename')})"
            )
            continue
        # Identical content uploaded more than once: any copy is the same file, but
        # prefer the one imported under the same name.
        new = next(
            (m for m in candidates if m.original_filename == item.get("original_filename")),
            candidates[0],
        )
        new_url = build_media_url(user_id, new.stored_filename)
        old_name = item["stored_filename"]
        # Both URL forms a dump may embed: relative, and pre-2.1.1 absolute.
        url_map[build_media_url(old_user_id, old_name)] = new_url
        url_map[f"http://localhost:8128/media/{old_user_id}/{old_name}"] = new_url
        id_map[item["id"]] = new.id
        report.media_matched += 1
    return url_map, id_map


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
    # Imported into the same account id: old URLs are indistinguishable from live ones.
    old_marker = (
        f"/media/{dump['user']['id']}/" if dump["user"]["id"] != user_id else None
    )
    with Session() as session:
        user_media = _user_media(session, user_id)
        url_map, id_map = build_maps(dump, user_id, user_media, report)
        media_files = {m.id: m.stored_filename for m in user_media}
        old_ids = set(id_map)

        entry_ids = _user_entry_ids(session, user_id)
        groups = (
            ("entry", "entries", select(EntryModel).where(EntryModel.id.in_(entry_ids))),
            (
                "draft",
                "drafts",
                select(EntryDraftModel).where(EntryDraftModel.entry_id.in_(entry_ids)),
            ),
            (
                "version",
                "versions",
                select(EntryVersionModel).where(EntryVersionModel.entry_id.in_(entry_ids)),
            ),
        )
        for kind, counter, query in groups:
            for row in session.scalars(query):
                if _repair_row(row, url_map, id_map, media_files, user_id):
                    setattr(report, counter, getattr(report, counter) + 1)
                body = row.body or ""
                if (old_marker and old_marker in body) or any(f'"{i}' in body for i in old_ids):
                    report.still_broken.append(f"{kind} {getattr(row, 'entry_id', row.id)}")

        if apply:
            session.commit()
        else:
            session.rollback()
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


def main(argv: list[str] | None = None) -> int:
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

    print(f"Media matched by content: {report.media_matched}")
    if report.media_unmatched:
        print(f"Dump media with no imported copy ({len(report.media_unmatched)}):")
        for name in report.media_unmatched:
            print(f"  {name}")
    verb = "Repaired" if args.apply else "Would repair"
    print(
        f"{verb}: {report.entries} entries, {report.drafts} drafts, "
        f"{report.versions} versions"
    )
    if report.still_broken:
        print(f"Still referencing the dump account's media ({len(report.still_broken)}):")
        for item in report.still_broken:
            print(f"  {item}")
    if not args.apply:
        print("Dry run - nothing written. Re-run with --apply to save.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
