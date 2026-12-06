import base64
import json

import pytest

from backend.database.querying import get_entry_by_id
from backend.database.structural import EntryModel, Session
from backend.repair_imported_media import repair
from backend.utils.media import build_media_url

OLD_USER = "00000000-0000-0000-0000-00000000dead"
OLD_MEDIA_ID = "11111111-1111-1111-1111-111111111111"
OLD_FILE = "0123456789abcdef0123456789abcdef.html"
CONTENT = b"<html>archived page</html>"


def _old_body(old_url: str) -> str:
    """An HTML body as a pre-6c798e7 import left it: still the dump account's media."""
    return (
        f'<p>hi</p><div data-type="webpage" data-media-id="{OLD_MEDIA_ID}" '
        f'data-src="{old_url}"></div><img src="{old_url}">'
    )


def _dump(original_filename: str) -> dict:
    return {
        "user": {"id": OLD_USER},
        "media": [
            {
                "id": OLD_MEDIA_ID,
                "stored_filename": OLD_FILE,
                "original_filename": original_filename,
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "old_url",
    [
        f"/media/{OLD_USER}/{OLD_FILE}",
        f"http://localhost:8128/media/{OLD_USER}/{OLD_FILE}",
    ],
)
async def test_repair_remaps_html_media_by_content(client, make_entry, old_url):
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
    user_id = new_url.split("/")[2]

    dry = repair(_dump("Some page.png"), user_id, apply=False)
    assert dry.media_matched == 1 and dry.entries == 1
    assert OLD_MEDIA_ID in get_entry_by_id(entry_id).body  # dry run wrote nothing

    report = repair(_dump("Some page.png"), user_id, apply=True)
    assert report.entries == 1
    assert report.still_broken == []
    entry = get_entry_by_id(entry_id)
    body = entry.body if isinstance(entry.body, str) else json.dumps(entry.body)
    assert OLD_USER not in body and OLD_MEDIA_ID not in body
    assert new_url in body and new_id in body
    assert new_url in entry.media_refs

    # Idempotent
    assert repair(_dump("Some page.png"), user_id, apply=True).entries == 0


@pytest.mark.asyncio
async def test_repair_reports_unmatched_media(client, make_entry):
    entry_id = make_entry
    upload = await client.post(
        "/media/upload",
        data={"entry_id": entry_id},
        files={"file": ("other.png", b"different bytes", "image/png")},
    )
    user_id = upload.json()["resource_path"].split("/")[2]
    _set_body(entry_id, _old_body(build_media_url(OLD_USER, OLD_FILE)))

    report = repair(_dump("Some page.png"), user_id, apply=True)
    assert report.media_matched == 0
    assert len(report.media_unmatched) == 1
    assert report.still_broken == [f"entry {entry_id}"]
