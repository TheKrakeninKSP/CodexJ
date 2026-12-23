# an abstraction layer to query the database
# SQLite database implementation

import json
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Union

from sqlalchemy import (
    LargeBinary,
    case,
    cast,
    create_engine,
    delete,
    func,
    or_,
    select,
)
from sqlalchemy.orm import sessionmaker

from backend.constants import SQLITE_DB_URL
from backend.database.structural import (
    EntryDraftModel,
    EntryModel,
    EntryVersionModel,
    JournalModel,
    MediaModel,
    TagModel,
    UserModel,
    WorkspaceModel,
)
from backend.models.entry import (
    EntryMove,
    EntryRestore,
    EntrySearch,
    EntrySoftDelete,
    EntryUpdate,
)
from backend.type_defs import id_type, theme_type
from backend.utils.common import utcnow

engine = create_engine(SQLITE_DB_URL, future=True)
# expire_on_commit=False: sessions here are short-lived per call and objects
# are returned for use after the session closes, so attributes must not expire.
Session = sessionmaker(bind=engine, future=True, expire_on_commit=False)


# User functions
def create_user(user: UserModel) -> id_type:
    """takes in object of User class and returns user id of the newly created user"""
    with Session() as session:
        session.add(user)
        session.commit()
        return user.id


def get_user_by_username(username: str) -> UserModel | None:
    with Session() as session:
        return session.query(UserModel).filter_by(username=username).first()


def update_user_theme(user_id: id_type, theme: theme_type) -> bool:
    with Session() as session:
        user = session.get(UserModel, user_id)

        if user is None:
            return False

        user.theme = theme
        session.commit()
        return True


def record_user_login(user_id: id_type) -> None:
    with Session() as session:
        user = session.get(UserModel, user_id)
        if user is None:
            return
        user.last_login_at = utcnow()
        session.commit()


def set_user_admin(username: str, is_admin: bool) -> bool:
    """Grant or revoke admin. Returns False if the user doesn't exist."""
    with Session() as session:
        user = session.query(UserModel).filter_by(username=username).first()
        if user is None:
            return False
        user.is_admin = is_admin
        session.commit()
        return True


def get_all_users() -> list[UserModel]:
    with Session() as session:
        return list(session.scalars(select(UserModel).order_by(UserModel.created_at)))


def _byte_len(column):
    # SQLite length() on TEXT counts characters; casting to BLOB counts bytes.
    return func.coalesce(func.length(cast(column, LargeBinary)), 0)


def get_entry_stats_by_user(
    user_id: id_type | None = None,
) -> dict[id_type, tuple[int, int]]:
    """Map user_id -> (entry_count, text_bytes) across all their entries
    (including binned ones), saved entry versions and uncommitted drafts. Pass
    `user_id` to limit the scan to that one user."""
    user_filter = [] if user_id is None else [WorkspaceModel.user_id == user_id]
    with Session() as session:
        entry_rows = session.execute(
            select(
                WorkspaceModel.user_id,
                func.count(EntryModel.id),
                func.sum(
                    _byte_len(EntryModel.body)
                    + _byte_len(EntryModel.custom_metadata)
                    + _byte_len(EntryModel.tags)
                ),
            )
            .join(JournalModel, EntryModel.journal_id == JournalModel.id)
            .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
            .where(*user_filter)
            .group_by(WorkspaceModel.user_id)
        ).all()
        version_rows = session.execute(
            select(
                WorkspaceModel.user_id,
                func.sum(
                    _byte_len(EntryVersionModel.body)
                    + _byte_len(EntryVersionModel.name)
                    + _byte_len(EntryVersionModel.custom_metadata)
                    + _byte_len(EntryVersionModel.theme)
                ),
            )
            .join(EntryModel, EntryVersionModel.entry_id == EntryModel.id)
            .join(JournalModel, EntryModel.journal_id == JournalModel.id)
            .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
            .where(*user_filter)
            .group_by(WorkspaceModel.user_id)
        ).all()
        draft_rows = session.execute(
            select(
                WorkspaceModel.user_id,
                func.sum(
                    _byte_len(EntryDraftModel.body)
                    + _byte_len(EntryDraftModel.custom_metadata)
                    + _byte_len(EntryDraftModel.tags)
                ),
            )
            .join(EntryModel, EntryDraftModel.entry_id == EntryModel.id)
            .join(JournalModel, EntryModel.journal_id == JournalModel.id)
            .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
            .where(*user_filter)
            .group_by(WorkspaceModel.user_id)
        ).all()

    stats: dict[id_type, tuple[int, int]] = {
        owner_id: (count, int(text_bytes or 0))
        for owner_id, count, text_bytes in entry_rows
    }
    for owner_id, extra_bytes in [*version_rows, *draft_rows]:
        count, text_bytes = stats.get(owner_id, (0, 0))
        stats[owner_id] = (count, text_bytes + int(extra_bytes or 0))
    return stats


def get_user_account_counts(user_id: id_type) -> dict[str, int]:
    """Counts of the user's live (not binned) workspaces, journals, entries and
    media, plus their tags."""
    with Session() as session:

        def count(stmt) -> int:
            return int(session.scalar(stmt) or 0)

        live_journals = (
            select(JournalModel.id)
            .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
            .where(
                WorkspaceModel.user_id == user_id,
                WorkspaceModel.deleted_at.is_(None),
                JournalModel.deleted_at.is_(None),
            )
        )
        live_entries = select(EntryModel.id).where(
            EntryModel.journal_id.in_(live_journals),
            EntryModel.deleted_at.is_(None),
        )
        return {
            "workspace_count": count(
                select(func.count(WorkspaceModel.id)).where(
                    WorkspaceModel.user_id == user_id,
                    WorkspaceModel.deleted_at.is_(None),
                )
            ),
            "journal_count": count(
                select(func.count()).select_from(live_journals.subquery())
            ),
            "entry_count": count(
                select(func.count()).select_from(live_entries.subquery())
            ),
            "media_count": count(
                select(func.count(MediaModel.id)).where(
                    MediaModel.entry_id.in_(live_entries)
                )
            ),
            "tag_count": count(
                select(func.count(TagModel.id)).where(TagModel.user_id == user_id)
            ),
        }


def delete_user_by_id(user_id: id_type) -> bool:
    with Session() as session:
        user = session.get(UserModel, user_id)
        if user is None:
            return False

        session.delete(user)
        session.commit()
        return True


# Workspace functions
def create_workspace(workspace: WorkspaceModel) -> id_type:
    """takes in object of Workspace class and returns workspace id of the newly created workspace"""
    with Session() as session:
        session.add(workspace)
        session.commit()
        return workspace.id


def get_workspace_by_id(workspace_id: id_type) -> WorkspaceModel | None:
    with Session() as session:
        return session.get(WorkspaceModel, workspace_id)


def get_workspaces_by_user_id(
    user_id: id_type, *, include_deleted: bool = False
) -> list[WorkspaceModel]:
    """Live workspaces only, unless include_deleted (binned ones too)."""
    with Session() as session:
        statement = select(WorkspaceModel).where(WorkspaceModel.user_id == user_id)
        if not include_deleted:
            statement = statement.where(WorkspaceModel.deleted_at.is_(None))
        return list(session.scalars(statement).all())


def set_workspace_deleted_at(workspace_id: id_type, deleted_at: datetime | None) -> None:
    with Session() as session:
        workspace = session.get(WorkspaceModel, workspace_id)
        if workspace is not None:
            workspace.deleted_at = deleted_at
            session.commit()


def update_workspace_name(workspace_id: id_type, name: str) -> bool:
    with Session() as session:
        workspace = session.get(WorkspaceModel, workspace_id)

        if workspace is None:
            return False

        workspace.name = name
        session.commit()
        return True


def delete_workspace_by_id(workspace_id: id_type) -> bool:
    with Session() as session:
        workspace = session.get(WorkspaceModel, workspace_id)
        if workspace is None:
            return False

        session.delete(workspace)
        session.commit()
        return True


# Journal functions
def create_journal(journal: JournalModel) -> id_type:
    with Session() as session:
        session.add(journal)
        session.commit()
        return journal.id


def get_journal_by_id(journal_id: id_type) -> JournalModel | None:
    with Session() as session:
        return session.get(JournalModel, journal_id)


def get_journals_by_workspace_id(
    workspace_id: id_type, *, include_deleted: bool = False
) -> list[JournalModel]:
    """Live journals only, unless include_deleted (binned ones too)."""
    with Session() as session:
        statement = select(JournalModel).where(
            JournalModel.workspace_id == workspace_id
        )
        if not include_deleted:
            statement = statement.where(JournalModel.deleted_at.is_(None))
        return list(session.scalars(statement).all())


def get_last_entry_update_by_journal(
    journal_ids: Iterable[id_type],
) -> dict[id_type, datetime]:
    """Latest updated_at among each journal's live (unbinned) entries; journals
    without any are absent."""
    ids = list(journal_ids)
    if not ids:
        return {}
    with Session() as session:
        rows = session.execute(
            select(EntryModel.journal_id, func.max(EntryModel.updated_at))
            .where(EntryModel.journal_id.in_(ids), EntryModel.is_deleted.is_(False))
            .group_by(EntryModel.journal_id)
        ).all()
        return {journal_id: latest for journal_id, latest in rows if latest}


def set_journal_deleted_at(journal_id: id_type, deleted_at: datetime | None) -> None:
    with Session() as session:
        journal = session.get(JournalModel, journal_id)
        if journal is not None:
            journal.deleted_at = deleted_at
            session.commit()


def count_entries_in_journal(journal_id: id_type) -> int:
    """All entries pointing at the journal, live and binned."""
    with Session() as session:
        return session.scalar(
            select(func.count(EntryModel.id)).where(EntryModel.journal_id == journal_id)
        ) or 0


def update_journal_name_and_description(
    journal_id: id_type,
    name: str | None = None,
    description: str | None = None,
) -> JournalModel | None:
    with Session() as session:
        journal = session.get(JournalModel, journal_id)
        if journal is None:
            return None

        if name is not None:
            journal.name = name
        if description is not None:
            journal.description = description
        session.commit()
        return journal


def move_journal(journal_id: id_type, workspace_id: id_type) -> JournalModel | None:
    with Session() as session:
        journal = session.get(JournalModel, journal_id)
        if journal is None:
            return None

        journal.workspace_id = workspace_id
        session.commit()
        return journal


def delete_journal_by_id(journal_id: id_type) -> bool:
    with Session() as session:
        journal = session.get(JournalModel, journal_id)
        if journal is None:
            return False

        session.delete(journal)
        session.commit()
        return True


# Entry functions
def create_entry(entry: EntryModel) -> id_type:
    with Session() as session:
        session.add(entry)
        session.commit()
        return entry.id


def get_entry_by_id(entry_id: id_type) -> EntryModel | None:
    with Session() as session:
        return session.get(EntryModel, entry_id)


def get_entries_by_journal_id(journal_id: id_type) -> list[EntryModel]:
    with Session() as session:
        statement = select(EntryModel).where(EntryModel.journal_id == journal_id)
        return list(session.scalars(statement).all())


def get_entries_for_user(
    user_id: id_type, *, deleted: bool = False
) -> list[EntryModel]:
    with Session() as session:
        statement = (
            select(EntryModel)
            .join(JournalModel)
            .join(WorkspaceModel)
            .where(
                WorkspaceModel.user_id == user_id,
                EntryModel.is_deleted == deleted,
            )
            .order_by(
                EntryModel.date_created.desc(),
                EntryModel.updated_at.desc(),
                EntryModel.id.desc(),
            )
        )
        return list(session.scalars(statement).all())


def update_entry(
    entry_id: id_type,
    update_object: Union[EntryUpdate, EntrySoftDelete, EntryRestore, EntryMove],
) -> EntryModel | None:
    with Session() as session:
        entry = session.get(EntryModel, entry_id)
        if entry is None:
            return None
        # For certain models (like EntryRestore, EntrySoftDelete), we want to include
        # fields with default values. For others (like EntryUpdate), we skip unset fields.
        if isinstance(update_object, (EntrySoftDelete, EntryRestore)):
            model_data = update_object.model_dump()
        else:
            model_data = update_object.model_dump(exclude_unset=True)
        for key, value in model_data.items():
            if value is None and not isinstance(
                update_object, (EntrySoftDelete, EntryRestore)
            ):
                continue
            setattr(entry, key, value)
        session.commit()
        session.refresh(entry)
        return entry


def search_entries(
    user_id: id_type,
    search_filter: EntrySearch,
    offset: int = 0,
    limit: int = 100,
) -> list[EntryModel]:
    with Session() as session:
        statement = (
            select(EntryModel)
            .join(JournalModel)
            .join(WorkspaceModel)
            .where(WorkspaceModel.user_id == user_id, EntryModel.is_deleted.is_(False))
        )
        if search_filter.journal_id is not None:
            statement = statement.where(
                EntryModel.journal_id == search_filter.journal_id
            )
        if search_filter.workspace_id is not None:
            statement = statement.where(
                JournalModel.workspace_id == search_filter.workspace_id
            )
        if search_filter.tags:
            tag_clauses = [EntryModel.tags.like(f'%"{tag}"%') for tag in search_filter.tags]
            if search_filter.tag_mode == "any":
                statement = statement.where(or_(*tag_clauses))
            else:
                statement = statement.where(*tag_clauses)
        if search_filter.name:
            statement = statement.where(
                EntryModel.name.ilike(f"%{search_filter.name}%")
            )
        if search_filter.from_date is not None:
            statement = statement.where(
                EntryModel.date_created >= search_filter.from_date
            )
        if search_filter.to_date is not None:
            statement = statement.where(
                EntryModel.date_created <= search_filter.to_date
            )
        ordering = []
        if search_filter.q:
            pattern = f"%{search_filter.q}%"
            statement = statement.where(
                EntryModel.tags.ilike(pattern)
                | EntryModel.name.ilike(pattern)
                | EntryModel.custom_metadata.ilike(pattern)
                | EntryModel.body.ilike(pattern)
            )
            # Entries whose title contains the query come first.
            ordering.append(case((EntryModel.name.ilike(pattern), 0), else_=1))
        statement = (
            statement.order_by(
                *ordering,
                EntryModel.date_created.desc(),
                EntryModel.updated_at.desc(),
                EntryModel.id.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
        return list(session.scalars(statement).all())


def count_deleted_entries(user_id: id_type) -> int:
    with Session() as session:
        statement = (
            select(EntryModel.id)
            .join(JournalModel)
            .join(WorkspaceModel)
            .where(WorkspaceModel.user_id == user_id, EntryModel.is_deleted.is_(True))
        )
        return len(session.scalars(statement).all())


def delete_entry_by_id(entry_id: id_type) -> bool:
    with Session() as session:
        entry = session.get(EntryModel, entry_id)
        if entry is None:
            return False

        # Saved versions and the draft reference the entry (NOT NULL FK), so they go first
        session.execute(
            delete(EntryVersionModel).where(EntryVersionModel.entry_id == entry_id)
        )
        session.execute(
            delete(EntryDraftModel).where(EntryDraftModel.entry_id == entry_id)
        )
        session.delete(entry)
        session.commit()
        return True


# Tag functions
def create_tag(tag: TagModel) -> id_type:
    with Session() as session:
        session.add(tag)
        session.commit()
        return tag.id


def get_tags_by_user(user_id: id_type) -> list[TagModel]:
    with Session() as session:
        statement = (
            select(TagModel).where(TagModel.user_id == user_id).order_by(TagModel.name)
        )
        return list(session.scalars(statement).all())


def get_tag_by_name(user_id: id_type, name: str) -> TagModel | None:
    with Session() as session:
        statement = select(TagModel).where(
            TagModel.user_id == user_id, TagModel.name == name
        )
        return session.scalar(statement)


def ensure_user_tags(user_id: id_type, names: Iterable[str]) -> int:
    """Create whichever of `names` the user doesn't have yet. Returns how many
    were created."""
    wanted = {name for name in names if name}
    if not wanted:
        return 0
    with Session() as session:
        existing = set(
            session.scalars(
                select(TagModel.name).where(
                    TagModel.user_id == user_id, TagModel.name.in_(wanted)
                )
            )
        )
        missing = sorted(wanted - existing)
        now = utcnow()
        session.add_all(
            TagModel(user_id=user_id, name=name, created_at=now) for name in missing
        )
        session.commit()
        return len(missing)


def update_tag_created_at(tag_id: id_type, created_at: datetime) -> None:
    with Session() as session:
        tag = session.get(TagModel, tag_id)
        if tag is not None:
            tag.created_at = created_at
            session.commit()


def delete_tag(tag: TagModel) -> None:
    with Session() as session:
        session.delete(tag)
        session.commit()


def delete_tags_by_user_id(user_id: id_type) -> None:
    with Session() as session:
        session.execute(delete(TagModel).where(TagModel.user_id == user_id))
        session.commit()


# Media functions
def delete_media_by_id(media_id: id_type) -> bool:
    with Session() as session:
        media = session.get(MediaModel, media_id)
        if media is None:
            return False

        session.delete(media)
        session.commit()
        return True


def get_media_by_entry_id(entry_id: id_type) -> list[MediaModel]:
    with Session() as session:
        statement = select(MediaModel).where(MediaModel.entry_id == entry_id)
        return list(session.scalars(statement).all())


def get_media_by_id(media_id: id_type) -> MediaModel | None:
    with Session() as session:
        return session.get(MediaModel, media_id)


def create_media(media: MediaModel) -> id_type:
    with Session() as session:
        session.add(media)
        session.commit()
        return media.id


def get_media_by_resource_path(resource_path: str) -> MediaModel | None:
    """Resolve media from its derived URL (http://host/media/{user_id}/{stored_filename}).

    resource_path is never stored; it's parsed back into (user_id, stored_filename)
    and matched via the entry->journal->workspace ownership chain.
    """
    parts = resource_path.rstrip("/").rsplit("/", 2)
    if len(parts) != 3:
        return None
    _, owner_id, stored_filename = parts
    with Session() as session:
        statement = (
            select(MediaModel)
            .join(MediaModel.entry)
            .join(EntryModel.journal)
            .join(JournalModel.workspace)
            .where(
                MediaModel.stored_filename == stored_filename,
                WorkspaceModel.user_id == owner_id,
            )
        )
        return session.scalar(statement)


def update_media(media_id: id_type, **values) -> MediaModel | None:
    with Session() as session:
        media = session.get(MediaModel, media_id)
        if media is None:
            return None
        for key, value in values.items():
            setattr(media, key, value)
        session.commit()
        session.refresh(media)
        return media


def get_media_by_user_id(user_id: id_type) -> list[MediaModel]:
    """Get all media files for a user."""
    with Session() as session:
        statement = (
            select(MediaModel)
            .join(MediaModel.entry)
            .join(EntryModel.journal)
            .join(JournalModel.workspace)
            .where(WorkspaceModel.user_id == user_id)
        )
        return list(session.scalars(statement).all())


def media_belongs_to_user(media_id: id_type, user_id: id_type) -> bool:
    """Check if a media file belongs to a specific user."""
    with Session() as session:
        statement = (
            select(MediaModel.id)
            .join(MediaModel.entry)
            .join(EntryModel.journal)
            .join(JournalModel.workspace)
            .where(MediaModel.id == media_id, WorkspaceModel.user_id == user_id)
        )
        return session.scalar(statement) is not None


def entry_references_media(resource_path: str) -> bool:
    """Whether any entry, uncommitted draft or saved entry version references
    this media URL."""
    pattern = f'%"{resource_path}"%'
    with Session() as session:
        if session.scalar(
            select(EntryModel.id).where(EntryModel.media_refs.like(pattern))
        ):
            return True
        if session.scalar(
            select(EntryDraftModel.entry_id).where(
                EntryDraftModel.media_refs.like(pattern)
            )
        ):
            return True
        return (
            session.scalar(
                select(EntryVersionModel.id).where(
                    EntryVersionModel.media_refs.like(pattern)
                )
            )
            is not None
        )


def get_entry_version_media_refs_for_user(user_id: id_type) -> list[str]:
    """The media_refs JSON of every saved version of the user's entries."""
    with Session() as session:
        return list(
            session.scalars(
                select(EntryVersionModel.media_refs)
                .join(EntryModel, EntryVersionModel.entry_id == EntryModel.id)
                .join(JournalModel, EntryModel.journal_id == JournalModel.id)
                .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
                .where(WorkspaceModel.user_id == user_id)
            )
        )


def get_entry_draft_media_refs_for_user(user_id: id_type) -> list[str]:
    """The media_refs JSON of every uncommitted draft of the user's entries."""
    with Session() as session:
        return list(
            session.scalars(
                select(EntryDraftModel.media_refs)
                .join(EntryModel, EntryDraftModel.entry_id == EntryModel.id)
                .join(JournalModel, EntryModel.journal_id == JournalModel.id)
                .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
                .where(WorkspaceModel.user_id == user_id)
            )
        )


# ── Entry version functions ────────────────────────────────────────────────────

def create_entry_version(
    entry_id: id_type,
    body: str,
    tags: str,
    media_refs: str,
    created_at: datetime | None = None,
    *,
    name: str | None = None,
    custom_metadata: str | None = None,
    theme: str | None = None,
    date_created: datetime | None = None,
    timezone: str | None = None,
) -> EntryVersionModel:
    version = EntryVersionModel(
        entry_id=entry_id,
        created_at=created_at or utcnow(),
        body=body,
        tags=tags,
        media_refs=media_refs,
        name=name,
        custom_metadata=custom_metadata,
        theme=theme,
        date_created=date_created,
        timezone=timezone,
    )
    with Session() as session:
        session.add(version)
        session.commit()
        return version


def get_latest_entry_version(entry_id: id_type) -> EntryVersionModel | None:
    with Session() as session:
        return (
            session.query(EntryVersionModel)
            .filter_by(entry_id=entry_id)
            .order_by(EntryVersionModel.created_at.desc())
            .first()
        )


def get_entry_versions(entry_id: id_type) -> list[EntryVersionModel]:
    with Session() as session:
        return (
            session.query(EntryVersionModel)
            .filter_by(entry_id=entry_id)
            .order_by(EntryVersionModel.created_at.desc())
            .all()
        )


def get_entry_version_by_id(version_id: id_type) -> EntryVersionModel | None:
    with Session() as session:
        return session.query(EntryVersionModel).filter_by(id=version_id).first()


# ── Entry drafts (autosave working copy + checkout) ────────────────────────────
#
# While a client edits an entry it holds a checkout: an EntryDraftModel row
# that its autosaves overwrite. The entry row keeps the last committed state.
# Committing copies the draft onto the entry, records a version when
# track-versions is on and something changed, and deletes the draft (which
# releases the checkout).

# Fields a draft carries and a commit copies onto the entry.
DRAFT_FIELDS = (
    "tags",
    "name",
    "timezone",
    "body",
    "custom_metadata",
    "theme",
    "media_refs",
    "date_created",
)
# Fields a version snapshots; a commit records a version when any differ.
VERSION_FIELDS = (
    "body",
    "tags",
    "media_refs",
    "name",
    "custom_metadata",
    "theme",
    "date_created",
    "timezone",
)
TRACK_VERSIONS_KEY = "track-versions"


class DraftSaveStatus:
    saved = "saved"
    # rev not newer than the last accepted one: an older request arriving late.
    stale = "stale"
    # Caller doesn't hold the checkout (taken over, or released by a commit).
    lost = "lost"


def _naive_utc(value: datetime | None) -> datetime | None:
    """Normalise for comparison: SQLite hands datetimes back naive (in UTC)."""
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _same_value(a, b) -> bool:
    if isinstance(a, datetime) or isinstance(b, datetime):
        return _naive_utc(a) == _naive_utc(b)
    return a == b


def track_versions_enabled(custom_metadata_json: str | None) -> bool:
    try:
        metadata = json.loads(custom_metadata_json or "[]")
    except (TypeError, json.JSONDecodeError):
        return False
    return isinstance(metadata, list) and any(
        isinstance(m, dict)
        and m.get("key") == TRACK_VERSIONS_KEY
        and str(m.get("value", "")).lower() in ("true", "1", "yes")
        for m in metadata
    )


def _commit_draft(session, draft: EntryDraftModel) -> EntryModel | None:
    """Copy `draft` onto its entry, snapshot a version if due, delete the
    draft. Runs inside the caller's session; the caller commits."""
    entry = session.get(EntryModel, draft.entry_id)
    if entry is not None:
        changed = False
        for field in DRAFT_FIELDS:
            value = getattr(draft, field)
            if not _same_value(getattr(entry, field), value):
                setattr(entry, field, value)
                changed = True
        if changed:
            entry.updated_at = utcnow()
        if track_versions_enabled(entry.custom_metadata):
            latest = session.scalar(
                select(EntryVersionModel)
                .where(EntryVersionModel.entry_id == entry.id)
                .order_by(EntryVersionModel.created_at.desc())
                .limit(1)
            )
            if latest is None or any(
                not _same_value(getattr(latest, f), getattr(entry, f))
                for f in VERSION_FIELDS
            ):
                session.add(
                    EntryVersionModel(
                        entry_id=entry.id,
                        created_at=utcnow(),
                        **{f: getattr(entry, f) for f in VERSION_FIELDS},
                    )
                )
    session.delete(draft)
    return entry


def get_entry_draft(entry_id: id_type) -> EntryDraftModel | None:
    with Session() as session:
        return session.get(EntryDraftModel, entry_id)


def checkout_entry(
    entry_id: id_type,
    client_id: str,
    client_label: str | None,
    force: bool = False,
) -> tuple[EntryDraftModel | None, EntryDraftModel | None]:
    """Give `client_id` the checkout of an entry.

    Returns (draft, None) on success: the existing draft when the caller
    already holds it, else a fresh one copied from the entry. Returns
    (None, holder_draft) when another client holds it and `force` is false.
    With `force`, the previous holder's draft is committed first, so their
    session gets its own version.
    """
    with Session() as session:
        draft = session.get(EntryDraftModel, entry_id)
        if draft is not None and draft.client_id == client_id:
            draft.client_label = client_label
            session.commit()
            return draft, None
        if draft is not None:
            if not force:
                return None, draft
            _commit_draft(session, draft)
            session.flush()
        entry = session.get(EntryModel, entry_id)
        if entry is None:
            return None, None
        now = utcnow()
        draft = EntryDraftModel(
            entry_id=entry_id,
            **{field: getattr(entry, field) for field in DRAFT_FIELDS},
            client_id=client_id,
            client_label=client_label,
            rev=0,
            checked_out_at=now,
            last_saved_at=now,
        )
        session.add(draft)
        session.commit()
        return draft, None


def save_entry_draft(
    entry_id: id_type, client_id: str, rev: int, values: dict
) -> tuple[str, EntryDraftModel | None]:
    """Apply an autosave to the caller's draft. Returns (status, draft); on
    `lost` the draft is whoever holds the entry now (None if nobody)."""
    with Session() as session:
        draft = session.get(EntryDraftModel, entry_id)
        if draft is None or draft.client_id != client_id:
            return DraftSaveStatus.lost, draft
        if rev <= draft.rev:
            return DraftSaveStatus.stale, draft
        for field, value in values.items():
            if field not in DRAFT_FIELDS:
                raise ValueError(f"Not a draft field: {field}")
            setattr(draft, field, value)
        draft.rev = rev
        draft.last_saved_at = utcnow()
        session.commit()
        return DraftSaveStatus.saved, draft


def commit_entry_draft(
    entry_id: id_type, client_id: str | None = None
) -> tuple[bool, EntryModel | None]:
    """Commit an entry's draft; with `client_id`, only if that client holds it.
    Returns (ok, entry). ok is True when committed or there was nothing to
    commit, False when another client holds the checkout."""
    with Session() as session:
        draft = session.get(EntryDraftModel, entry_id)
        if draft is None:
            return True, session.get(EntryModel, entry_id)
        if client_id is not None and draft.client_id != client_id:
            return False, session.get(EntryModel, entry_id)
        entry = _commit_draft(session, draft)
        session.commit()
        if entry is not None:
            session.refresh(entry)
        return True, entry


def _commit_drafts_where(*conditions) -> int:
    with Session() as session:
        drafts = list(session.scalars(select(EntryDraftModel).where(*conditions)))
        for draft in drafts:
            _commit_draft(session, draft)
        session.commit()
        return len(drafts)


def commit_stale_entry_drafts(idle_before: datetime) -> int:
    """Commit (and release) every draft with no save since `idle_before`."""
    return _commit_drafts_where(
        EntryDraftModel.last_saved_at < _naive_utc(idle_before)
    )


def commit_entry_drafts_for_user(user_id: id_type) -> int:
    """Commit all of a user's drafts (before an export, so it has the latest)."""
    user_entries = (
        select(EntryModel.id)
        .join(JournalModel, EntryModel.journal_id == JournalModel.id)
        .join(WorkspaceModel, JournalModel.workspace_id == WorkspaceModel.id)
        .where(WorkspaceModel.user_id == user_id)
    )
    return _commit_drafts_where(EntryDraftModel.entry_id.in_(user_entries))
