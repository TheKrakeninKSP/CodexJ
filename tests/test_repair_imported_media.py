import base64
import json
import os

import pytest

from backend.constants import MEDIA_PATH
from backend.database.querying import get_entry_by_id, get_media_by_id
from backend.database.structural import EntryModel, Session
from backend.repair_imported_media import repair
from backend.utils.media import build_media_url

OLD_USER = "00000000-0000-0000-0000-00000000dead"
OLD_ENTRY = "22222222-2222-2222-2222-222222222222"
OLD_MEDIA_ID = "11111111-1111-1111-1111-111111111111"
OLD_FILE = "0123456789abcdef0123456789abcdef.html"
CONTENT = b"<html>archived page</html>"


def _old_body(old_url: str) -> str:
    """An HTML body as a pre-6c798e7 import left it: still the dump account's media."""
    return (
        f'<p>hi</p><div data-type="webpage" data-media-id="{OLD_MEDIA_ID}" '
        f'data-src="{old_url}"></div><img src="{old_url}">'
    )


def _dump(original_filename: str, media_type: str = "image") -> dict:
    return {
        "user": {"id": OLD_USER},
        "media": [
            {
                "id": OLD_MEDIA_ID,
                "entry_id": OLD_ENTRY,
                "stored_filename": OLD_FILE,
                "original_filename": original_filename,
                "media_type": media_type,
                "file_size": len(CONTENT),
                "status": "completed",
                "custom_metadata": {"source_url": "https://example.com"},
                "created_at": "2026-05-01T10:00:00+00:00",
                "content_base64": base64.b64encode(CONTENT).decode(),
            }
        ],
    }


def _set_body(entry_id: str, body: str) -> None:
    with Session() as session:
        row = session.get(EntryModel, entry_id)
        row.body = json.dumps(body)
        row.media_refs = json.dumps([])
        session.commit()


def _user_id(client_upload_res) -> str:
    return client_upload_res.json()["resource_path"].split("/")[2]


def _body(entry_id: str) -> str:
    body = get_entry_by_id(entry_id).body
    return body if isinstance(body, str) else json.dumps(body)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "old_url",
    [
        f"/media/{OLD_USER}/{OLD_FILE}",
        f"http://localhost:8128/media/{OLD_USER}/{OLD_FILE}",
    ],
)
async def test_repair_remaps_onto_imported_copy(client, make_entry, old_url):
    entry_id = make_entry
    upload = await client.post(
        "/media/upload",
        data={"entry_id": entry_id},
        files={"file": ("Some page.png", CONTENT, "image/png")},
    )
    assert upload.status_code == 201
    new_url = upload.json()["resource_path"]
    new_id = upload.json()["id"]
    _set_body(entry_id, _old_body(old_url))
    user_id = _user_id(upload)

    dry = repair(_dump("Some page.png"), user_id, apply=False)
    assert dry.media_matched == 1 and dry.entries == 1 and dry.media_restored == []
    assert OLD_MEDIA_ID in _body(entry_id)  # dry run wrote nothing

    report = repair(_dump("Some page.png"), user_id, apply=True)
    assert report.entries == 1
    assert report.still_broken == []
    body = _body(entry_id)
    assert OLD_USER not in body and OLD_MEDIA_ID not in body
    assert new_url in body and new_id in body
    assert new_url in get_entry_by_id(entry_id).media_refs

    # Idempotent
    assert repair(_dump("Some page.png"), user_id, apply=True).entries == 0


@pytest.mark.asyncio
async def test_repair_restores_trimmed_media_from_dump(client, make_entry):
    entry_id = make_entry
    # Unrelated media, only to learn the user id; Trim Media took the imported copy.
    upload = await client.post(
        "/media/upload",
        data={"entry_id": entry_id},
        files={"file": ("other.png", b"different bytes", "image/png")},
    )
    user_id = _user_id(upload)
    _set_body(entry_id, _old_body(build_media_url(OLD_USER, OLD_FILE)))

    dry = repair(_dump("Some page", "webpage"), user_id, apply=False)
    assert len(dry.media_restored) == 1 and dry.entries == 1
    assert OLD_MEDIA_ID in _body(entry_id)

    report = repair(_dump("Some page", "webpage"), user_id, apply=True)
    assert len(report.media_restored) == 1
    assert report.still_broken == []

    body = _body(entry_id)
    assert OLD_USER not in body and OLD_MEDIA_ID not in body
    refs = set(json.loads(get_entry_by_id(entry_id).media_refs))
    assert len(refs) == 1
    stored = refs.pop().rsplit("/", 1)[-1]
    assert stored.endswith(".html")
    with open(os.path.join(MEDIA_PATH, user_id, stored), "rb") as f:
        assert f.read() == CONTENT

    media_id = body.split('data-media-id=\\"', 1)[1].split("\\", 1)[0]
    media = get_media_by_id(media_id)
    assert media.entry_id == entry_id
    assert media.stored_filename == stored
    assert media.media_type == "webpage"
    assert media.original_filename == "Some page"

    # Idempotent: the restored file now matches by content.
    again = repair(_dump("Some page", "webpage"), user_id, apply=True)
    assert again.media_restored == [] and again.media_matched == 1 and again.entries == 0


@pytest.mark.asyncio
async def test_repair_skips_unreferenced_dump_media(client, make_entry):
    entry_id = make_entry
    upload = await client.post(
        "/media/upload",
        data={"entry_id": entry_id},
        files={"file": ("other.png", b"different bytes", "image/png")},
    )
    user_id = _user_id(upload)

    report = repair(_dump("Some page.png"), user_id, apply=True)
    assert report.media_restored == []
    assert len(report.media_unreferenced) == 1
    assert report.entries == 0


@pytest.mark.asyncio
async def test_repair_leaves_original_account_alone(client, make_entry):
    """The DB holds the dump's own account (same user and media ids): nothing to do."""
    entry_id = make_entry
    upload = await client.post(
        "/media/upload",
        data={"entry_id": entry_id},
        files={"file": ("Some page.png", CONTENT, "image/png")},
    )
    user_id = _user_id(upload)
    media = upload.json()
    url = media["resource_path"]
    _set_body(
        entry_id,
        f'<div data-type="webpage" data-media-id="{media["id"]}" data-src="{url}"></div>',
    )
    dump = _dump("Some page.png")
    dump["user"]["id"] = user_id
    dump["media"][0]["id"] = media["id"]
    dump["media"][0]["stored_filename"] = media["stored_filename"]

    report = repair(dump, user_id, apply=True)
    assert report.media_matched == 1
    assert report.media_restored == []
    assert report.entries == 0
    assert report.still_broken == []
