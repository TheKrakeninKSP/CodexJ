import json
import os
import shutil
import sys
import uuid
from datetime import datetime, timezone

from fastapi import UploadFile

from backend.constants import MEDIA_PATH
from backend.database.querying import (
    create_media,
    delete_media_by_id,
    get_entries_for_user,
    get_entry_draft_media_refs_for_user,
    get_entry_version_media_refs_for_user,
    get_media_by_id,
    get_media_by_user_id,
)
from backend.database.structural import MediaModel
from backend.models.media import MediaOut
from backend.type_defs import MediaStatus, MediaType, id_type
from backend.utils.entry_utils import extract_media_refs


def build_media_url(user_id: id_type, stored_filename: str) -> str:
    """Derive a media's resource URL on demand; never persisted on MediaModel.

    Relative (no scheme/host) so it resolves against whatever origin the client
    used to reach the app - the desktop window, localhost in dev, or a remote
    host/port when self-hosted as a headless server.
    """
    return f"/media/{user_id}/{stored_filename}"


def entry_media_refs(user_id: id_type, body, audio_media_id: id_type | None) -> list[str]:
    """Media URLs an entry state references: those embedded in its body plus
    its background audio (so Trim Media keeps that file too)."""
    refs = list(extract_media_refs(body))
    if audio_media_id:
        audio_media = get_media_by_id(audio_media_id)
        if audio_media:
            audio_url = build_media_url(user_id, audio_media.stored_filename)
            if audio_url not in refs:
                refs.append(audio_url)
    return refs


def build_media_out(media: MediaModel, user_id: id_type) -> MediaOut:
    return MediaOut(
        id=media.id,
        original_filename=media.original_filename,
        stored_filename=media.stored_filename,
        media_type=MediaType(media.media_type),
        file_size=media.file_size,
        resource_path=build_media_url(user_id, media.stored_filename),
        status=MediaStatus(media.status),
        custom_metadata=json.loads(media.custom_metadata or "{}"),
        error_message=media.error_message,
        created_at=media.created_at,
    )


async def save_media_to_user_directory(
    user_id: id_type, entry_id: id_type, media_type: MediaType, file: UploadFile
) -> dict:
    try:
        user_directory = os.path.join(MEDIA_PATH, str(user_id))
        os.makedirs(user_directory, exist_ok=True)

        original_filename = file.filename or "unnamed"
        _, ext = os.path.splitext(original_filename)
        stored_filename = f"{uuid.uuid4().hex}{ext}"

        file_location = os.path.join(user_directory, stored_filename)

        contents = await file.read()
        with open(file_location, "wb") as f:
            f.write(contents)

        # Insert media record into the database
        media = MediaModel(
            entry_id=entry_id,
            original_filename=original_filename,
            stored_filename=stored_filename,
            media_type=media_type.value,
            file_size=len(contents),
            status=MediaStatus.completed,
            custom_metadata=json.dumps({}),
            created_at=datetime.now(timezone.utc),
        )
        create_media(media)
        return {
            "status": True,
            "media": {
                "id": media.id,
                "entry_id": media.entry_id,
                "original_filename": media.original_filename,
                "stored_filename": media.stored_filename,
                "media_type": media.media_type,
                "file_size": media.file_size,
                "resource_path": build_media_url(user_id, stored_filename),
                "status": media.status,
                "custom_metadata": {},
                "error_message": media.error_message,
                "created_at": media.created_at,
            },
        }

    except Exception as exc:
        print(f"Error occurred while uploading media: {exc}", file=sys.stderr)
        return {"status": False, "media": None}


def delete_media_file(user_id: id_type, stored_filename: str) -> None:
    try:
        file_location = os.path.join(MEDIA_PATH, str(user_id), stored_filename)
        if os.path.exists(file_location):
            if os.path.isdir(file_location):
                shutil.rmtree(file_location)
            else:
                os.remove(file_location)
    except Exception as exc:
        print(f"Error occurred while deleting media file: {exc}", file=sys.stderr)


async def trim_unreferenced_media_for_user(user_id: id_type) -> dict:
    """Delete media records/files that no entry (live or binned), uncommitted
    draft or saved entry version references."""
    referenced_media_filenames: set[str] = set()
    entries = get_entries_for_user(user_id)
    entries += get_entries_for_user(user_id, deleted=True)
    refs_json = [entry.media_refs for entry in entries]
    refs_json += get_entry_version_media_refs_for_user(user_id)
    refs_json += get_entry_draft_media_refs_for_user(user_id)
    for media_refs_json in refs_json:
        media_refs = json.loads(media_refs_json or "[]")
        for media_ref in media_refs:
            if isinstance(media_ref, str) and media_ref:
                ref_without_query = media_ref.split("?", 1)[0].rstrip("/")
                referenced_name = ref_without_query.rsplit("/", 1)[-1]
                if referenced_name:
                    referenced_media_filenames.add(referenced_name)

    deleted_count = 0
    scanned_count = 0

    for media in get_media_by_user_id(user_id):
        scanned_count += 1
        stored_filename = media.stored_filename
        if (
            isinstance(stored_filename, str)
            and stored_filename in referenced_media_filenames
        ):
            continue
        if isinstance(stored_filename, str) and stored_filename:
            delete_media_file(user_id, stored_filename)
        if delete_media_by_id(media.id):
            deleted_count += 1

    return {
        "status": "success",
        "deleted_count": deleted_count,
        "scanned_count": scanned_count,
    }


async def trim_unused_resources_for_user(user_id: id_type) -> dict:
    media_result = await trim_unreferenced_media_for_user(user_id)

    return {
        "status": "success",
        "deleted_count": media_result["deleted_count"],
        "scanned_count": media_result["scanned_count"],
        "deleted_media_count": media_result["deleted_count"],
        "scanned_media_count": media_result["scanned_count"],
    }
