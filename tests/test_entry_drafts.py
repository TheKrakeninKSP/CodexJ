"""Editing via checkout -> autosaved draft -> commit, and the idle-draft sweep."""

from datetime import timedelta

import pytest

from backend.database.querying import (
    commit_stale_entry_drafts,
    delete_tag,
    get_entry_draft,
    get_tag_by_name,
)
from backend.utils.common import utcnow
from backend.utils.media import trim_unreferenced_media_for_user

from .conftest import _ensure_fixture_user

TRACK = [{"key": "track-versions", "value": "true"}]


def _checkout(client, entry_id, client_id="tab-a", force=False, label=None):
    return client.post(
        f"/entries/{entry_id}/checkout",
        json={"client_id": client_id, "client_label": label, "force": force},
    )


def _save(client, entry_id, rev, client_id="tab-a", **fields):
    return client.put(
        f"/entries/{entry_id}/draft", json={"client_id": client_id, "rev": rev, **fields}
    )


def _commit(client, entry_id, client_id="tab-a"):
    return client.post(f"/entries/{entry_id}/commit", json={"client_id": client_id})


async def _versions(client, entry_id):
    return (await client.get(f"/entries/{entry_id}/versions")).json()


async def _new_entry(client, journal_id, **fields):
    res = await client.post(
        f"/journals/{journal_id}/entries",
        json={"name": "Draft me", "body": "<p>v0</p>", "tags": [], **fields},
    )
    assert res.status_code == 201
    return res.json()["id"]


@pytest.mark.asyncio
async def test_autosave_goes_to_draft_until_commit(client, make_journal):
    entry_id = await _new_entry(client, make_journal)
    checkout = await _checkout(client, entry_id, label="Firefox on Android")
    assert checkout.status_code == 200
    data = checkout.json()
    assert data["rev"] == 0
    assert data["entry"]["body"] == "<p>v0</p>"
    assert data["holder"]["client_label"] == "Firefox on Android"

    saved = await _save(client, entry_id, 1, body="<p>v1</p>", name="Renamed")
    assert saved.status_code == 200 and saved.json() == saved.json() | {"rev": 1, "stale": False}

    # Readers still see the committed copy; a re-checkout sees the draft.
    assert (await client.get(f"/entries/{entry_id}")).json()["body"] == "<p>v0</p>"
    again = (await _checkout(client, entry_id)).json()
    assert again["entry"]["body"] == "<p>v1</p>" and again["rev"] == 1

    committed = await _commit(client, entry_id)
    assert committed.status_code == 200
    assert committed.json()["body"] == "<p>v1</p>"
    assert committed.json()["name"] == "Renamed"
    assert get_entry_draft(entry_id) is None  # checkout released
    status = (await client.get(f"/entries/{entry_id}/checkout")).json()
    assert status["holder"] is None


@pytest.mark.asyncio
async def test_stale_rev_is_ignored(client, make_journal):
    entry_id = await _new_entry(client, make_journal)
    await _checkout(client, entry_id)
    assert (await _save(client, entry_id, 2, body="<p>newer</p>")).status_code == 200
    late = await _save(client, entry_id, 1, body="<p>older</p>")
    assert late.status_code == 200
    assert late.json()["stale"] is True and late.json()["rev"] == 2
    committed = (await _commit(client, entry_id)).json()
    assert committed["body"] == "<p>newer</p>"


@pytest.mark.asyncio
async def test_checkout_conflict_and_forced_takeover(client, make_journal):
    entry_id = await _new_entry(client, make_journal, custom_metadata=TRACK)
    await _checkout(client, entry_id, "tab-a", label="Desktop")
    await _save(client, entry_id, 1, "tab-a", body="<p>from a</p>")

    blocked = await _checkout(client, entry_id, "tab-b")
    assert blocked.status_code == 409
    detail = blocked.json()["detail"]
    assert detail["code"] == "checked_out"
    assert detail["holder"]["client_label"] == "Desktop"
    assert (await client.get(f"/entries/{entry_id}/checkout")).json()["holder"][
        "client_id"
    ] == "tab-a"

    taken = await _checkout(client, entry_id, "tab-b", force=True)
    assert taken.status_code == 200
    # The previous holder's work was committed (with a version) and handed over.
    assert taken.json()["entry"]["body"] == "<p>from a</p>"
    assert (await client.get(f"/entries/{entry_id}")).json()["body"] == "<p>from a</p>"
    assert len(await _versions(client, entry_id)) == 1

    # The old holder is locked out of saving and committing.
    lost = await _save(client, entry_id, 2, "tab-a", body="<p>late a</p>")
    assert lost.status_code == 409
    assert lost.json()["detail"]["code"] == "checkout_lost"
    assert lost.json()["detail"]["holder"]["client_id"] == "tab-b"
    assert (await _commit(client, entry_id, "tab-a")).status_code == 409
    assert (await _commit(client, entry_id, "tab-b")).status_code == 200


@pytest.mark.asyncio
async def test_save_without_checkout_is_lost_with_no_holder(client, make_journal):
    entry_id = await _new_entry(client, make_journal)
    res = await _save(client, entry_id, 1, body="<p>x</p>")
    assert res.status_code == 409
    assert res.json()["detail"] == {"code": "checkout_lost", "holder": None}
    # Committing with nothing checked out is a harmless no-op.
    assert (await _commit(client, entry_id)).status_code == 200


@pytest.mark.asyncio
async def test_other_user_cannot_checkout(client, alternate_user_client, make_journal):
    entry_id = await _new_entry(client, make_journal)
    assert (await _checkout(alternate_user_client, entry_id)).status_code == 403


@pytest.mark.asyncio
async def test_commit_snapshots_every_field(client, make_journal):
    entry_id = await _new_entry(client, make_journal, custom_metadata=TRACK)
    await _checkout(client, entry_id)
    theme = {"bg_color": "#112233", "font_color": "#ffffff", "audio": None, "audio_start": None}
    await _save(
        client, entry_id, 1,
        body="<p>v1</p>", name="Full", tags=["t1"], theme=theme,
        custom_metadata=TRACK + [{"key": "mood", "value": "calm"}],
        date_created="2026-01-02T03:04:05Z", timezone="Asia/Kolkata",
    )
    await _commit(client, entry_id)
    [version] = await _versions(client, entry_id)
    assert version["body"] == "<p>v1</p>"
    assert version["name"] == "Full"
    assert version["tags"] == ["t1"]
    assert version["theme"] == theme
    assert version["custom_metadata"] == TRACK + [{"key": "mood", "value": "calm"}]
    assert version["date_created"].startswith("2026-01-02T03:04:05")
    assert version["timezone"] == "Asia/Kolkata"
    # Tags outlive entries; drop ours so export tag counts elsewhere stay exact.
    delete_tag(get_tag_by_name(_ensure_fixture_user().id, "t1"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"name": "Only the name"},
        {"theme": {"bg_color": "#000000"}},
        {"custom_metadata": TRACK + [{"key": "k", "value": "v"}]},
        {"date_created": "2025-05-05T00:00:00Z"},
    ],
)
async def test_any_field_change_records_a_version(client, make_journal, change):
    entry_id = await _new_entry(client, make_journal, custom_metadata=TRACK)
    await _checkout(client, entry_id)
    await _commit(client, entry_id)  # initial version
    assert len(await _versions(client, entry_id)) == 1

    await _checkout(client, entry_id)
    await _save(client, entry_id, 1, **change)
    await _commit(client, entry_id)
    assert len(await _versions(client, entry_id)) == 2


@pytest.mark.asyncio
async def test_unchanged_commit_records_no_version(client, make_journal):
    entry_id = await _new_entry(client, make_journal, custom_metadata=TRACK)
    for rev in (1, 2):
        await _checkout(client, entry_id)
        # Saving the same state again is not a change.
        await _save(client, entry_id, rev, body="<p>v0</p>")
        await _commit(client, entry_id)
    assert len(await _versions(client, entry_id)) == 1


@pytest.mark.asyncio
async def test_no_versions_without_track_versions(client, make_journal):
    entry_id = await _new_entry(client, make_journal)
    await _checkout(client, entry_id)
    await _save(client, entry_id, 1, body="<p>changed</p>")
    committed = await _commit(client, entry_id)
    assert committed.json()["body"] == "<p>changed</p>"
    assert await _versions(client, entry_id) == []


@pytest.mark.asyncio
async def test_idle_drafts_are_committed_and_released(client, make_journal):
    entry_id = await _new_entry(client, make_journal)
    await _checkout(client, entry_id)
    await _save(client, entry_id, 1, body="<p>left open</p>")

    # Not idle yet: a cutoff in the past leaves it alone.
    commit_stale_entry_drafts(utcnow() - timedelta(minutes=5))
    assert get_entry_draft(entry_id) is not None

    commit_stale_entry_drafts(utcnow() + timedelta(seconds=1))
    assert get_entry_draft(entry_id) is None
    assert (await client.get(f"/entries/{entry_id}")).json()["body"] == "<p>left open</p>"

    # The open editor's next save finds no holder and can simply check out again.
    lost = await _save(client, entry_id, 2, body="<p>more</p>")
    assert lost.json()["detail"]["holder"] is None
    assert (await _checkout(client, entry_id)).status_code == 200


@pytest.mark.asyncio
async def test_binning_commits_the_draft(client, make_journal):
    entry_id = await _new_entry(client, make_journal)
    await _checkout(client, entry_id)
    await _save(client, entry_id, 1, body="<p>unsaved work</p>")
    assert (await client.delete(f"/entries/{entry_id}")).status_code == 204
    assert get_entry_draft(entry_id) is None
    binned = (await client.get("/entries/bin")).json()
    assert next(e for e in binned if e["id"] == entry_id)["body"] == "<p>unsaved work</p>"
    # The editor's next autosave learns the entry is gone.
    assert (await _save(client, entry_id, 2, body="<p>x</p>")).status_code == 404


@pytest.mark.asyncio
async def test_trim_media_keeps_media_only_in_a_draft(
    client, make_journal, enable_privileged_mode
):
    entry_id = await _new_entry(client, make_journal)
    upload = await client.post(
        "/media/upload",
        data={"entry_id": entry_id},
        files={"file": ("pic.png", b"\x89PNG" + b"X" * 32, "image/png")},
    )
    url = upload.json()["resource_path"]
    await _checkout(client, entry_id)
    await _save(client, entry_id, 1, body=f'<p><img src="{url}"></p>')

    await trim_unreferenced_media_for_user(_ensure_fixture_user().id)
    assert (await client.get(f"/media/{upload.json()['id']}")).status_code == 200
    await _commit(client, entry_id)


@pytest.mark.asyncio
async def test_draft_theme_audio_must_be_audio_media(client, make_journal):
    entry_id = await _new_entry(client, make_journal)
    upload = await client.post(
        "/media/upload",
        data={"entry_id": entry_id},
        files={"file": ("pic.png", b"\x89PNG" + b"X" * 32, "image/png")},
    )
    await _checkout(client, entry_id)
    res = await _save(client, entry_id, 1, theme={"audio": upload.json()["id"]})
    assert res.status_code == 422
    await _commit(client, entry_id)
