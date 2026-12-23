import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from backend.database.querying import (
    DraftSaveStatus,
    commit_entry_draft,
    count_deleted_entries,
    create_entry,
    ensure_user_tags,
    get_entries_by_journal_id,
    get_entries_for_user,
    get_entry_by_id,
    get_entry_draft,
    get_entry_version_by_id,
    get_entry_versions,
    get_journal_by_id,
    get_workspace_by_id,
    get_media_by_id,
)
from backend.database.querying import checkout_entry as checkout_entry_record
from backend.database.querying import save_entry_draft as save_entry_draft_record
from backend.database.querying import search_entries as search_entry_records
from backend.database.querying import update_entry as update_entry_record
from backend.database.structural import (
    EntryDraftModel,
    EntryModel,
    EntryVersionModel,
    UserModel,
)
from backend.models.entry import (
    BinCountOut,
    BinEntryOut,
    EntryCheckoutHolder,
    EntryCheckoutOut,
    EntryCheckoutRequest,
    EntryCheckoutStatus,
    EntryCommitRequest,
    EntryCreate,
    EntryDraftSaveOut,
    EntryDraftSaveRequest,
    EntryMove,
    EntryMoveRequest,
    EntryOut,
    EntryPreview,
    EntryRestore,
    EntryRestoreRequest,
    EntrySearch,
    EntrySearchRequest,
    EntryTheme,
    EntryVersionOut,
)
from backend.type_defs import MediaType, id_type
from backend.utils.auth import (
    assert_journal_access,
    assert_workspace_owner,
    get_current_user,
    require_privileged_mode,
)
from backend.utils.common import utcnow
from backend.utils.data_management import (
    cleanup_binned_containers,
    recursive_delete_entry,
    soft_delete_entry,
)
from backend.utils.media import entry_media_refs

router = APIRouter(tags=["entries"])


def _json_value(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _ensure_utc(dt: datetime) -> datetime:
    """Ensure a datetime is timezone-aware with UTC timezone."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _validate_entry_theme(theme: EntryTheme) -> bool:
    if theme.bg_color is not None and not theme.bg_color.startswith("#"):
        return False
    if theme.font_color is not None and not theme.font_color.startswith("#"):
        return False
    if theme.audio is not None:
        media = get_media_by_id(theme.audio)
        if not media:
            raise ValueError("audio must reference a valid media")
        if not media.media_type == MediaType.audio:
            raise ValueError("audio must reference a valid audio")

    return True


def _fmt(entry: EntryModel) -> EntryOut:
    return EntryOut(
        id=entry.id,
        journal_id=entry.journal_id,
        tags=_json_value(entry.tags, []),
        name=entry.name,
        timezone=entry.timezone,
        body=_json_value(entry.body, {}),
        custom_metadata=_json_value(entry.custom_metadata, []),
        theme=_json_value(entry.theme, None),
        media_refs=_json_value(entry.media_refs, []),
        date_created=_ensure_utc(entry.date_created),
        updated_at=_ensure_utc(entry.updated_at),
        is_deleted=entry.is_deleted,
        deleted_at=_ensure_utc(entry.deleted_at) if entry.deleted_at else None,
        deleted_from_workspace_id=entry.deleted_from_workspace_id,
        deleted_from_journal_id=entry.deleted_from_journal_id,
    )


def _get_live_entry(entry_id: id_type) -> EntryModel:
    entry = get_entry_by_id(entry_id)
    if not entry or entry.is_deleted:
        raise HTTPException(404, "Entry not found")
    return entry


@router.get("/journals/{journal_id}/entries", response_model=list[EntryPreview])
async def list_entries(
    journal_id: id_type,
    user: UserModel = Depends(get_current_user),
):
    assert_journal_access(journal_id, user.id)
    entries = [
        entry for entry in get_entries_by_journal_id(journal_id) if not entry.is_deleted
    ]
    return [
        EntryPreview(
            id=entry.id,
            journal_id=entry.journal_id,
            tags=_json_value(entry.tags, []),
            name=entry.name,
            date_created=_ensure_utc(entry.date_created),
            updated_at=_ensure_utc(entry.updated_at),
            theme=_json_value(entry.theme, None),
        )
        for entry in entries
    ]


@router.post("/journals/{journal_id}/entries", response_model=EntryOut, status_code=201)
async def add_entry(
    journal_id: id_type,
    payload: EntryCreate,
    user: UserModel = Depends(get_current_user),
):
    assert_journal_access(journal_id, user.id)
    now = utcnow()
    tags = json.dumps(payload.tags)
    ensure_user_tags(user.id, payload.tags)
    if payload.theme and not _validate_entry_theme(payload.theme):
        raise HTTPException(422, "Invalid entry theme")
    refs = entry_media_refs(
        user.id, payload.body, payload.theme.audio if payload.theme else None
    )
    entry = EntryModel(
        journal_id=journal_id,
        tags=tags,
        name=payload.name,
        timezone=payload.timezone,
        body=json.dumps(payload.body),
        custom_metadata=json.dumps(
            [item.model_dump() for item in payload.custom_metadata]
        ),
        theme=(
            json.dumps(payload.theme.model_dump())
            if payload.theme is not None
            else None
        ),
        media_refs=json.dumps(refs),
        date_created=payload.date_created or now,
        updated_at=now,
    )
    create_entry(entry)
    return _fmt(entry)


@router.post("/entries/search", response_model=list[EntryOut])
async def search_entries(
    search_filter: EntrySearchRequest = Body(...),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: UserModel = Depends(get_current_user),
):
    search_query = (search_filter.q or "").strip()
    if search_filter.q is not None and not search_query:
        raise HTTPException(422, "Query cannot be empty")
    if (
        search_filter.from_date
        and search_filter.to_date
        and search_filter.from_date > search_filter.to_date
    ):
        raise HTTPException(400, "Invalid date range: 'from' must be <= 'to'")
    if search_filter.journal_id is not None:
        assert_journal_access(search_filter.journal_id, user.id)
    if search_filter.workspace_id is not None:
        assert_workspace_owner(search_filter.workspace_id, user.id)
    entries = search_entry_records(
        user_id=user.id,
        search_filter=EntrySearch(
            q=search_query,
            journal_id=search_filter.journal_id,
            workspace_id=search_filter.workspace_id,
            tags=search_filter.tags,
            tag_mode=search_filter.tag_mode,
            name=search_filter.name,
            from_date=search_filter.from_date,
            to_date=search_filter.to_date,
        ),
        offset=offset,
        limit=limit,
    )
    return [_fmt(entry) for entry in entries]


def _fmt_binned(entry: EntryModel) -> BinEntryOut:
    # Binned entries keep journal_id; the journal (and its workspace) may itself
    # be binned, or may have moved to another workspace since.
    journal = get_journal_by_id(entry.journal_id)
    workspace = get_workspace_by_id(journal.workspace_id) if journal else None
    return BinEntryOut(
        **_fmt(entry).model_dump(),
        binned_with_container=entry.binned_with_container,
        original_journal_name=journal.name if journal else None,
        original_workspace_id=workspace.id if workspace else None,
        original_workspace_name=workspace.name if workspace else None,
        original_journal_deleted=(
            journal is None
            or journal.deleted_at is not None
            or (workspace is not None and workspace.deleted_at is not None)
        ),
    )


@router.get("/entries/bin", response_model=list[BinEntryOut])
async def list_deleted_entries(user: UserModel = Depends(get_current_user)):
    return [_fmt_binned(entry) for entry in get_entries_for_user(user.id, deleted=True)]


@router.get("/entries/bin/count", response_model=BinCountOut)
async def count_deleted_entries_route(user: UserModel = Depends(get_current_user)):
    return BinCountOut(count=count_deleted_entries(user.id))


@router.get("/entries/{entry_id}", response_model=EntryOut)
async def get_entry(entry_id: id_type, user: UserModel = Depends(get_current_user)):
    entry = _get_live_entry(entry_id)
    assert_journal_access(entry.journal_id, user.id)
    return _fmt(entry)


# ── Editing: checkout -> autosaved draft -> commit ────────────────────────────
# The editor checks an entry out, autosaves its full state into the draft
# (PUT /draft), and commits on Done / leaving / tab close. A background sweep
# (utils/draft_sweeper.py) commits drafts idle for 5 minutes.


def _holder(draft: EntryDraftModel) -> EntryCheckoutHolder:
    return EntryCheckoutHolder(
        client_id=draft.client_id,
        client_label=draft.client_label,
        checked_out_at=_ensure_utc(draft.checked_out_at),
        last_saved_at=_ensure_utc(draft.last_saved_at),
    )


def _checkout_conflict(code: str, holder: EntryDraftModel | None) -> HTTPException:
    """409 whose detail tells the editor who holds the entry now, if anyone."""
    return HTTPException(
        409,
        {
            "code": code,
            "holder": _holder(holder).model_dump(mode="json") if holder else None,
        },
    )


def _fmt_draft(entry: EntryModel, draft: EntryDraftModel) -> EntryOut:
    """The entry as the editor should see it: with its draft's working copy."""
    return _fmt(entry).model_copy(
        update={
            "tags": _json_value(draft.tags, []),
            "name": draft.name,
            "timezone": draft.timezone,
            "body": _json_value(draft.body, {}),
            "custom_metadata": _json_value(draft.custom_metadata, []),
            "theme": _json_value(draft.theme, None),
            "media_refs": _json_value(draft.media_refs, []),
            "date_created": _ensure_utc(draft.date_created),
        }
    )


@router.post("/entries/{entry_id}/checkout", response_model=EntryCheckoutOut)
async def checkout_entry(
    entry_id: id_type,
    payload: EntryCheckoutRequest,
    user: UserModel = Depends(get_current_user),
):
    """Check an entry out for editing and return its working copy. 409
    `checked_out` when another client holds it, unless `force` takes it over
    (committing the previous holder's draft first)."""
    entry = _get_live_entry(entry_id)
    assert_journal_access(entry.journal_id, user.id)
    draft, holder = checkout_entry_record(
        entry.id, payload.client_id, payload.client_label, payload.force
    )
    if draft is None:
        if holder is None:
            raise HTTPException(404, "Entry not found")
        raise _checkout_conflict("checked_out", holder)
    # A forced takeover may have just committed the previous draft.
    entry = get_entry_by_id(entry.id) or entry
    return EntryCheckoutOut(
        entry=_fmt_draft(entry, draft), rev=draft.rev, holder=_holder(draft)
    )


@router.get("/entries/{entry_id}/checkout", response_model=EntryCheckoutStatus)
async def get_entry_checkout(
    entry_id: id_type,
    user: UserModel = Depends(get_current_user),
):
    """Who has the entry checked out, if anyone."""
    entry = _get_live_entry(entry_id)
    assert_journal_access(entry.journal_id, user.id)
    draft = get_entry_draft(entry.id)
    return EntryCheckoutStatus(holder=_holder(draft) if draft else None)


@router.put("/entries/{entry_id}/draft", response_model=EntryDraftSaveOut)
async def save_entry_draft(
    entry_id: id_type,
    payload: EntryDraftSaveRequest,
    user: UserModel = Depends(get_current_user),
):
    """Autosave into the caller's checked-out draft. A save whose `rev` is not
    newer than the last applied one is ignored (`stale`). 409 `checkout_lost`
    when the caller no longer holds the checkout."""
    entry = _get_live_entry(entry_id)
    assert_journal_access(entry.journal_id, user.id)
    draft = get_entry_draft(entry.id)
    if draft is None or draft.client_id != payload.client_id:
        raise _checkout_conflict("checkout_lost", draft)

    if payload.theme is not None:
        try:
            valid_theme = _validate_entry_theme(payload.theme)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not valid_theme:
            raise HTTPException(422, "Invalid entry theme")

    values: dict[str, Any] = {}
    if payload.tags is not None:
        values["tags"] = json.dumps(payload.tags)
        ensure_user_tags(user.id, payload.tags)
    if payload.body is not None:
        values["body"] = json.dumps(payload.body)
    if payload.name is not None:
        values["name"] = payload.name
    if payload.custom_metadata is not None:
        values["custom_metadata"] = json.dumps(
            [item.model_dump() for item in payload.custom_metadata]
        )
    if payload.theme is not None:
        values["theme"] = json.dumps(payload.theme.model_dump())
    if payload.timezone is not None:
        values["timezone"] = payload.timezone
    if payload.date_created is not None:
        values["date_created"] = payload.date_created
    # Media refs follow the body and background audio of the resulting state.
    if payload.body is not None or payload.theme is not None:
        body = payload.body if payload.body is not None else _json_value(draft.body, {})
        theme = (
            payload.theme.model_dump()
            if payload.theme is not None
            else _json_value(draft.theme, None)
        )
        audio_id = theme.get("audio") if isinstance(theme, dict) else None
        values["media_refs"] = json.dumps(entry_media_refs(user.id, body, audio_id))

    status, saved = save_entry_draft_record(
        entry.id, payload.client_id, payload.rev, values
    )
    if status == DraftSaveStatus.lost or saved is None:
        raise _checkout_conflict("checkout_lost", saved)
    return EntryDraftSaveOut(
        rev=saved.rev,
        saved_at=_ensure_utc(saved.last_saved_at),
        stale=status == DraftSaveStatus.stale,
    )


@router.post("/entries/{entry_id}/commit", response_model=EntryOut)
async def commit_entry(
    entry_id: id_type,
    payload: EntryCommitRequest,
    user: UserModel = Depends(get_current_user),
):
    """Commit the caller's draft onto the entry - recording a version when
    track-versions is on and anything changed - and release the checkout.
    A no-op when nothing is checked out; 409 when another client holds it."""
    entry = _get_live_entry(entry_id)
    assert_journal_access(entry.journal_id, user.id)
    ok, committed = commit_entry_draft(entry.id, payload.client_id)
    if not ok:
        raise _checkout_conflict("checkout_lost", get_entry_draft(entry.id))
    return _fmt(committed or entry)


def _fmt_version(v: EntryVersionModel) -> dict:
    return {
        "id": v.id,
        "entry_id": v.entry_id,
        "created_at": _ensure_utc(v.created_at),
        "body": _json_value(v.body, ""),
        "tags": _json_value(v.tags, []),
        "media_refs": _json_value(v.media_refs, []),
        "name": v.name,
        "custom_metadata": _json_value(v.custom_metadata, None),
        "theme": _json_value(v.theme, None),
        "date_created": _ensure_utc(v.date_created) if v.date_created else None,
        "timezone": v.timezone,
    }


@router.get("/entries/{entry_id}/versions", response_model=list[EntryVersionOut])
async def list_entry_versions(
    entry_id: id_type,
    user: UserModel = Depends(get_current_user),
):
    entry = _get_live_entry(entry_id)
    assert_journal_access(entry.journal_id, user.id)
    return [_fmt_version(v) for v in get_entry_versions(entry_id)]


@router.get("/entries/{entry_id}/versions/{version_id}", response_model=EntryVersionOut)
async def get_entry_version(
    entry_id: id_type,
    version_id: id_type,
    user: UserModel = Depends(get_current_user),
):
    entry = _get_live_entry(entry_id)
    assert_journal_access(entry.journal_id, user.id)
    version = get_entry_version_by_id(version_id)
    if not version or version.entry_id != entry_id:
        raise HTTPException(404, "Version not found")
    return _fmt_version(version)


@router.post("/entries/{entry_id}/restore", response_model=EntryOut)
async def restore_entry(
    entry_id: id_type,
    payload: EntryRestoreRequest,
    user: UserModel = Depends(get_current_user),
):
    entry = get_entry_by_id(entry_id)
    if not entry or not entry.is_deleted:
        raise HTTPException(404, "Deleted entry not found")
    assert_journal_access(entry.journal_id, user.id, allow_deleted=True)
    # Rejects a binned target journal - restore the journal itself instead.
    journal, _ = assert_journal_access(payload.journal_id, user.id)
    previous_journal_id = entry.journal_id
    update_object = EntryRestore(journal_id=journal.id)
    updated = update_entry_record(entry.id, update_object)
    if not updated:
        raise HTTPException(400, "Did not restore entry")
    cleanup_binned_containers(previous_journal_id)
    return _fmt(updated)


@router.delete("/entries/{entry_id}", status_code=204)
async def delete_entry(
    entry_id: id_type,
    user: UserModel = Depends(get_current_user),
):
    entry = _get_live_entry(entry_id)
    _, _ = assert_journal_access(entry.journal_id, user.id)
    is_deleted = await soft_delete_entry(entry.id)
    if not is_deleted:
        raise HTTPException(400, "Failed to delete entry")


@router.delete("/entries/{entry_id}/purge", status_code=204)
async def purge_entry(
    entry_id: id_type,
    user: UserModel = Depends(get_current_user),
    _=Depends(require_privileged_mode),
):
    entry = get_entry_by_id(entry_id)
    if not entry or not entry.is_deleted:
        raise HTTPException(404, "Deleted entry not found")
    # The entry's journal may itself be binned; it still identifies the owner.
    assert_journal_access(entry.journal_id, user.id, allow_deleted=True)
    await recursive_delete_entry(entry.id, hard=True)
    cleanup_binned_containers(entry.journal_id)


@router.patch("/entries/{entry_id}/move", response_model=EntryOut)
async def move_entry(
    entry_id: id_type,
    payload: EntryMoveRequest,
    user: UserModel = Depends(get_current_user),
    _=Depends(require_privileged_mode),
):
    entry = _get_live_entry(entry_id)
    assert_journal_access(entry.journal_id, user.id)
    assert_journal_access(payload.journal_id, user.id)
    move_object = EntryMove(journal_id=payload.journal_id)
    updated = update_entry_record(entry.id, move_object)
    if not updated:
        raise HTTPException(400, "Did not move entry")
    return _fmt(updated)
