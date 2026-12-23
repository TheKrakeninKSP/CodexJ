import pytest

from backend.models.entry import (
    EntryCreate,
    EntryMoveRequest,
    EntryRestoreRequest,
    EntrySearchRequest,
    EntryTheme,
    EntryUpdateRequest,
)
from tests.conftest import save_entry


# test entry creation
@pytest.mark.asyncio
async def test_create_entry(client, make_workspace, make_journal):
    workspace_id = make_workspace
    journal_id = make_journal

    payload = EntryCreate(
        tags=["test_type"],
        body={"ops": [{"insert": "Hello, world!\n"}]},
        name="test entry",
        timezone="Asia/Kolkata",
    )
    response = await client.post(
        f"/journals/{journal_id}/entries", json=payload.model_dump()
    )
    assert response.status_code == 201
    data = response.json()
    assert data["tags"] == payload.tags
    assert data["body"] == payload.body
    assert data["name"] == payload.name
    assert data["timezone"] == payload.timezone
    assert data["is_deleted"] is False


# test entry listing by creating 3 entries and checking existence of all 3
@pytest.mark.asyncio
async def test_list_entries(client, make_workspace, make_journal):
    workspace_id = make_workspace
    journal_id = make_journal

    entry_names = ["Entry 1", "Entry 2", "Entry 3"]
    for name in entry_names:
        payload = EntryCreate(
            tags=["test_type"],
            body={"ops": [{"insert": f"{name} content\n"}]},
            name=name,
            timezone="Asia/Kolkata",
        )
        response = await client.post(
            f"/journals/{journal_id}/entries", json=payload.model_dump()
        )
        assert response.status_code == 201

    list_response = await client.get(f"/journals/{journal_id}/entries")
    assert list_response.status_code == 200
    data = list_response.json()
    returned_names = [e["name"] for e in data]
    for name in entry_names:
        assert name in returned_names


# test entry retrieval
@pytest.mark.asyncio
async def test_get_entry(client, make_workspace, make_journal):
    workspace_id = make_workspace
    journal_id = make_journal

    payload = EntryCreate(
        tags=["test_type"],
        body={"ops": [{"insert": "Hello, world!\n"}]},
        name="test entry",
        timezone="Asia/Kolkata",
    )
    create_response = await client.post(
        f"/journals/{journal_id}/entries", json=payload.model_dump()
    )
    assert create_response.status_code == 201
    entry_id = create_response.json()["id"]

    get_response = await client.get(f"/entries/{entry_id}")
    assert get_response.status_code == 200
    data = get_response.json()
    assert data["tags"] == payload.tags
    assert data["body"] == payload.body
    assert data["name"] == payload.name
    assert data["timezone"] == payload.timezone


# test entry retrieval with invalid id
@pytest.mark.asyncio
async def test_get_entry_invalid_id(
    client, make_workspace, make_journal, make_invalid_id
):
    workspace_id = make_workspace
    journal_id = make_journal
    invalid_id = make_invalid_id

    get_response = await client.get(f"/entries/{invalid_id}")
    assert get_response.status_code == 404


# test entry update
@pytest.mark.asyncio
async def test_update_entry(client, make_workspace, make_journal):
    workspace_id = make_workspace
    journal_id = make_journal

    payload = EntryCreate(
        tags=["test_type"],
        body={"ops": [{"insert": "Hello, world!\n"}]},
        name="test entry",
        timezone="Asia/Kolkata",
    )
    create_response = await client.post(
        f"/journals/{journal_id}/entries", json=payload.model_dump()
    )
    assert create_response.status_code == 201
    entry_id = create_response.json()["id"]

    update_payload = EntryUpdateRequest(
        tags=["updated_type"],
        body={"ops": [{"insert": "Updated content\n"}]},
        name="updated entry",
    )
    update_response = await save_entry(client,
        f"/entries/{entry_id}",
        content=update_payload.model_dump_json(),
        headers={"Content-Type": "application/json"},
    )
    assert update_response.status_code == 200
    data = update_response.json()
    assert data["tags"] == update_payload.tags
    assert data["body"] == update_payload.body
    assert data["name"] == update_payload.name
    assert data["date_created"] == create_response.json()["date_created"]

    # update timezone
    tz_payload = EntryUpdateRequest(
        timezone="America/New_York",
    )
    tz_response = await save_entry(client,
        f"/entries/{entry_id}",
        content=tz_payload.model_dump_json(),
        headers={"Content-Type": "application/json"},
    )
    assert tz_response.status_code == 200
    assert tz_response.json()["timezone"] == "America/New_York"

    # verify timezone persists on GET
    get_response = await client.get(f"/entries/{entry_id}")
    assert get_response.status_code == 200
    assert get_response.json()["timezone"] == "America/New_York"


# partial updates must not wipe fields that were not sent, and a name can be cleared
@pytest.mark.asyncio
async def test_update_entry_partial_preserves_fields(
    client, make_workspace, make_journal
):
    journal_id = make_journal

    payload = EntryCreate(
        tags=["test_type"],
        body={"ops": [{"insert": "Hello, world!\n"}]},
        name="test entry",
        timezone="Asia/Kolkata",
        custom_metadata=[{"key": "mood", "value": "calm"}],
    )
    create_response = await client.post(
        f"/journals/{journal_id}/entries", json=payload.model_dump()
    )
    assert create_response.status_code == 201
    entry_id = create_response.json()["id"]

    tags_response = await save_entry(client, f"/entries/{entry_id}", json={"tags": ["other"]})
    assert tags_response.status_code == 200
    data = tags_response.json()
    assert data["custom_metadata"] == [{"key": "mood", "value": "calm"}]
    assert data["body"] == payload.body

    metadata_response = await save_entry(client,
        f"/entries/{entry_id}",
        json={"custom_metadata": [{"key": "place", "value": "home"}]},
    )
    assert metadata_response.status_code == 200
    assert metadata_response.json()["custom_metadata"] == [
        {"key": "place", "value": "home"}
    ]

    clear_response = await save_entry(client, f"/entries/{entry_id}", json={"name": ""})
    assert clear_response.status_code == 200
    assert clear_response.json()["name"] == ""


# media_refs are derived from the body, so updates that omit the body must keep them
@pytest.mark.asyncio
async def test_update_entry_without_body_preserves_media_refs(
    client, make_workspace, make_journal
):
    journal_id = make_journal
    image_url = "/media/1/photo.png"

    payload = EntryCreate(
        tags=["test_type"],
        body={"ops": [{"insert": {"image": image_url}}, {"insert": "\n"}]},
        name="with media",
        timezone="Asia/Kolkata",
    )
    create_response = await client.post(
        f"/journals/{journal_id}/entries", json=payload.model_dump()
    )
    assert create_response.status_code == 201
    entry_id = create_response.json()["id"]

    # media_refs are populated on first body update
    body_response = await save_entry(client,
        f"/entries/{entry_id}", json={"body": payload.body}
    )
    assert body_response.status_code == 200
    assert body_response.json()["media_refs"] == [image_url]

    # timezone-only update must not touch media_refs or body
    tz_response = await save_entry(client,
        f"/entries/{entry_id}", json={"timezone": "America/New_York"}
    )
    assert tz_response.status_code == 200
    data = tz_response.json()
    assert data["media_refs"] == [image_url]
    assert data["body"] == payload.body

    # the full-model serialization used by other tests (nulls included) is also safe
    null_response = await save_entry(client,
        f"/entries/{entry_id}",
        content=EntryUpdateRequest(name="renamed").model_dump_json(),
        headers={"Content-Type": "application/json"},
    )
    assert null_response.status_code == 200
    assert null_response.json()["media_refs"] == [image_url]

    # replacing the body with one that has no media clears the refs
    clear_response = await save_entry(client,
        f"/entries/{entry_id}",
        json={"body": {"ops": [{"insert": "no media\n"}]}},
    )
    assert clear_response.status_code == 200
    assert clear_response.json()["media_refs"] == []


# test entry deletion
@pytest.mark.asyncio
async def test_delete_entry(
    client, make_workspace, make_journal, enable_privileged_mode
):
    initial_count_res = await client.get("/entries/bin/count")
    assert initial_count_res.status_code == 200
    initial_count = initial_count_res.json()["count"]

    workspace_id = make_workspace
    journal_id = make_journal

    payload = EntryCreate(
        tags=["test_type"],
        body={"ops": [{"insert": "Hello, world!\n"}]},
        name="test entry",
    ).model_dump()

    create_response = await client.post(f"/journals/{journal_id}/entries", json=payload)
    assert create_response.status_code == 201
    entry_id = create_response.json()["id"]

    delete_response = await client.delete(f"/entries/{entry_id}")
    assert delete_response.status_code == 204

    get_response = await client.get(f"/entries/{entry_id}")
    assert get_response.status_code == 404

    bin_response = await client.get("/entries/bin")
    assert bin_response.status_code == 200
    binned_entry = next(item for item in bin_response.json() if item["id"] == entry_id)
    assert binned_entry["is_deleted"] is True
    assert binned_entry["deleted_from_workspace_id"] == workspace_id
    assert binned_entry["deleted_from_journal_id"] == journal_id

    count_response = await client.get("/entries/bin/count")
    assert count_response.status_code == 200
    assert count_response.json()["count"] == initial_count + 1


@pytest.mark.asyncio
async def test_restore_entry(
    client, make_workspace, make_journal, enable_privileged_mode
):
    workspace_id = make_workspace
    journal_id = make_journal

    entry_res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["restore_type"],
            body={"ops": [{"insert": "Restore me\n"}]},
            name="Restore Entry",
        ).model_dump(),
    )
    entry_id = entry_res.json()["id"]

    delete_res = await client.delete(f"/entries/{entry_id}")
    assert delete_res.status_code == 204

    restore_res = await client.post(
        f"/entries/{entry_id}/restore",
        json=EntryRestoreRequest(
            workspace_id=workspace_id, journal_id=journal_id
        ).model_dump(),
    )
    assert restore_res.status_code == 200
    restored = restore_res.json()
    assert restored["journal_id"] == journal_id
    assert restored["is_deleted"] is False
    assert restored["deleted_at"] is None

    bin_res = await client.get("/entries/bin")
    assert all(item["id"] != entry_id for item in bin_res.json())

    target_entries = await client.get(f"/journals/{journal_id}/entries")
    assert any(item["id"] == entry_id for item in target_entries.json())


@pytest.mark.asyncio
async def test_purge_deleted_entry(
    client, make_workspace, make_journal, enable_privileged_mode
):
    initial_count_res = await client.get("/entries/bin/count")
    assert initial_count_res.status_code == 200
    initial_count = initial_count_res.json()["count"]

    workspace_id = make_workspace
    journal_id = make_journal

    entry_res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["purge_type"],
            body={"ops": [{"insert": "Purge me\n"}]},
            name="Purge Entry",
        ).model_dump(),
    )
    entry_id = entry_res.json()["id"]

    assert (await client.delete(f"/entries/{entry_id}")).status_code == 204

    deleted_count_res = await client.get("/entries/bin/count")
    assert deleted_count_res.status_code == 200
    assert deleted_count_res.json()["count"] == initial_count + 1

    purge_res = await client.delete(f"/entries/{entry_id}/purge")
    assert purge_res.status_code == 204

    bin_res = await client.get("/entries/bin")
    assert all(item["id"] != entry_id for item in bin_res.json())

    count_res = await client.get("/entries/bin/count")
    assert count_res.status_code == 200
    assert count_res.json()["count"] == initial_count


@pytest.mark.asyncio
async def test_search_entries_excludes_deleted_entries(
    client, make_workspace, make_journal, enable_privileged_mode
):
    workspace_id = make_workspace
    journal_id = make_journal

    entry_res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["search_type"],
            body={"ops": [{"insert": "Look for vanished text\n"}]},
            name="Vanished Entry",
        ).model_dump(),
    )
    entry_id = entry_res.json()["id"]
    assert (await client.delete(f"/entries/{entry_id}")).status_code == 204

    search_res = await client.post(
        "/entries/search",
        json=EntrySearchRequest(q="vanished").model_dump(),
    )
    assert search_res.status_code == 200
    assert all(item["id"] != entry_id for item in search_res.json())


@pytest.mark.asyncio
async def test_delete_entry_does_not_require_privileged_mode(
    client, make_workspace, make_journal
):
    journal_id = make_journal

    entry_res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["test_type"],
            body={"ops": [{"insert": "Restricted delete\n"}]},
            name="restricted entry",
        ).model_dump(),
    )
    assert entry_res.status_code == 201
    entry_id = entry_res.json()["id"]

    delete_res = await client.delete(f"/entries/{entry_id}")
    assert delete_res.status_code == 204

    bin_res = await client.get("/entries/bin")
    assert bin_res.status_code == 200
    assert any(item["id"] == entry_id for item in bin_res.json())


@pytest.mark.asyncio
async def test_restore_entry_does_not_require_privileged_mode(
    client, make_workspace, make_journal
):
    """Restoring out of the bin is recoverable too, so it needs no sudo."""
    workspace_id = make_workspace
    journal_id = make_journal

    entry_res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["test_type"],
            body={"ops": [{"insert": "Restore without sudo"}]},
            name="restorable entry",
        ).model_dump(),
    )
    assert entry_res.status_code == 201
    entry_id = entry_res.json()["id"]

    assert (await client.delete(f"/entries/{entry_id}")).status_code == 204

    restore_res = await client.post(
        f"/entries/{entry_id}/restore",
        json=EntryRestoreRequest(
            workspace_id=workspace_id, journal_id=journal_id
        ).model_dump(),
    )
    assert restore_res.status_code == 200
    assert restore_res.json()["journal_id"] == journal_id

    bin_res = await client.get("/entries/bin")
    assert bin_res.status_code == 200
    assert all(item["id"] != entry_id for item in bin_res.json())


@pytest.mark.asyncio
async def test_purge_entry_still_requires_privileged_mode(
    client, make_workspace, make_journal
):
    """Purging is irreversible, so it stays behind sudo."""
    journal_id = make_journal

    entry_res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["test_type"],
            body={"ops": [{"insert": "Purge guard"}]},
            name="purge guarded entry",
        ).model_dump(),
    )
    assert entry_res.status_code == 201
    entry_id = entry_res.json()["id"]

    assert (await client.delete(f"/entries/{entry_id}")).status_code == 204

    purge_res = await client.delete(f"/entries/{entry_id}/purge")
    assert purge_res.status_code == 403
    assert "privileged mode required" in purge_res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_search_entries_matches_name_metadata_and_body(
    client, make_workspace, make_journal
):
    workspace_id = make_workspace
    journal_id = make_journal

    entries = [
        EntryCreate(
            tags=["daily"],
            name="Morning Run",
            body={"ops": [{"insert": "Went for a long run today\n"}]},
            custom_metadata=[{"key": "mood", "value": "energized"}],
        ),
        EntryCreate(
            tags=["idea"],
            name="App Sketch",
            body={"ops": [{"insert": "Drafted API search improvements\n"}]},
            custom_metadata=[{"key": "topic", "value": "backend"}],
        ),
    ]

    for entry_create in entries:
        create_res = await client.post(
            f"/journals/{journal_id}/entries", json=entry_create.model_dump()
        )
        assert create_res.status_code == 201

    # Name search
    by_name = await client.post(
        "/entries/search", json=EntrySearchRequest(q="Morning").model_dump()
    )
    assert by_name.status_code == 200
    assert any(item["name"] == "Morning Run" for item in by_name.json())

    # Metadata key search
    by_metadata_key = await client.post(
        "/entries/search", json=EntrySearchRequest(q="topic").model_dump()
    )
    assert by_metadata_key.status_code == 200
    assert any(item["name"] == "App Sketch" for item in by_metadata_key.json())

    # Body content search
    by_body = await client.post(
        "/entries/search", json=EntrySearchRequest(q="improvements").model_dump()
    )
    assert by_body.status_code == 200
    assert any(item["name"] == "App Sketch" for item in by_body.json())


@pytest.mark.asyncio
async def test_search_entries_supports_filter_only_and_pagination(
    client, make_workspace, make_journal
):
    workspace_id = make_workspace
    journal_id = make_journal

    for i in range(3):
        create_res = await client.post(
            f"/journals/{journal_id}/entries",
            json=EntryCreate(
                tags=["daily"],
                name=f"Entry {i}",
                body={"ops": [{"insert": f"Payload {i}\n"}]},
            ).model_dump(),
        )
        assert create_res.status_code == 201

    page_1 = await client.post(
        "/entries/search",
        json=EntrySearchRequest(journal_id=journal_id, tags=["daily"]).model_dump(),
        params={"limit": 2, "offset": 0},
    )
    assert page_1.status_code == 200
    assert len(page_1.json()) == 2

    page_2 = await client.post(
        "/entries/search",
        json=EntrySearchRequest(journal_id=journal_id, tags=["daily"]).model_dump(),
        params={"limit": 2, "offset": 2},
    )
    assert page_2.status_code == 200
    assert len(page_2.json()) == 1


@pytest.mark.asyncio
async def test_search_entries_tag_mode_all_vs_any(client, make_workspace, make_journal):
    journal_id = make_journal

    for name, tags in [("Both", ["alpha", "beta"]), ("Alpha", ["alpha"]), ("Beta", ["beta"]), ("None", [])]:
        create_res = await client.post(
            f"/journals/{journal_id}/entries",
            json=EntryCreate(tags=tags, name=name, body={"ops": [{"insert": "x\n"}]}).model_dump(),
        )
        assert create_res.status_code == 201

    async def names(mode=None):
        payload = EntrySearchRequest(journal_id=journal_id, tags=["alpha", "beta"]).model_dump()
        if mode is not None:
            payload["tag_mode"] = mode
        res = await client.post("/entries/search", json=payload)
        assert res.status_code == 200
        return {item["name"] for item in res.json()}

    assert await names() == {"Both"}  # default stays AND
    assert await names("all") == {"Both"}
    assert await names("any") == {"Both", "Alpha", "Beta"}

    bad = await client.post(
        "/entries/search",
        json={"journal_id": journal_id, "tags": ["alpha"], "tag_mode": "xor"},
    )
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_search_entries_rejects_invalid_date_range(client):
    res = await client.post(
        "/entries/search",
        json=EntrySearchRequest(
            q="daily",
            from_date="2025-01-10T00:00:00Z",
            to_date="2025-01-01T00:00:00Z",
        ).model_dump(mode="json"),
    )
    assert res.status_code == 400
    assert "invalid date range" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_search_entries_denies_foreign_journal_access(
    client, make_workspace, make_journal, make_invalid_id
):
    journal_id = make_invalid_id
    assert journal_id != make_journal

    res = await client.post(
        "/entries/search",
        json=EntrySearchRequest(q="anything", journal_id=journal_id).model_dump(),
    )
    assert res.status_code == 404
    assert "journal not found" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_search_entries_combines_query_and_filters(
    client, make_workspace, make_journal
):
    workspace_id = make_workspace
    journal_id = make_journal

    entries = [
        EntryCreate(
            tags=["daily"],
            name="Focus Session",
            body={"ops": [{"insert": "Alpha project deep work\n"}]},
            date_created="2025-01-05T10:00:00Z",
        ),
        EntryCreate(
            tags=["daily"],
            name="Focus Session",
            body={"ops": [{"insert": "Alpha notes outside date window\n"}]},
            date_created="2025-02-05T10:00:00Z",
        ),
        EntryCreate(
            tags=["idea"],
            name="Focus Session",
            body={"ops": [{"insert": "Alpha but wrong type\n"}]},
            date_created="2025-01-06T10:00:00Z",
        ),
        EntryCreate(
            tags=["daily"],
            name="Other Name",
            body={"ops": [{"insert": "Alpha but wrong name\n"}]},
            date_created="2025-01-07T10:00:00Z",
        ),
    ]

    await client.post(
        f"/journals/{journal_id}/entries",
        content=entries[0].model_dump_json(),
        headers={"Content-Type": "application/json"},
    )
    await client.post(
        f"/journals/{journal_id}/entries",
        content=entries[1].model_dump_json(),
        headers={"Content-Type": "application/json"},
    )
    await client.post(
        f"/journals/{journal_id}/entries",
        content=entries[2].model_dump_json(),
        headers={"Content-Type": "application/json"},
    )
    await client.post(
        f"/journals/{journal_id}/entries",
        content=entries[3].model_dump_json(),
        headers={"Content-Type": "application/json"},
    )

    res = await client.post(
        "/entries/search",
        json=EntrySearchRequest(
            q="alpha",
            journal_id=journal_id,
            tags=["daily"],
            name="Focus",
            from_date="2025-01-01T00:00:00Z",
            to_date="2025-01-31T23:59:59Z",
        ).model_dump(mode="json"),
    )
    assert res.status_code == 200
    results = res.json()
    assert len(results) == 1
    assert results[0]["name"] == "Focus Session"
    assert "daily" in results[0]["tags"]


@pytest.mark.asyncio
async def test_create_entry_with_multiple_tags(client, make_workspace, make_journal):
    workspace_id = make_workspace
    journal_id = make_journal

    res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["journal", "reflection", "dream"],
            name="Multi-Tag Entry",
            body={"ops": [{"insert": "Multiple tags test\n"}]},
        ).model_dump(),
    )
    assert res.status_code == 201
    data = res.json()
    assert set(data["tags"]) == {"journal", "reflection", "dream"}


@pytest.mark.asyncio
async def test_update_entry_with_custom_date(client, make_workspace, make_journal):
    workspace_id = make_workspace
    journal_id = make_journal

    create_res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["note"],
            name="Date Entry",
            body={"ops": [{"insert": "Test\n"}]},
        ).model_dump(),
    )
    assert create_res.status_code == 201
    entry_id = create_res.json()["id"]

    custom_iso = "2020-06-15T14:30:00Z"
    update_res = await save_entry(client,
        f"/entries/{entry_id}",
        content=EntryUpdateRequest(date_created=custom_iso).model_dump_json(),
        headers={"Content-Type": "application/json"},
    )
    assert update_res.status_code == 200
    assert update_res.json()["date_created"].startswith("2020-06-15")


@pytest.mark.asyncio
async def test_move_entry_to_another_journal(
    client, make_workspace, make_journal, make_alternate_journal, enable_privileged_mode
):
    workspace_id = make_workspace
    src_journal_id = make_journal
    dst_journal_id = make_alternate_journal

    entry_res = await client.post(
        f"/journals/{src_journal_id}/entries",
        json=EntryCreate(
            tags=["note"],
            name="Move Me",
            body={"ops": [{"insert": "Moving this entry\n"}]},
        ).model_dump(),
    )
    assert entry_res.status_code == 201
    entry_id = entry_res.json()["id"]

    move_res = await client.patch(
        f"/entries/{entry_id}/move",
        json=EntryMoveRequest(journal_id=dst_journal_id).model_dump(),
    )
    assert move_res.status_code == 200
    assert move_res.json()["journal_id"] == dst_journal_id

    # Should appear in destination journal
    dst_entries = await client.get(f"/journals/{dst_journal_id}/entries")
    assert any(e["id"] == entry_id for e in dst_entries.json())

    # Should not appear in source journal
    src_entries = await client.get(f"/journals/{src_journal_id}/entries")
    assert all(e["id"] != entry_id for e in src_entries.json())


@pytest.mark.asyncio
async def test_move_entry_requires_privileged_mode(
    client, make_workspace, make_journal, make_alternate_journal
):
    workspace_id = make_workspace
    journal_id = make_journal
    dst_journal_id = make_alternate_journal

    entry_res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["note"],
            name="Restricted Move",
            body={"ops": [{"insert": "Test\n"}]},
        ).model_dump(),
    )
    assert entry_res.status_code == 201
    entry_id = entry_res.json()["id"]

    move_res = await client.patch(
        f"/entries/{entry_id}/move",
        json=EntryMoveRequest(journal_id=dst_journal_id).model_dump(),
    )
    assert move_res.status_code == 403


@pytest.mark.asyncio
async def test_update_entry_theme(client, make_journal):
    journal_id = make_journal

    entry_res = await client.post(
        f"/journals/{journal_id}/entries",
        json=EntryCreate(
            tags=["note"],
            name="Theme Test",
            body={"ops": [{"insert": "Testing theme\n"}]},
        ).model_dump(),
    )
    assert entry_res.status_code == 201
    entry_id = entry_res.json()["id"]

    # upload media as audio
    media_content = b"X" * (1024 * 1024)
    files = {
        "file": ("test.mp3", media_content, "audio/mpeg"),
    }
    response = await client.post(
        "/media/upload", data={"entry_id": entry_id}, files=files
    )
    media_id = response.json()["id"]

    update_res = await save_entry(client,
        f"/entries/{entry_id}",
        content=EntryUpdateRequest(
            theme=EntryTheme(bg_color="#ffffff", font_color="#000000", audio=media_id)
        ).model_dump_json(),
        headers={"Content-Type": "application/json"},
    )
    assert update_res.status_code == 200
    assert update_res.json()["theme"]["bg_color"] == "#ffffff"
    assert update_res.json()["theme"]["font_color"] == "#000000"
    assert update_res.json()["theme"]["audio"] == media_id


@pytest.mark.asyncio
async def test_entry_theme_audio_start(client, make_journal):
    res = await client.post(
        f"/journals/{make_journal}/entries",
        json={"name": "Start", "body": {"ops": [{"insert": "x\n"}]}, "tags": []},
    )
    entry_id = res.json()["id"]
    update = {"tags": [], "theme": {"audio_start": 95}}
    ok = await save_entry(client, f"/entries/{entry_id}", json=update)
    assert ok.status_code == 200, ok.text
    assert ok.json()["theme"]["audio_start"] == 95

    update["theme"]["audio_start"] = -1
    bad = await save_entry(client, f"/entries/{entry_id}", json=update)
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_purge_entry_with_versions(client, make_journal, enable_privileged_mode):
    res = await client.post(
        f"/journals/{make_journal}/entries",
        json={"name": "Versioned", "body": "<p>a</p>", "tags": [],
              "custom_metadata": [{"key": "track-versions", "value": "true"}]},
    )
    entry_id = res.json()["id"]
    assert (await save_entry(client, f"/entries/{entry_id}", json={"body": "<p>b</p>"})).status_code == 200
    assert (await client.get(f"/entries/{entry_id}/versions")).json()
    assert (await client.delete(f"/entries/{entry_id}")).status_code == 204
    assert (await client.delete(f"/entries/{entry_id}/purge")).status_code == 204
    assert (await client.get(f"/entries/{entry_id}")).status_code == 404


@pytest.mark.asyncio
async def test_search_entries_scoped_to_workspace(
    client, make_workspace, make_journal, make_alternate_workspace
):
    other_journal = await client.post(
        f"/workspaces/{make_workspace}/journals", json={"name": "Second"}
    )
    elsewhere_journal = await client.post(
        f"/workspaces/{make_alternate_workspace}/journals", json={"name": "Elsewhere"}
    )
    ids = {}
    for key, journal_id in (
        ("first", make_journal),
        ("second", other_journal.json()["id"]),
        ("elsewhere", elsewhere_journal.json()["id"]),
    ):
        res = await client.post(
            f"/journals/{journal_id}/entries",
            json={
                "name": f"wsscope {key}",
                "body": {"ops": [{"insert": "x\n"}]},
                "tags": [],
            },
        )
        assert res.status_code == 201
        ids[key] = res.json()["id"]

    res = await client.post(
        "/entries/search",
        json=EntrySearchRequest(q="wsscope", workspace_id=make_workspace).model_dump(),
    )
    assert res.status_code == 200
    assert {e["id"] for e in res.json()} == {ids["first"], ids["second"]}


@pytest.mark.asyncio
async def test_search_entries_denies_foreign_workspace(client, make_invalid_id):
    res = await client.post(
        "/entries/search",
        json=EntrySearchRequest(q="anything", workspace_id=make_invalid_id).model_dump(),
    )
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_search_entries_ranks_title_matches_first(client, make_journal):
    # Created oldest first: the title match is the oldest, so date order alone
    # would put it last.
    specs = [
        ("title", "Lighthouse notes", "nothing here\n", "2025-01-01T00:00:00Z"),
        ("body", "Tuesday", "saw the lighthouse again\n", "2025-02-01T00:00:00Z"),
        ("tag", "Wednesday", "plain\n", "2025-03-01T00:00:00Z"),
    ]
    ids = {}
    for key, name, text, created in specs:
        res = await client.post(
            f"/journals/{make_journal}/entries",
            json={
                "name": name,
                "body": {"ops": [{"insert": text}]},
                "tags": ["lighthouse"] if key == "tag" else [],
                "date_created": created,
            },
        )
        assert res.status_code == 201
        ids[key] = res.json()["id"]

    res = await client.post(
        "/entries/search",
        json=EntrySearchRequest(q="LIGHTHOUSE", journal_id=make_journal).model_dump(),
    )
    assert res.status_code == 200
    assert [e["id"] for e in res.json()] == [ids["title"], ids["tag"], ids["body"]]
